"""Completeness gate tests (Umer 2026-12-11): nothing missing ships.

Only complete rows are sellable/counted; incomplete rows are flagged
in a separate file with their missing fields.
"""
import csv
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from agency_scraper.gigs.common import PoliteFetcher
from agency_scraper.gigs.completeness import (REQUIRED_FIELDS, gate_rows,
                                              missing_fields,
                                              write_gated_csv)
from agency_scraper.gigs.data_clean import clean_rows
from agency_scraper.gigs.leadgen import COLUMNS as LEAD_COLUMNS, scrape_leads
from agency_scraper.gigs.recruiting import scrape_jobs
from agency_scraper.gigs.web_extract import extract

LEAD = {"Company": "Acme Beauty", "Website": "https://acme.com",
        "Founder/Decision Maker": "Jane Smith", "Role": "Founder/Owner",
        "Email": "jane@acme.com", "Email Score": 5,
        "Email Source URL": "https://acme.com/contact",
        "Phone": "+15125550100", "Niche": "beauty",
        "Location": "Austin, TX, US", "Source URL": "https://acme.com"}


def test_gate_excludes_and_flags_incomplete():
    incomplete = {**LEAD, "Company": "No Phone Co", "Website": "https://np.com",
                  "Email": "hello@np.com", "Phone": "", "Location": ""}
    complete, flagged, report = gate_rows([LEAD, incomplete], "leadgen")
    assert len(complete) == 1 and complete[0]["Company"] == "Acme Beauty"
    assert len(flagged) == 1
    assert flagged[0]["Missing Fields"] == "Phone; Location"
    assert report["total_rows"] == 2 and report["complete_rows"] == 1
    assert report["excluded_incomplete_rows"] == 1
    assert report["missing_per_field"]["Phone"] == 1
    assert report["missing_rate_per_field"]["Phone"] == 0.5


def test_gate_validates_formats_not_just_presence():
    bad = {**LEAD, "Email": "not-an-email", "Phone": "12",
           "Founder/Decision Maker": "Jane", "Email Score": 9}
    assert set(missing_fields(bad, "leadgen")) == {
        "Email", "Phone", "Founder/Decision Maker", "Email Score"}


def test_write_gated_csv_only_complete_in_client_file(tmp_path):
    out = tmp_path / "leads.csv"
    report = write_gated_csv(out, LEAD_COLUMNS,
                             [LEAD, {**LEAD, "Email": "", "Website": "https://x.com"}],
                             "leadgen")
    rows = list(csv.DictReader(out.open()))
    assert len(rows) == 1 and all(r[c] for c in REQUIRED_FIELDS["leadgen"]
                                  for r in rows)
    flagged = list(csv.DictReader(
        (tmp_path / "leads-incomplete.csv").open()))
    assert len(flagged) == 1 and "Email" in flagged[0]["Missing Fields"]
    saved = json.loads((tmp_path / "leads-completeness.json").read_text())
    assert saved["complete_rows"] == report["complete_rows"] == 1


def test_every_gig_has_required_fields():
    for gig in ("leadgen", "recruiting", "web_extract", "data_clean",
                "white_label_matching", "priceeye_product"):
        assert REQUIRED_FIELDS[gig], gig
        complete, flagged, _ = gate_rows([{}], gig)
        assert complete == [] and len(flagged) == 1


def test_web_extract_sku_missing_row_excluded():
    row = {"Title": "Widget", "Price": "19.99", "Currency": "USD",
           "SKU": "", "Image URL": "https://x.com/i.jpg",
           "URL": "https://x.com/p/1", "Attributes": '{"vendor": "Acme"}',
           "Source URL": "https://x.com"}
    complete, flagged, report = gate_rows([row], "web_extract")
    assert complete == [] and flagged[0]["Missing Fields"] == "SKU"
    assert report["missing_per_field"]["SKU"] == 1


def _fetcher(pages):
    def fetch(url):
        for key, html in pages.items():
            if key in url:
                return html
        raise Exception(f"404 {url}")
    return PoliteFetcher(fetch_text=fetch, check_robots=False)


def test_leadgen_enriches_phone_location_from_contact_page():
    home = """<html><head><title>Acme Beauty</title>
    <meta property="og:site_name" content="Acme Beauty"></head><body>
    <p>Founded by Jane Smith.</p>
    <a href="mailto:jane@acmebeauty.example-shop.com">Jane</a>
    <a href="/contact">Contact</a></body></html>"""
    contact = """<html><body><a href="tel:+1-512-555-0100">Call</a>
    <script type="application/ld+json">{"@type":"Organization",
    "name":"Acme Beauty","url":"https://acmebeauty.example-shop.com/",
    "address":{"addressLocality":"Austin","addressRegion":"TX",
    "addressCountry":"US"}}</script></body></html>"""
    fetcher = _fetcher({"/contact": contact,
                        "acmebeauty.example-shop.com": home})
    rows = scrape_leads(["https://acmebeauty.example-shop.com"], fetcher,
                        "beauty")
    assert rows[0]["Phone"] == "+15125550100"
    assert "Austin" in rows[0]["Location"]
    complete, flagged, _ = gate_rows(rows, "leadgen")
    assert len(complete) == 1 and flagged == []


def test_recruiting_enriches_contact_email_from_org_site():
    job = """<html><head><title>Senior Engineer, HireCo</title>
    <script type="application/ld+json">{"@type":"JobPosting",
    "title":"Senior Engineer","datePosted":"2026-12-01",
    "hiringOrganization":{"@type":"Organization","name":"HireCo",
    "url":"https://hireco.example-jobs.com"},
    "jobLocation":{"@type":"Place","address":
    {"addressLocality":"London","addressCountry":"UK"}}}</script>
    </head><body><h1>Senior Engineer</h1></body></html>"""
    org = """<html><head><title>HireCo</title></head><body>
    <p>Founded by Jane Smith.</p>
    <a href="mailto:jane@hireco.example-jobs.com">Jane</a></body></html>"""
    fetcher = _fetcher({"/jobs/1": job, "hireco.example-jobs.com": org})
    rows = scrape_jobs(["https://hireco.example-jobs.com/jobs/1"], fetcher)
    assert rows[0]["Contact"] == "Jane Smith"
    assert rows[0]["Email"] == "jane@hireco.example-jobs.com"
    complete, flagged, _ = gate_rows(rows, "recruiting")
    assert len(complete) == 1 and flagged == []


def test_web_extract_enriches_sku_from_product_page():
    listing = """<html><body><div class="product-card">
    <a href="/p/1"><h3>Blue Widget</h3></a><span>$19.99</span>
    <img src="/img/bw.jpg"></div></body></html>"""
    product = """<html><head><script type="application/ld+json">
    {"@type":"Product","name":"Blue Widget","sku":"BW-100",
    "image":"https://shop.example/img/bw.jpg",
    "offers":{"@type":"Offer","price":"19.99","priceCurrency":"USD",
    "url":"https://shop.example/p/1"}}</script></head>
    <body><h1>Blue Widget</h1></body></html>"""
    fetcher = _fetcher({"/collections": listing, "/p/1": product})
    rows = extract("https://shop.example/collections/all", fetcher)
    assert rows[0]["SKU"] == "BW-100"


def test_data_clean_report_carries_completeness():
    raw = [{"Company": "Acme", "Name": "Jane Smith", "Role": "Founder",
            "Email": "jane@acme.com", "Phone": "+1 512-555-0100",
            "Website": "acme.com", "Location": "Austin", "Niche": "beauty"},
           {"Company": "Half Co", "Email": "", "Website": "half.com"}]
    rows, report = clean_rows(raw)
    assert report["completeness"]["complete_rows"] == 1
    assert report["completeness"]["excluded_incomplete_rows"] == 1
    assert "missing_email" in rows[1]["Flags"]
