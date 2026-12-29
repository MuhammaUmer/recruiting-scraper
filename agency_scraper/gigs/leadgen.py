"""Lead generation scraper: companies -> founder/decision-maker leads.

Input: company website URLs (or a public directory page linking to
companies). Output CSV: company, website, founder/decision maker,
public email (only what the site itself publishes — never guessed),
phone, niche, location, with the source URL for every email.
"""
from __future__ import annotations

import argparse
import json
import logging
import re
import sys
from typing import Dict, List, Optional
from urllib.parse import urljoin, urlparse

from .common import (PoliteFetcher, clean_text, dedupe, domain_of,
                     email_score, extract_emails, extract_phones,
                     meta_content, normalize_url,
                     page_title, read_url_list, soup, write_csv)
from .completeness import missing_fields, write_gated_csv

logger = logging.getLogger("gigs.leadgen")
COLUMNS = ["Company", "Website", "Founder/Decision Maker", "Role", "Email",
           "Email Score", "Email Source URL", "Phone", "Niche", "Location",
           "Source URL"]
CONTACT_PATHS = ["/contact", "/contact-us", "/about", "/about-us",
                 "/pages/contact", "/pages/contact-us", "/pages/about",
                 "/pages/about-us", "/team", "/pages/team",
                 "/our-story", "/pages/our-story", "/imprint",
                 "/pages/imprint"]


_NAME_TOKEN = r"[A-Z][a-z]+(?:[-\'][A-Z][a-z]+)?"
_NAME = _NAME_TOKEN + r"(?:\s+[A-Z]\.)?\s+" + _NAME_TOKEN
_NAME_STOP = {"The", "Our", "Meet", "About", "Digital", "Marketing", "Founder",
              "Co", "Owner", "Director", "Team", "Home", "Contact", "London",
              "New", "Best", "Award", "Google", "Shopify", "Meta", "Senior"}


def _top_level_json_ld(html: str) -> List[dict]:
    """Only top-level / @graph JSON-LD objects.

    common.json_ld_objects flattens nested objects, which made a nested
    credential/member organisation (e.g. an institute a site is certified
    by) look like the company itself. Nested objects are not the site org.
    """
    out = []
    for block in re.findall(
            r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>',
            html or "", re.I | re.S):
        try:
            data = json.loads(block.strip())
        except (ValueError, TypeError):
            continue
        items = data if isinstance(data, list) else [data]
        for item in items:
            if isinstance(item, dict):
                graph = item.get("@graph")
                if isinstance(graph, list):
                    out.extend(x for x in graph if isinstance(x, dict))
                else:
                    out.append(item)
    return out


def _valid_name(name: str) -> bool:
    parts = re.findall(r"[A-Za-z]+", name or "")
    return len(parts) >= 2 and not any(p in _NAME_STOP for p in parts[:1])


def _founders_from_text(text: str) -> List[str]:
    found: List[str] = []

    def add(name):
        name = clean_text(name).strip(" ,-")
        if _valid_name(name) and name not in found:
            found.append(name)

    # "Elliott Haydon & Dan Power, Co-founders" / "Founded by A and B"
    for m in re.finditer(r"(" + _NAME + r")\s*(?:&|(?i:and))\s+(" + _NAME +
                         r")\s*,?\s*(?i:co-?founders|founders|directors)\b", text):
        add(m.group(1)); add(m.group(2))
    for m in re.finditer(r"(?i:founded by)\s+(" + _NAME + r")"
                         r"(?:\s+(?:(?i:and)|&)\s+(" + _NAME + r"))?", text):
        add(m.group(1))
        if m.group(2):
            add(m.group(2))
    # "Founder: Jane Smith" / "Founder & Director - Jane Smith" / "Founder Jane Smith"
    for m in re.finditer(r"(?i:co-?founder|founder|owner)"
                         r"(?:\s*&\s*(?i:managing director|director|md|ceo))?"
                         r"\s*(?:[:\-\u2013\u2014]\s*|\s+)(" + _NAME + r")", text):
        add(m.group(1))
    # "Jane Smith, Founder & Director" / flattened heading "Jane Smith Founder"
    # Exclude "Jane Smith, Founder of ClientCo" (a testimonial/client founder).
    for m in re.finditer(r"(" + _NAME + r")\s*(?:[,\-\u2013\u2014]\s*|\s+)"
                         r"(?i:co-?founder|founder|owner|managing director)"
                         r"(?:\s*&\s*(?:managing director|director|md|ceo))?\b"
                         r"(?!\s+(?i:of|at)\s+[A-Z])", text):
        add(m.group(1))
    return found[:3]


def _founder_from(html: str) -> tuple:
    names: List[str] = []
    for obj in _top_level_json_ld(html):
        for key in ("founder", "founders"):
            val = obj.get(key)
            vals = val if isinstance(val, list) else [val]
            for v in vals:
                name = clean_text(v.get("name", "")) if isinstance(v, dict) else clean_text(v)
                if name and name not in names:
                    names.append(name)
    text = clean_text(soup(html).get_text(" "))
    text_names = _founders_from_text(text)
    # A single-token JSON-LD founder ("Harry") is incomplete: expand it to
    # the full name the page text gives, and do not let it block that.
    expanded = []
    for name in names:
        if len(name.split()) == 1:
            fuller = next((t for t in text_names if t.split()[0] == name), "")
            if not fuller:
                m = re.search(r"\b" + re.escape(name) + r"\s+(" + _NAME_TOKEN + r")\b", text)
                if m and m.group(1) not in _NAME_STOP:
                    fuller = f"{name} {m.group(1)}"
            expanded.append(fuller or name)
        else:
            expanded.append(name)
    names = expanded or text_names
    names = [n for n in dict.fromkeys(names) if n][:3]
    if names:
        return " & ".join(names), "Founder/Owner"
    return "", ""


# Generic inboxes common.email_score does not know: it scores any unknown
# local part 4 ("named person"), so enquiries@/careers@ would beat hello@.
_GENERIC_LOCALS = {"enquiries", "inquiries", "bookings", "careers", "jobs",
                   "accounts", "billing", "admin", "marketing", "newsletter",
                   "privacy", "legal", "hr", "recruitment", "events",
                   "media", "general", "mail", "webmaster", "postmaster"}


def _score(email: str, founder: str = "") -> int:
    local = re.sub(r"[^a-z]", "", email.split("@")[0].lower())
    if local in _GENERIC_LOCALS:
        return 2
    return email_score(email, founder)


def parse_company_page(html: str, url: str, niche: str = "") -> Dict:
    name, location = "", ""
    site_domain = domain_of(url)
    orgs = [o for o in _top_level_json_ld(html)
            if str(o.get("@type", "")) in
            ("Organization", "LocalBusiness", "Store", "Corporation", "WebSite")
            or "Business" in str(o.get("@type", ""))]

    def org_domain(o):
        u = o.get("url") or o.get("@id") or ""
        return domain_of(u) if isinstance(u, str) and u else ""

    # Prefer an org that declares this site's own domain; an org declaring
    # a different domain is a partner/credential body, not this company.
    ranked = sorted(orgs, key=lambda o: 0 if org_domain(o) == site_domain
                    else 1 if not org_domain(o) else 2)
    for obj in ranked:
        if org_domain(obj) and org_domain(obj) != site_domain:
            continue
        if not name and obj.get("name"):
            name = clean_text(obj["name"])
        addr = obj.get("address")
        if isinstance(addr, dict) and not location:
            location = clean_text(", ".join(str(addr.get(k, ""))
                for k in ("addressLocality", "addressRegion", "addressCountry") if addr.get(k)))
        if name and location:
            break
    name = name or meta_content(html, "og:site_name")
    if not name:
        title = page_title(html)
        name = re.split(r"[|\-\u2013\u2014:]", title)[0].strip() if title else domain_of(url)
    founder, role = _founder_from(html)
    emails = extract_emails(html)
    # Structured data often publishes email/phone the visible page hides
    # behind a form: JSON-LD email/telephone/contactPoint, same site only.
    ld_phones = []
    for obj in _top_level_json_ld(html):
        if org_domain(obj) and org_domain(obj) != site_domain:
            continue
        points = obj.get("contactPoint") or []
        points = points if isinstance(points, list) else [points]
        for src in [obj] + [pt for pt in points if isinstance(pt, dict)]:
            for e in extract_emails(str(src.get("email", ""))):
                if e not in emails:
                    emails.append(e)
            tel = clean_text(src.get("telephone", ""))
            if tel:
                ld_phones += extract_phones(f'<a href="tel:{tel}">x</a>')
    # Prefer an address on the company's own domain over a third-party
    # address that merely appears on the page (partner/client/testimonial).
    own = [e for e in emails if domain_of(e.split("@")[-1]) == site_domain
           or e.split("@")[-1].endswith("." + site_domain)]
    pool = own or emails
    best = max(pool, key=lambda e: _score(e, founder), default="")
    phones = extract_phones(html) or ld_phones
    return {
        "Company": name, "Website": normalize_url(url),
        "Founder/Decision Maker": founder, "Role": role,
        "Email": best,
        "Email Score": _score(best, founder) if best else "",
        "Email Source URL": url if best else "",
        "Phone": phones[0] if phones else "",
        "Niche": niche or meta_content(html, "description", "og:description")[:120],
        "Location": location, "Source URL": url,
        "_emails": emails,
    }


def scrape_company(url: str, fetcher: PoliteFetcher, niche: str = "",
                   follow_contact: bool = True) -> Dict:
    url = normalize_url(url)
    html = fetcher.get(url)
    row = parse_company_page(html, url, niche)
    founder_incomplete = len(row["Founder/Decision Maker"].split()) < 2
    # Also check one about/team page for a co-founder when only one named.
    check_cofounder = bool(row["Founder/Decision Maker"]) and "&" not in row["Founder/Decision Maker"]
    if follow_contact and (missing_fields(row, "leadgen")
                           or row["Email Score"] in ("", 1, 2)
                           or check_cofounder):
        s = soup(html)
        linked = []
        for a in s.find_all("a", href=True):
            href = urljoin(url, a["href"])
            if domain_of(href) == domain_of(url) and re.search(
                    r"contact|about|team|our-story", href, re.I):
                linked.append(href.split("#")[0])
        # Founder usually lives on about/team, email on contact: order by
        # what is missing, and always keep standard paths as fallback even
        # when some links exist (nav links alone exhausted the old cap of 3
        # before reaching an about page).
        def rank(u):
            about = bool(re.search(r"about|team|our-story", u, re.I))
            return 0 if about == (founder_incomplete or check_cofounder) else 1
        candidates = sorted(dict.fromkeys(linked), key=rank)
        for p in CONTACT_PATHS:
            cand = urljoin(url, p)
            if cand not in candidates:
                candidates.append(cand)
        candidates = [c for c in candidates
                      if c.rstrip("/") != url.rstrip("/")][:5]
        checked_about = False
        for cand in candidates:
            try:
                sub = parse_company_page(fetcher.get(cand), cand, niche)
            except Exception as exc:
                logger.info("leadgen: %s skipped (%s)", cand, exc)
                continue
            if sub["Founder/Decision Maker"] and (
                    len(row["Founder/Decision Maker"].split()) < 2
                    or sub["Founder/Decision Maker"].startswith(
                        row["Founder/Decision Maker"])):
                if len(sub["Founder/Decision Maker"]) > len(row["Founder/Decision Maker"]):
                    row["Founder/Decision Maker"] = sub["Founder/Decision Maker"]
                    row["Role"] = sub["Role"]
            if sub["Email"] and (not row["Email"] or
                                 int(sub["Email Score"] or 0) > int(row["Email Score"] or 0)):
                row["Email"], row["Email Score"] = sub["Email"], sub["Email Score"]
                row["Email Source URL"] = cand
            row["Phone"] = row["Phone"] or sub["Phone"]
            row["Location"] = row["Location"] or sub["Location"]
            if re.search(r"about|team|our-story", cand, re.I):
                checked_about = True
            if (not missing_fields(row, "leadgen")
                    and int(row["Email Score"] or 0) >= 3
                    and (checked_about or "&" in row["Founder/Decision Maker"])):
                break
    row.pop("_emails", None)
    # Re-score now the founder may be known
    if row["Email"]:
        row["Email Score"] = _score(row["Email"], row["Founder/Decision Maker"])
    return row


def directory_company_urls(html: str, base_url: str, limit: int = 50) -> List[str]:
    """Outbound company links from a public directory/listing page."""
    urls, seen = [], set()
    base_domain = domain_of(base_url)
    skip = ("facebook.", "instagram.", "twitter.", "x.com", "linkedin.",
            "youtube.", "google.", "bing.", "wikipedia.", "mailto:")
    for a in soup(html).find_all("a", href=True):
        href = urljoin(base_url, a["href"]).split("#")[0]
        d = domain_of(href)
        if not d or d == base_domain or any(s in href for s in skip):
            continue
        root = f"https://{d}/"
        if root not in seen:
            seen.add(root)
            urls.append(root)
        if len(urls) >= limit:
            break
    return urls


def scrape_leads(urls: List[str], fetcher: Optional[PoliteFetcher] = None,
                 niche: str = "") -> List[Dict]:
    fetcher = fetcher or PoliteFetcher()
    rows = []
    for url in urls:
        try:
            rows.append(scrape_company(url, fetcher, niche))
        except Exception as exc:
            logger.warning("leadgen: %s failed: %s", url, exc)
            rows.append({"Company": domain_of(url), "Website": normalize_url(url),
                         "Founder/Decision Maker": "", "Role": "", "Email": "",
                         "Email Score": "", "Email Source URL": "", "Phone": "",
                         "Niche": niche, "Location": "", "Source URL": url,
                         "Error": str(exc)})
    return dedupe(rows, ["Website", "Email"])


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="leadgen",
        description="Lead generation scraper: company sites -> founder leads CSV (public emails only).")
    p.add_argument("--url", action="append", default=[], help="company website URL (repeatable)")
    p.add_argument("--urls", help="text/CSV file with one company URL per line")
    p.add_argument("--directory", help="public directory page URL; outbound company sites are scraped")
    p.add_argument("--niche", default="", help="niche label for all rows")
    p.add_argument("--limit", type=int, default=50)
    p.add_argument("--out", default="output/leads.csv")
    args = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    urls = list(args.url)
    if args.urls:
        urls += read_url_list(args.urls)
    fetcher = PoliteFetcher()
    if args.directory:
        urls += directory_company_urls(fetcher.get(args.directory),
                                       args.directory, args.limit)
    if not urls:
        p.error("give --url, --urls file, or --directory URL")
    rows = scrape_leads(urls[:args.limit], fetcher, args.niche)
    # Completeness gate: only complete rows are sellable/counted.
    report = write_gated_csv(args.out, COLUMNS, rows, "leadgen")
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
