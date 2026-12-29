"""Completeness gate for every gig scraper (Umer, 2026-12-11).

Rule: data must be clean, neat and usable — nothing missing. A row
with any required field missing or invalid is NOT sellable: it is
excluded from the client sample/output and written, clearly flagged
with its missing fields, to a separate ``-incomplete.csv``. It is
never counted in sample/report numbers. Enrichment (other public
pages of the same site) happens in each scraper before this gate;
the gate itself never guesses or invents a value.

Every gated run also writes ``<stem>-completeness.json``:
total / complete / excluded and missing count + rate per field.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Dict, List, Tuple

from .common import (clean_text, dedupe, normalize_phone, normalize_url,
                     valid_email, write_csv)

# Required = every data column of the gig. Flags/notes columns are not
# data and are not required. White-label/PriceEye matching rows must
# carry both sides fully (image, product, brand, SKU, prices, URLs).
REQUIRED_FIELDS: Dict[str, List[str]] = {
    "leadgen": ["Company", "Website", "Founder/Decision Maker", "Role",
                "Email", "Email Score", "Email Source URL", "Phone",
                "Niche", "Location", "Source URL"],
    "recruiting": ["Company", "Role", "Location", "Contact", "Email",
                   "Posting URL", "Date Posted", "Source URL"],
    "web_extract": ["Title", "Price", "Currency", "SKU", "Image URL",
                    "URL", "Attributes", "Source URL"],
    "data_clean": ["Company", "Name", "Role", "Email", "Phone",
                   "Website", "Location", "Niche"],
    "white_label_matching": [
        "Image URL", "Product", "Brand", "SKU", "Your Price USD",
        "Competitor Store", "Competitor Product", "Competitor SKU",
        "Competitor Price USD", "Difference USD (You - Competitor)",
        "Who Is Cheaper", "Your Availability",
        "Competitor Availability", "Your Product URL",
        "Competitor Product URL", "Competitor Image URL", "Match Basis"],
    # Compare-At/Variant are not required: blank compare-at means "no
    # sale price published", not missing data.
    "priceeye_product": ["Store", "Product Title", "Brand", "SKU",
                         "Image URL", "Price USD", "Availability",
                         "Product URL", "Category"],
}

_URL_FIELDS = {"Website", "Email Source URL", "Source URL", "Posting URL",
               "Image URL", "URL", "Your Product URL",
               "Competitor Product URL", "Competitor Image URL",
               "Product URL"}
_PRICE_FIELDS = {"Price", "Price USD", "Your Price USD", "Competitor Price USD"}
_NAME_FIELDS = {"Founder/Decision Maker", "Name", "Contact"}
_SORT_KEYS = {
    "leadgen": ["Company", "Email"],
    "recruiting": ["Company", "Role"],
    "web_extract": ["Title", "SKU"],
    "data_clean": ["Company", "Name", "Email"],
    "white_label_matching": ["Brand", "Product"],
    "priceeye_product": ["Store", "Brand", "Product Title", "SKU"],
}
_DEDUPE_KEYS = {
    "leadgen": ["Website", "Email"],
    "recruiting": ["Company", "Role", "Posting URL"],
    "web_extract": ["URL", "SKU", "Price"],
    "data_clean": ["Email", "Website"],
    "white_label_matching": ["Your Product URL", "Competitor Product URL"],
    "priceeye_product": ["Product URL", "SKU", "Price USD"],
}


def _valid(field: str, value) -> bool:
    text = clean_text(value)
    if not text or text in ("{}", "[]", "null", "None", "nan", "-"):
        return False
    if field == "Email":
        return valid_email(text)
    if field == "Phone":
        return bool(normalize_phone(text))
    if field in _URL_FIELDS:
        return bool(re.match(r"https?://[^\s]+\.[^\s]+", text, re.I))
    if field in _PRICE_FIELDS:
        try:
            return float(text.replace(",", "")) > 0
        except ValueError:
            return False
    if field == "Difference USD (You - Competitor)":
        try:
            float(text.replace(",", ""))
            return True
        except ValueError:
            return False
    if field == "Currency":
        return bool(re.fullmatch(r"[A-Z]{3}", text.upper()))
    if field == "Email Score":
        return text in ("1", "2", "3", "4", "5")
    if field == "Date Posted":
        return bool(re.fullmatch(r"20\d{2}-\d{2}-\d{2}", text))
    if field in _NAME_FIELDS:
        # A decision maker / contact must be a full name, not "Harry".
        return len(re.findall(r"[A-Za-z][A-Za-z'-]+", text)) >= 2
    if field == "Attributes":
        try:
            parsed = json.loads(text)
            return isinstance(parsed, dict) and bool(parsed)
        except (ValueError, TypeError):
            return False
    return True


def normalize_row(row: Dict, gig: str) -> Dict:
    out = {}
    for key, value in row.items():
        if key.startswith("_"):
            continue
        text = clean_text(value)
        if key == "Email":
            text = text.lower()
        elif key == "Phone" and text:
            text = normalize_phone(text) or text
        elif key in _URL_FIELDS and text:
            text = normalize_url(text)
        elif key in _PRICE_FIELDS and text:
            try:
                text = f"{float(text.replace(',', '')):.2f}"
            except ValueError:
                pass
        elif key == "Currency":
            text = text.upper()
        out[key] = text
    return out


def missing_fields(row: Dict, gig: str) -> List[str]:
    return [f for f in REQUIRED_FIELDS[gig] if not _valid(f, row.get(f, ""))]


def gate_rows(rows: List[Dict], gig: str, sort_keys=None) -> Tuple[List[Dict], List[Dict], Dict]:
    """-> (complete sellable rows, flagged incomplete rows, report).

    Complete rows are normalized, deduped and sorted. Incomplete rows
    carry a 'Missing Fields' column and are never counted as usable.
    """
    if gig not in REQUIRED_FIELDS:
        raise ValueError(f"unknown gig {gig!r}")
    normalized = [normalize_row(r, gig) for r in rows]
    normalized = dedupe(normalized, _DEDUPE_KEYS[gig])
    complete, incomplete = [], []
    missing_per_field = {f: 0 for f in REQUIRED_FIELDS[gig]}
    for row in normalized:
        missing = missing_fields(row, gig)
        for f in missing:
            missing_per_field[f] += 1
        if missing:
            incomplete.append({**row, "Missing Fields": "; ".join(missing)})
        else:
            complete.append(row)
    sort_keys = _SORT_KEYS[gig] if sort_keys is None else sort_keys
    complete.sort(key=lambda r: tuple(r.get(k, "").lower() for k in sort_keys))
    incomplete.sort(key=lambda r: tuple(r.get(k, "").lower() for k in sort_keys))
    total = len(normalized)
    report = {
        "gig": gig,
        "required_fields": REQUIRED_FIELDS[gig],
        "total_rows": total,
        "complete_rows": len(complete),
        "excluded_incomplete_rows": len(incomplete),
        "complete_rate": round(len(complete) / total, 4) if total else 0.0,
        "missing_per_field": missing_per_field,
        "missing_rate_per_field": {
            f: round(c / total, 4) if total else 0.0
            for f, c in missing_per_field.items()},
        "rule": "Only complete rows are sellable/counted; incomplete rows "
                "are flagged in the -incomplete.csv, never sent to a client.",
    }
    return complete, incomplete, report


def write_gated_csv(path, columns: List[str], rows: List[Dict], gig: str,
                    report_path=None, incomplete_path=None,
                    sort_keys=None) -> Dict:
    """Write ONLY complete rows to ``path`` (the client/sample file).

    Incomplete rows go to ``<stem>-incomplete.csv`` flagged with their
    missing fields; the completeness report goes to
    ``<stem>-completeness.json``. Returns the report dict with paths.
    """
    path = Path(path)
    complete, incomplete, report = gate_rows(rows, gig, sort_keys)
    write_csv(path, columns, complete)
    inc_path = Path(incomplete_path) if incomplete_path else \
        path.with_name(path.stem + "-incomplete.csv")
    write_csv(inc_path, columns + ["Missing Fields"], incomplete)
    rep_path = Path(report_path) if report_path else \
        path.with_name(path.stem + "-completeness.json")
    rep_path.parent.mkdir(parents=True, exist_ok=True)
    report = {**report, "out": str(path), "incomplete_out": str(inc_path),
              "report_out": str(rep_path)}
    rep_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report
