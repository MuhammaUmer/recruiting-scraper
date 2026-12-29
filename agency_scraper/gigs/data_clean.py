"""Data entry / cleaning / enrichment tool.

Input CSV (any common headers) -> clean CSV + JSON report: dedupe,
normalize names/emails/phones/URLs, flag invalid rows, optionally fill
missing public email/phone/company from the row's own website
(--enrich, published data only, robots-checked).
"""
from __future__ import annotations

import argparse
import csv
import json
import logging
import re
import sys
from pathlib import Path
from typing import Dict, List, Optional

from .common import (PoliteFetcher, clean_text, domain_of, extract_emails,
                     extract_phones, normalize_phone, normalize_url,
                     valid_email, write_csv)
from .completeness import gate_rows, write_gated_csv
from .leadgen import parse_company_page, scrape_company

logger = logging.getLogger("gigs.data_clean")
ALIASES = {
    "company": "Company", "company name": "Company", "business": "Company",
    "name": "Name", "contact": "Name", "contact name": "Name",
    "founder": "Name", "owner": "Name", "decision maker": "Name",
    "email": "Email", "e-mail": "Email", "email address": "Email",
    "phone": "Phone", "telephone": "Phone", "mobile": "Phone", "tel": "Phone",
    "website": "Website", "url": "Website", "site": "Website", "domain": "Website",
    "location": "Location", "city": "Location", "country": "Location",
    "niche": "Niche", "industry": "Niche", "category": "Niche",
    "role": "Role", "title": "Role", "job title": "Role",
}
COLUMNS = ["Company", "Name", "Role", "Email", "Phone", "Website",
           "Location", "Niche", "Flags"]


def normalize_name(value: str) -> str:
    value = clean_text(value)
    return value.title() if value.isupper() or value.islower() else value


def clean_rows(raw_rows: List[Dict], fetcher: Optional[PoliteFetcher] = None,
               enrich: bool = False) -> tuple:
    rows, seen, report = [], {}, {"input_rows": len(raw_rows), "duplicates_removed": 0,
                                  "invalid_emails": 0, "invalid_phones": 0,
                                  "enriched": 0, "flagged": 0}
    for raw in raw_rows:
        row = {c: "" for c in COLUMNS}
        for key, value in raw.items():
            col = ALIASES.get(clean_text(key).lower())
            if col and clean_text(value) and not row[col]:
                row[col] = clean_text(value)
        flags = []
        row["Company"] = normalize_name(row["Company"])
        row["Name"] = normalize_name(row["Name"])
        row["Email"] = row["Email"].lower().strip(" <>")
        if row["Email"] and not valid_email(row["Email"]):
            flags.append("invalid_email")
            report["invalid_emails"] += 1
            row["Email"] = ""
        if row["Phone"]:
            normalized = normalize_phone(row["Phone"])
            if not normalized:
                flags.append("invalid_phone")
                report["invalid_phones"] += 1
            row["Phone"] = normalized
        row["Website"] = normalize_url(row["Website"]) if row["Website"] else ""
        if row["Website"] and "." not in domain_of(row["Website"]):
            flags.append("invalid_website")
            row["Website"] = ""
        if enrich and fetcher is not None and row["Website"] and (
                not row["Email"] or not row["Phone"] or not row["Company"]
                or not row["Name"] or not row["Role"]
                or not row["Location"] or not row["Niche"]):
            try:
                # Same-site public pages (home/contact/about/team/footer)
                # via the leadgen scraper — published data only.
                found = scrape_company(row["Website"], fetcher)
                filled = False
                for col in ("Email", "Phone", "Company", "Location"):
                    if not row[col] and found.get(col):
                        row[col] = found[col]
                        filled = True
                if not row["Name"] and found.get("Founder/Decision Maker"):
                    row["Name"] = found["Founder/Decision Maker"]
                    filled = True
                if not row["Role"] and found.get("Role"):
                    row["Role"] = found["Role"]
                    filled = True
                if not row["Niche"] and found.get("Niche"):
                    row["Niche"] = found["Niche"]
                    filled = True
                if filled:
                    flags.append("enriched_from_website")
                    report["enriched"] += 1
            except Exception as exc:
                flags.append("enrich_failed")
                logger.info("data_clean enrich %s: %s", row["Website"], exc)
        for col in ("Company", "Name", "Role", "Email", "Phone",
                    "Website", "Location", "Niche"):
            if not row[col]:
                flags.append(f"missing_{col.lower()}")
        row["Flags"] = ";".join(flags)
        if flags:
            report["flagged"] += 1
        keys = [k for k in (row["Email"], domain_of(row["Website"]),
                            row["Company"].lower() + "|" + row["Name"].lower()
                            if row["Company"] and row["Name"] else "") if k]
        dup_index = next((seen[k] for k in keys if k in seen), None)
        if dup_index is not None:
            report["duplicates_removed"] += 1
            # keep the more complete duplicate, merge missing fields
            existing = rows[dup_index]
            for col in COLUMNS:
                if not existing[col] and row[col]:
                    existing[col] = row[col]
            for k in keys:
                seen.setdefault(k, dup_index)
            continue
        for k in keys:
            seen[k] = len(rows)
        rows.append(row)
    report["output_rows"] = len(rows)
    report["with_email"] = sum(1 for r in rows if r["Email"])
    _, _, completeness = gate_rows(rows, "data_clean")
    report["completeness"] = completeness
    return rows, report


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="data-clean",
        description="Data cleaning/enrichment: messy CSV -> clean CSV + report.")
    p.add_argument("--input", required=True, help="input CSV file")
    p.add_argument("--out", default="output/clean.csv")
    p.add_argument("--report", default="output/clean-report.json")
    p.add_argument("--enrich", action="store_true",
                   help="fill missing fields from each row's public website")
    args = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    with Path(args.input).open(newline="", encoding="utf-8-sig") as fh:
        raw = list(csv.DictReader(fh))
    rows, report = clean_rows(raw, PoliteFetcher() if args.enrich else None,
                              enrich=args.enrich)
    # Completeness gate: client file holds ONLY complete usable rows;
    # incomplete rows are flagged separately, never counted.
    gate = write_gated_csv(args.out, COLUMNS, rows, "data_clean")
    report = {**report, "completeness": gate}
    Path(args.report).parent.mkdir(parents=True, exist_ok=True)
    Path(args.report).write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps({**report, "out": args.out, "report": args.report}, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
