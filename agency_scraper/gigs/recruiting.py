"""Recruiting lead scraper: hiring companies from public job postings.

Input: job posting URLs and/or a careers/listing page. Output CSV:
company, role, location, contact, public email, posting URL/date.
JSON-LD JobPosting first, HTML fallback. Public data only.
"""
from __future__ import annotations

import argparse
import json
import logging
import re
import sys
from typing import Dict, List, Optional
from urllib.parse import urljoin

from .common import (PoliteFetcher, clean_text, dedupe, domain_of,
                     extract_emails, json_ld_objects, normalize_url,
                     page_title, read_url_list, soup, write_csv)
from .completeness import missing_fields, write_gated_csv

logger = logging.getLogger("gigs.recruiting")
COLUMNS = ["Company", "Role", "Location", "Contact", "Email",
           "Posting URL", "Date Posted", "Source URL"]


def _location(value) -> str:
    if isinstance(value, dict):
        addr = value.get("address", value)
        if isinstance(addr, dict):
            return clean_text(", ".join(str(addr.get(k, "")) for k in
                ("addressLocality", "addressRegion", "addressCountry") if addr.get(k)))
        return clean_text(addr)
    if isinstance(value, list):
        return "; ".join(_location(v) for v in value if _location(v))
    return clean_text(value)


def parse_job_page(html: str, url: str, company_hint: str = "") -> Dict:
    company, role, location, date, contact = company_hint, "", "", "", ""
    org_url, ld_emails = "", []
    for obj in json_ld_objects(html):
        if str(obj.get("@type", "")) == "JobPosting":
            role = role or clean_text(obj.get("title", ""))
            org = obj.get("hiringOrganization")
            if isinstance(org, dict):
                company = company or clean_text(org.get("name", ""))
                org_url = org_url or clean_text(
                    org.get("url") or org.get("sameAs") or "")
                points = org.get("contactPoint") or []
                points = points if isinstance(points, list) else [points]
                for pt in points:
                    if isinstance(pt, dict):
                        contact = contact or clean_text(pt.get("name", ""))
                        ld_emails += extract_emails(str(pt.get("email", "")))
                ld_emails += extract_emails(str(org.get("email", "")))
            location = location or _location(obj.get("jobLocation"))
            if not location and obj.get("applicantLocationRequirements"):
                location = _location(obj["applicantLocationRequirements"])
            if obj.get("jobLocationType") == "TELECOMMUTE" and not location:
                location = "Remote"
            date = date or clean_text(obj.get("datePosted", ""))[:10]
    s = soup(html)
    if not role:
        # Title tag usually reads "Role, Company | Site" on job boards
        title = re.split(r"\|", page_title(html))[0].strip()
        if "," in title:
            maybe_role, _, maybe_company = title.rpartition(",")
            if maybe_role and len(maybe_company.split()) <= 4:
                role, company = maybe_role.strip(), company or maybe_company.strip()
        if not role:
            h1s = [clean_text(h.get_text()) for h in s.find_all("h1")]
            role = max(h1s, key=len) if h1s else title
    if not company:
        company = domain_of(url).split(".")[0].title()
    text = clean_text(s.get_text(" "))
    if not location:
        m = re.search(r"(?:location|based in)[:\-]\s*([A-Za-z .,'-]{2,60})", text, re.I)
        location = clean_text(m.group(1)) if m else ""
    if not date:
        m = re.search(r"\b(20\d{2}-\d{2}-\d{2})\b", text)
        date = m.group(1) if m else ""
    emails = ld_emails + [e for e in extract_emails(html)
                          if e not in ld_emails]
    return {"Company": company, "Role": role, "Location": location,
            "Contact": contact, "Email": emails[0] if emails else "",
            "Posting URL": url, "Date Posted": date, "Source URL": url,
            "_org_url": org_url}


def job_links(html: str, base_url: str, limit: int = 50) -> List[str]:
    links, seen = [], set()
    for a in soup(html).find_all("a", href=True):
        href = urljoin(base_url, a["href"]).split("#")[0]
        if href in seen or domain_of(href) != domain_of(base_url):
            continue
        if re.search(r"/(types?|categor\w*|locations?|departments?|teams?|"
                     r"create|sign-?in|log-?in|post-a-job|submit)/", href, re.I):
            continue  # category/filter/account pages are not postings
        if re.search(r"/(jobs?|careers?|positions?|vacanc|opening|apply)[/\-_]",
                     href, re.I) and href.rstrip("/") != base_url.rstrip("/"):
            seen.add(href)
            links.append(href)
        if len(links) >= limit:
            break
    return links


def scrape_jobs(urls: List[str], fetcher: Optional[PoliteFetcher] = None,
                listing: bool = False, company_hint: str = "",
                limit: int = 50) -> List[Dict]:
    fetcher = fetcher or PoliteFetcher()
    posting_urls: List[str] = []
    for url in urls:
        url = normalize_url(url)
        if listing:
            try:
                found = job_links(fetcher.get(url), url, limit)
            except Exception as exc:
                logger.warning("recruiting: listing %s failed: %s", url, exc)
                found = []
            posting_urls += found or [url]
        else:
            posting_urls.append(url)
    rows = []
    for url in list(dict.fromkeys(posting_urls))[:limit]:
        try:
            rows.append(parse_job_page(fetcher.get(url), url, company_hint))
        except Exception as exc:
            logger.warning("recruiting: %s failed: %s", url, exc)
    # Enrich incomplete rows from the hiring company's own public site
    # (contact/about/footer via the leadgen scraper) — never guess.
    from .leadgen import scrape_company
    enriched_orgs: Dict[str, Dict] = {}
    for row in rows:
        org_url = row.pop("_org_url", "")
        if not missing_fields(row, "recruiting"):
            continue
        target = org_url if org_url and org_url.rstrip("/") != \
            row["Posting URL"].rstrip("/") else ""
        if not target:
            continue
        if target not in enriched_orgs:
            try:
                enriched_orgs[target] = scrape_company(target, fetcher)
            except Exception as exc:
                logger.info("recruiting enrich %s skipped (%s)", target, exc)
                enriched_orgs[target] = {}
        found = enriched_orgs[target]
        row["Contact"] = row["Contact"] or found.get(
            "Founder/Decision Maker", "")
        row["Email"] = row["Email"] or found.get("Email", "")
        row["Location"] = row["Location"] or found.get("Location", "")
        if found.get("Company"):
            row["Company"] = found["Company"]
    return dedupe(rows, ["Company", "Role", "Posting URL"])


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="recruiting",
        description="Recruiting lead scraper: public job postings -> hiring-company CSV.")
    p.add_argument("--url", action="append", default=[], help="job posting or careers page URL (repeatable)")
    p.add_argument("--urls", help="file with one URL per line")
    p.add_argument("--listing", action="store_true",
                   help="treat URLs as careers/listing pages and follow job links")
    p.add_argument("--company", default="", help="company name hint")
    p.add_argument("--limit", type=int, default=50)
    p.add_argument("--out", default="output/recruiting-leads.csv")
    args = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    urls = list(args.url) + (read_url_list(args.urls) if args.urls else [])
    if not urls:
        p.error("give --url or --urls")
    rows = scrape_jobs(urls, listing=args.listing,
                       company_hint=args.company, limit=args.limit)
    report = write_gated_csv(args.out, COLUMNS, rows, "recruiting")
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
