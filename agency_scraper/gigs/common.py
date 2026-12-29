"""Shared polite-fetch + extraction helpers for the per-gig scrapers.

Reuses the PriceEye engine (RequestsEngine: identifying UA, per-domain
delay, backoff, challenge classification) and RobotsPolicy. Ethical
public data only: robots.txt honoured, no private data, no email
guessing — only addresses a site itself publishes.
"""
from __future__ import annotations

import csv
import json
import logging
import os
import re
import sys
from pathlib import Path
from typing import Callable, Dict, Iterable, List, Optional
from urllib.parse import urljoin, urlparse

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

logger = logging.getLogger("gigs.common")

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
PHONE_RE = re.compile(r"(?:\+\d{1,3}[\s.-]?)?(?:\(\d{2,4}\)[\s.-]?)?\d{3,4}[\s.-]\d{3,4}(?:[\s.-]\d{3,4})?")
JUNK_EMAIL_PARTS = ("example.", "sentry", "wixpress", "godaddy", "domain.com",
                    "yourdomain", "email.com", "test@", "noreply", "no-reply",
                    ".png", ".jpg", ".gif", ".svg", ".webp", "@2x")
ROLE_PREFIXES = {
    "support": 1, "service": 1, "orders": 1, "help": 1, "customerservice": 1,
    "wholesale": 2, "press": 2, "partners": 2, "partnerships": 2, "sales": 2,
    "hello": 3, "info": 3, "contact": 3, "team": 3, "office": 3,
    "founder": 5, "owner": 5, "ceo": 5,
}


class RobotsDisallowed(PermissionError):
    pass


class PoliteFetcher:
    """GET public pages through the PriceEye engine, robots-checked.

    fetch_text is injectable for offline tests: callable(url) -> str.
    """

    def __init__(self, fetch_text: Optional[Callable[[str], str]] = None,
                 check_robots: bool = True):
        self._fetch_text = fetch_text
        self.check_robots = check_robots
        self._engine = None
        self._policies: Dict[str, object] = {}
        self.requested: List[str] = []

    def _raw(self, url: str) -> str:
        if self._fetch_text is not None:
            return self._fetch_text(url)
        if self._engine is None:
            from engines.requests_engine import RequestsEngine
            self._engine = RequestsEngine(cache_enabled=True)
        return self._engine.get_html(url)

    def get(self, url: str) -> str:
        url = normalize_url(url)
        if self.check_robots:
            parsed = urlparse(url)
            origin = f"{parsed.scheme}://{parsed.netloc}"
            if origin not in self._policies:
                from extractors.robots import RobotsPolicy
                import config
                # robots.txt itself is fetched raw (it is the permission file)
                self._policies[origin] = RobotsPolicy.fetch(
                    origin, self._raw, config.USER_AGENT)
                delay = self._policies[origin].crawl_delay
                if delay and self._engine is not None:
                    self._engine.delay = max(self._engine.delay, delay)
                    self._engine.per_domain_delay = max(
                        self._engine.per_domain_delay, delay)
            if not self._policies[origin].allows(url):
                raise RobotsDisallowed(f"robots.txt disallows {url}")
        self.requested.append(url)
        return self._raw(url)


def normalize_url(value: str) -> str:
    value = (value or "").strip()
    if not value:
        return ""
    if not re.match(r"^https?://", value, re.I):
        value = "https://" + value
    parsed = urlparse(value)
    return parsed._replace(netloc=parsed.netloc.lower()).geturl()


def domain_of(value: str) -> str:
    host = urlparse(normalize_url(value)).netloc.lower()
    return host.removeprefix("www.")


def clean_text(value) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


def valid_email(email: str) -> bool:
    email = (email or "").strip().lower()
    if not EMAIL_RE.fullmatch(email):
        return False
    if any(j in email for j in JUNK_EMAIL_PARTS):
        return False
    local, _, domain = email.partition("@")
    return bool(local) and "." in domain and not domain.startswith("-")


def email_score(email: str, founder_name: str = "") -> int:
    """5 founder/owner, 4 named person, 3 hello/info, 2 wholesale/press,
    1 support/service. Only published addresses are ever scored."""
    local = email.split("@")[0].lower().replace(".", "").replace("_", "").replace("-", "")
    if local in ROLE_PREFIXES:
        return ROLE_PREFIXES[local]
    if founder_name:
        parts = [p.lower() for p in re.findall(r"[A-Za-z]+", founder_name)]
        if parts and (parts[0] in local or (len(parts) > 1 and parts[-1] in local)):
            return 5
    return 4  # named-person style local part


def extract_emails(html: str) -> List[str]:
    found: List[str] = []
    for m in re.findall(r'mailto:([^"\'?>\s]+)', html or "", re.I):
        found.append(m)
    found += EMAIL_RE.findall(re.sub(r"<[^>]+>", " ", html or ""))
    out, seen = [], set()
    for e in found:
        e = e.strip().strip(".,;:)").lower()
        if valid_email(e) and e not in seen:
            seen.add(e)
            out.append(e)
    return out


def normalize_phone(value: str) -> str:
    raw = clean_text(value)
    digits = re.sub(r"\D", "", raw)
    if len(digits) < 7 or len(digits) > 15:
        return ""
    return ("+" if raw.startswith("+") else "") + digits


def extract_phones(html: str) -> List[str]:
    found = re.findall(r'tel:([^"\'\s>]+)', html or "", re.I)
    text = re.sub(r"<[^>]+>", " ", html or "")
    # Text phones must look like real numbers: 10+ digits, a +country
    # prefix, or (area) format — bare digit runs are prices/IDs, not phones.
    found += [m for m in PHONE_RE.findall(text)
              if len(re.sub(r"\D", "", m)) >= 10
              or m.strip().startswith(("+", "("))]
    out, seen = [], set()
    for p in found:
        n = normalize_phone(p)
        if n and n not in seen:
            seen.add(n)
            out.append(n)
    return out


def json_ld_objects(html: str) -> List[dict]:
    objects: List[dict] = []
    for block in re.findall(
            r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>',
            html or "", re.I | re.S):
        try:
            data = json.loads(block.strip())
        except (ValueError, TypeError):
            continue
        stack = data if isinstance(data, list) else [data]
        while stack:
            item = stack.pop()
            if isinstance(item, dict):
                objects.append(item)
                for v in item.values():
                    if isinstance(v, (dict, list)):
                        stack.append(v if isinstance(v, dict) else v)
                        if isinstance(v, list):
                            stack.extend(x for x in v if isinstance(x, dict))
    return objects


def soup(html: str):
    from bs4 import BeautifulSoup
    return BeautifulSoup(html or "", "html.parser")


def meta_content(html: str, *names: str) -> str:
    s = soup(html)
    for name in names:
        tag = (s.find("meta", attrs={"property": name})
               or s.find("meta", attrs={"name": name}))
        if tag and tag.get("content"):
            return clean_text(tag["content"])
    return ""


def page_title(html: str) -> str:
    s = soup(html)
    return clean_text(s.title.get_text()) if s.title else ""


def write_csv(path, columns: List[str], rows: Iterable[Dict]) -> int:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    rows = list(rows)
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
    return len(rows)


def dedupe(rows: List[Dict], key_fields: List[str]) -> List[Dict]:
    seen, out = set(), []
    for row in rows:
        key = tuple(clean_text(row.get(f, "")).lower() for f in key_fields)
        if any(key) and key in seen:
            continue
        seen.add(key)
        out.append(row)
    return out


def read_url_list(path: str) -> List[str]:
    urls = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        line = line.strip().strip(",")
        if line and not line.startswith("#"):
            urls.append(line.split(",")[0].strip())
    return urls
