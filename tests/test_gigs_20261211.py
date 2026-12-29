"""Per-gig scraper tests (2026-12-11): offline fixtures, no network."""
import csv
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from agency_scraper.gigs.common import (PoliteFetcher, email_score,
                                        extract_emails, valid_email)
from agency_scraper.gigs.leadgen import (directory_company_urls,
                                         parse_company_page, scrape_leads)
from agency_scraper.gigs.recruiting import job_links, parse_job_page, scrape_jobs
from agency_scraper.gigs.web_extract import extract, from_cards, from_shopify_json
from agency_scraper.gigs.data_clean import clean_rows
from agency_scraper.gigs.white_label import branded_cover, branded_email, load_config

COMPANY_HTML = """
<html><head><title>Acme Beauty | Clean Skincare</title>
<meta property="og:site_name" content="Acme Beauty">
<meta name="description" content="Clean beauty retailer">
<script type="application/ld+json">{"@type":"Organization","name":"Acme Beauty",
"founder":{"@type":"Person","name":"Jane Smith"},
"address":{"addressLocality":"Austin","addressRegion":"TX","addressCountry":"US"}}</script>
</head><body><p>Founded by Jane Smith.</p>
<a href="mailto:hello@acmebeauty.example-shop.com">Email</a>
<a href="mailto:jane@acmebeauty.example-shop.com">Jane</a>
<a href="tel:+1-512-555-0100">Call</a>
<a href="/contact">Contact</a></body></html>"""

JOB_HTML = """
<html><head><title>Senior Engineer at HireCo</title>
<script type="application/ld+json">{"@type":"JobPosting","title":"Senior Engineer",
"datePosted":"2026-12-01","hiringOrganization":{"@type":"Organization","name":"HireCo"},
"jobLocation":{"@type":"Place","address":{"addressLocality":"London","addressCountry":"UK"}}}</script>
</head><body><h1>Senior Engineer</h1><a href="mailto:jobs@hireco.example-jobs.com">Apply</a></body></html>"""

LISTING_HTML = """
<html><body>
<div class="product-card"><a href="/p/1"><h3>Blue Widget</h3></a>
<span>$19.99</span><span>SKU: BW-100</span><img src="/img/bw.jpg"></div>
<div class="product-card"><a href="/p/2"><h3>Red Widget</h3></a>
<span>£24.50</span><img src="/img/rw.jpg"></div>
</body></html>"""


def fake_fetcher(pages):
    def fetch(url):
        for key, html in pages.items():
            if key in url:
                return html
        raise Exception(f"404 {url}")
    return PoliteFetcher(fetch_text=fetch, check_robots=False)


# ---- common
def test_email_validation_and_scoring():
    assert valid_email("jane@acme.com")
    assert not valid_email("jane@example.com")
    assert not valid_email("not-an-email")
    assert email_score("support@acme.com") == 1
    assert email_score("hello@acme.com") == 3
    assert email_score("jane@acme.com", "Jane Smith") == 5
    assert extract_emails('<a href="mailto:Info@Acme.com">x</a>') == ["info@acme.com"]


# ---- leadgen
def test_leadgen_parse_company():
    row = parse_company_page(COMPANY_HTML, "https://acmebeauty.example-shop.com/")
    assert row["Company"] == "Acme Beauty"
    assert row["Founder/Decision Maker"] == "Jane Smith"
    assert row["Email"] == "jane@acmebeauty.example-shop.com"  # founder beats hello
    assert row["Email Score"] == 5
    assert row["Phone"] == "+15125550100"
    assert "Austin" in row["Location"]


def test_leadgen_scrape_and_directory():
    fetcher = fake_fetcher({"acmebeauty": COMPANY_HTML})
    rows = scrape_leads(["https://acmebeauty.example-shop.com"], fetcher, "beauty")
    assert len(rows) == 1 and rows[0]["Niche"] == "beauty"
    directory = '<a href="https://shopone.com">One</a><a href="https://facebook.com/x">FB</a>'
    assert directory_company_urls(directory, "https://dir.example/list") == ["https://shopone.com/"]


# ---- recruiting
def test_recruiting_parse_job():
    row = parse_job_page(JOB_HTML, "https://hireco.example-jobs.com/jobs/1")
    assert row["Company"] == "HireCo"
    assert row["Role"] == "Senior Engineer"
    assert "London" in row["Location"]
    assert row["Date Posted"] == "2026-12-01"
    assert row["Email"] == "jobs@hireco.example-jobs.com"


def test_recruiting_listing_links():
    html = '<a href="/jobs/engineer">Eng</a><a href="/about">About</a><a href="/careers/designer">Des</a>'
    links = job_links(html, "https://hireco.example-jobs.com/careers")
    assert len(links) == 2
    fetcher = fake_fetcher({"/careers": html, "/jobs/engineer": JOB_HTML,
                            "/careers/designer": JOB_HTML})
    rows = scrape_jobs(["https://hireco.example-jobs.com/careers"], fetcher, listing=True)
    assert rows and rows[0]["Role"] == "Senior Engineer"


# ---- web extract
def test_web_extract_cards_and_shopify():
    rows = from_cards(LISTING_HTML, "https://shop.example/")
    assert len(rows) == 2
    assert rows[0]["Title"] == "Blue Widget" and rows[0]["Price"] == "19.99"
    assert rows[0]["SKU"] == "BW-100" and rows[1]["Currency"] == "GBP"
    data = {"products": [{"title": "Shoe", "handle": "shoe", "vendor": "Nike",
            "images": [{"src": "https://cdn/x.jpg"}],
            "variants": [{"price": "100.00", "sku": "DD1", "title": "10", "available": True}]}]}
    srows = from_shopify_json(data, "https://store.example/")
    assert srows[0]["SKU"] == "DD1" and srows[0]["URL"].endswith("/products/shoe")


def test_web_extract_html_route():
    fetcher = fake_fetcher({"shop.example/collections": LISTING_HTML})
    # products.json 404s in fixture -> falls through to cards
    rows = extract("https://shop.example/collections/all", fetcher)
    assert len(rows) == 2


# ---- data clean
def test_data_clean_dedupe_normalize_flag():
    raw = [
        {"Company Name": "ACME BEAUTY", "Email": "HELLO@acme.com",
         "Phone": "+1 512-555-0100", "Website": "acme.com"},
        {"Company Name": "Acme Beauty", "Email": "hello@acme.com",
         "Phone": "", "Website": "https://acme.com"},
        {"Company Name": "Bad Co", "Email": "not-valid", "Phone": "12",
         "Website": ""},
    ]
    rows, report = clean_rows(raw)
    assert report["input_rows"] == 3
    assert report["duplicates_removed"] == 1
    assert report["invalid_emails"] == 1
    assert rows[0]["Email"] == "hello@acme.com"
    assert rows[0]["Website"] == "https://acme.com"
    assert "missing_email" in rows[1]["Flags"]


def test_data_clean_enrich_from_website():
    raw = [{"Company": "", "Email": "", "Website": "acmebeauty.example-shop.com"}]
    fetcher = fake_fetcher({"acmebeauty": COMPANY_HTML})
    rows, report = clean_rows(raw, fetcher, enrich=True)
    assert rows[0]["Company"] == "Acme Beauty"
    assert rows[0]["Email"] == "jane@acmebeauty.example-shop.com"
    assert report["enriched"] == 1


# ---- white label
def test_white_label_branding():
    config = load_config(None, {"agency_name": "Growth Agency",
                                "agency_email": "hi@growth.example"})
    summary = {"prospect": "Acme", "domain": "acme.com", "email": "a@acme.com",
               "competitors": [{"name": "Rival", "domain": "rival.com"}],
               "total_products_scraped": 500,
               "matches": {"total": 42, "cheaper_you": 10,
                           "cheaper_competitor": 5, "same_price": 27}}
    email = branded_email(summary, config)
    assert "Growth Agency" in email and "42 matching" in email
    assert "PriceEye" not in email and "Vexlera" not in email
    assert "Growth Agency" in branded_cover(summary, config)


# ---- leadgen real-use regressions (2026-12-11, 5 agency homepages)
def test_leadgen_nested_credential_org_is_not_company():
    html = """<html><head><title>Magnetif | Digital Marketing</title>
    <meta property="og:site_name" content="Magnetif">
    <script type="application/ld+json">{"@type":"Organization","name":"Magnetif",
    "url":"https://magnetif.co.uk/","memberOf":{"@type":"Organization",
    "name":"Digital Marketing Institute","url":"https://digitalmarketinginstitute.com/"}}
    </script></head><body><a href="mailto:contact@magnetif.co.uk">c</a>
    <p>Razvan Radulescu Founder &amp; MD</p></body></html>"""
    row = parse_company_page(html, "https://magnetif.co.uk/")
    assert row["Company"] == "Magnetif"
    assert row["Founder/Decision Maker"] == "Razvan Radulescu"
    assert row["Email"] == "contact@magnetif.co.uk" and row["Email Score"] == 3


def test_leadgen_founder_name_role_variants():
    cases = [
        ("<p>James Aston, Founder &amp; Director</p>", "James Aston"),
        ("<p>Francisco Contreras Founder</p>", "Francisco Contreras"),
        ("<p>Founder &amp; Director: Jane Smith</p>", "Jane Smith"),
        ("<p>Elliott Haydon &amp; Dan Power, Co-founders</p>",
         "Elliott Haydon & Dan Power"),
        # testimonial founder of another company must not be taken
        ("<p>Client Jane Smith, Founder of OtherCo, said great things.</p>", ""),
    ]
    for body, expected in cases:
        row = parse_company_page(f"<html><body>{body}</body></html>",
                                 "https://agency.example-shop.com/")
        assert row["Founder/Decision Maker"] == expected, body


def test_leadgen_single_name_founder_expanded_and_about_followed():
    home = """<html><head><title>Sabre Digital</title>
    <script type="application/ld+json">{"@type":"Organization",
    "name":"Sabre Digital","url":"https://www.sabredigital.co.uk/",
    "founder":{"@type":"Person","name":"Harry"}}</script></head>
    <body><a href="mailto:hello@sabredigital.co.uk">h</a>
    <a href="/contact">Contact</a><a href="/pages/about">About</a></body></html>"""
    about = "<html><body><p>Harry Steadman-Williamson, Founder</p></body></html>"
    fetcher = fake_fetcher({"/pages/about": about, "sabredigital.co.uk/": home})
    rows = scrape_leads(["https://www.sabredigital.co.uk/"], fetcher)
    assert rows[0]["Founder/Decision Maker"] == "Harry Steadman-Williamson"
    assert rows[0]["Email"] == "hello@sabredigital.co.uk"


def test_leadgen_prefers_own_domain_email():
    html = """<html><body><a href="mailto:jane@partner.example.com">p</a>
    <a href="mailto:hello@agency.example-shop.com">h</a></body></html>"""
    row = parse_company_page(html, "https://agency.example-shop.com/")
    assert row["Email"] == "hello@agency.example-shop.com"


def test_leadgen_generic_inbox_does_not_beat_hello():
    html = """<html><body><a href="mailto:enquiries@agency.example-shop.com">e</a>
    <a href="mailto:hello@agency.example-shop.com">h</a></body></html>"""
    row = parse_company_page(html, "https://agency.example-shop.com/")
    assert row["Email"] == "hello@agency.example-shop.com"
    assert row["Email Score"] == 3
