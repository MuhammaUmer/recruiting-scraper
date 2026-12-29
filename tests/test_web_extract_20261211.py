"""web_extract regression tests (2026-12-11): offline, from live-store
findings on packershoes.com / lemonlaine.com / scrapeme.live."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

import pytest

from agency_scraper.gigs.common import PoliteFetcher
from agency_scraper.gigs.web_extract import (_price_match, extract,
                                             from_cards, from_json_ld,
                                             from_shopify_json)

BASE = "https://shop.example/"


def card(inner):
    return f'<div class="product-card">{inner}</div>'


def fake_fetcher(pages):
    def fetch(url):
        for key, body in pages.items():
            if key in url:
                return body
        raise Exception(f"404 {url}")
    return PoliteFetcher(fetch_text=fetch, check_robots=False)


# ---- price parsing
@pytest.mark.parametrize("text,price,currency", [
    ("$19.99", "19.99", "USD"), ("£24.50", "24.50", "GBP"),
    ("€1.299,00", "1299.00", "EUR"), ("€49,95", "49.95", "EUR"),
    ("$1,299.00", "1299.00", "USD"), ("A$59.00", "59.00", "AUD"),
    ("CA$59.00", "59.00", "CAD"), ("59.00 USD", "59.00", "USD"),
    ("USD 59.99", "59.99", "USD"), ("¥1200", "1200", "JPY"),
])
def test_price_formats(text, price, currency):
    assert _price_match(text) == (price, currency)


def test_cards_was_price_not_picked():
    rows = from_cards(card('<a href="/p/1"><h3>Widget A</h3></a>'
                           '<s>$100.00</s><span class="compare-at">$90.00</span>'
                           '<span>$79.99</span>'), BASE)
    assert rows[0]["Price"] == "79.99"


def test_cards_nav_junk_dropped_but_selector_keeps():
    html = ('<ul><li class="product-menu"><a href="/collections">'
            'Shop Products</a></li></ul>'
            + card('<a href="/p/1"><h3>Widget A</h3></a><span>$10.00</span>'))
    assert [r["Title"] for r in from_cards(html, BASE)] == ["Widget A"]
    rows = from_cards('<div class="listing"><a href="/x">No Price Row</a></div>',
                      BASE, container=".listing")
    assert len(rows) == 1


def test_cards_lazy_and_srcset_images():
    rows = from_cards(card('<a href="/p/1"><h3>Widget A</h3></a><span>$10</span>'
                           '<img src="data:image/gif;base64,R0l" '
                           'data-src="/real.jpg">'), BASE)
    assert rows[0]["Image URL"] == "https://shop.example/real.jpg"
    rows = from_cards(card('<a href="/p/1"><h3>Widget A</h3></a><span>$10</span>'
                           '<img srcset="/small.jpg 300w, /big.jpg 900w">'), BASE)
    assert rows[0]["Image URL"] == "https://shop.example/big.jpg"
    rows = from_cards(card('<a href="/p/1"><h3>Widget A</h3></a><span>$10</span>'
                           '<img>'), BASE)
    assert rows[0]["Image URL"] == ""  # not the homepage URL


def test_cards_sku_prose_and_real():
    rows = from_cards(card('<a href="/p/1"><h3>Widget A</h3></a><span>$10</span>'
                           '<p>Style: modern minimalist</p>'), BASE)
    assert rows[0]["SKU"] == ""
    rows = from_cards(card('<a href="/p/1"><h3>Widget A</h3></a><span>$10</span>'
                           '<p>Style: DD1391-100</p>'), BASE)
    assert rows[0]["SKU"] == "DD1391-100"


def test_cards_title_attr_alt_and_link_choice():
    rows = from_cards(card('<h3><a href="/p/1" title="A Light in the Attic">'
                           'A Light in the ...</a></h3><span>£51.77</span>'), BASE)
    assert rows[0]["Title"] == "A Light in the Attic"
    rows = from_cards(card('<a href="/p/1"><img src="/a.jpg" '
                           'alt="Widget A Deluxe"></a><span>$10.00</span>'), BASE)
    assert rows[0]["Title"] == "Widget A Deluxe"
    rows = from_cards(card('<a href="/wishlist/add/1">save</a>'
                           '<a href="/p/1"><h3>Widget A</h3></a>'
                           '<span>$10.00</span>'), BASE)
    assert rows[0]["URL"] == "https://shop.example/p/1"


def test_cards_nested_wrapper_not_duplicated():
    html = ('<div class="product-grid">'
            + card('<a href="/p/1"><h3>Widget A</h3></a><span>$10.00</span>')
            + card('<a href="/p/2"><h3>Widget B</h3></a><span>$20.00</span>')
            + '</div>')
    assert [r["Title"] for r in from_cards(html, BASE)] == ["Widget A", "Widget B"]


# ---- JSON-LD
def test_json_ld_type_list_aggregate_and_relative_image():
    html = ('<script type="application/ld+json">{"@type":["Product"],'
            '"name":"Typed","sku":"TL1","image":"/img/tl.jpg",'
            '"offers":{"@type":"AggregateOffer","lowPrice":"15.00",'
            '"priceCurrency":"EUR"}}</script>')
    rows = from_json_ld(html, BASE)
    assert len(rows) == 1
    assert rows[0]["Price"] == "15.00" and rows[0]["Currency"] == "EUR"
    assert rows[0]["Image URL"] == "https://shop.example/img/tl.jpg"


def test_json_ld_dedupes_and_formats_numeric_price():
    block = ('<script type="application/ld+json">{"@type":"Product",'
             '"name":"Dup","sku":"D1","offers":{"price":9.5,'
             '"priceCurrency":"USD"}}</script>')
    rows = from_json_ld(block + block, BASE)
    assert len(rows) == 1 and rows[0]["Price"] == "9.50"


def test_json_ld_itemlist_products():
    html = ('<script type="application/ld+json">{"@type":"ItemList",'
            '"itemListElement":[{"@type":"ListItem","item":'
            '{"@type":"Product","name":"Listed","url":"/p/9",'
            '"offers":{"price":"3.00","priceCurrency":"GBP"}}}]}</script>')
    rows = from_json_ld(html, BASE)
    assert len(rows) == 1 and rows[0]["Title"] == "Listed"


# ---- Shopify
def test_shopify_variant_image_currency_and_none_price():
    data = {"products": [{"title": "Shoe", "handle": "shoe",
            "images": [{"id": 1, "src": "https://cdn/red.jpg"}],
            "variants": [
                {"price": "100.00", "sku": "RED-10", "title": "Red / 10",
                 "featured_image": {"src": "https://cdn/red10.jpg"}},
                {"price": None, "sku": None, "title": "Blue / 10",
                 "featured_image": {"src": "//cdn/blue10.jpg"}}]}]}
    rows = from_shopify_json(data, BASE, currency="USD")
    assert rows[0]["Image URL"] == "https://cdn/red10.jpg"
    assert rows[1]["Image URL"] == "https://cdn/blue10.jpg"
    assert rows[1]["Price"] == "" and rows[1]["SKU"] == ""
    assert all(r["Currency"] == "USD" for r in rows)


def _shopify_page(start, count):
    return json.dumps({"products": [
        {"title": f"P{i}", "handle": f"p{i}", "images": [],
         "variants": [{"price": "1.00", "sku": f"S{i}", "title": "Default"}]}
        for i in range(start, start + count)]})


def test_extract_shopify_paginates_and_gets_currency():
    fetcher = fake_fetcher({
        "products.json?limit=250&page=1": _shopify_page(0, 250),
        "products.json?limit=250&page=2": _shopify_page(250, 3),
        "meta.json": json.dumps({"currency": "USD"}),
    })
    rows = extract("https://store.example", fetcher, limit=1000)
    assert len(rows) == 253
    assert all(r["Currency"] == "USD" for r in rows)


def test_extract_shopify_collection_scope():
    seen = []

    def fetch(url):
        seen.append(url)
        if "collections/masks/products.json" in url:
            return _shopify_page(0, 2)
        if "meta.json" in url:
            return json.dumps({"currency": "USD"})
        raise Exception(f"404 {url}")

    fetcher = PoliteFetcher(fetch_text=fetch, check_robots=False)
    rows = extract("https://store.example/collections/masks", fetcher)
    assert len(rows) == 2
    assert not any(u.endswith("/products.json?limit=250&page=1")
                   and "collections" not in u for u in seen)


def test_extract_shopify_single_product_url():
    fetcher = fake_fetcher({
        "products/shoe.json": json.dumps({"product": {
            "title": "Shoe", "handle": "shoe", "images": [],
            "variants": [{"price": "5.00", "sku": "SH1", "title": "10"}]}}),
        "meta.json": json.dumps({"currency": "GBP"}),
    })
    rows = extract("https://store.example/products/shoe", fetcher)
    assert len(rows) == 1 and rows[0]["Currency"] == "GBP"


# ---- HTML merge behaviour
LISTING_WITH_LD = (
    '<script type="application/ld+json">{"@type":"Product","name":"Widget A",'
    '"url":"/p/1","sku":"WA-1","offers":{"price":"10.00",'
    '"priceCurrency":"USD"}}</script>'
    + card('<a href="/p/1"><h3>Widget A</h3></a><span>$10.00</span>'
           '<img src="/a.jpg">')
    + card('<a href="/p/2"><h3>Widget B</h3></a><span>$20.00</span>'))


def test_extract_merges_json_ld_with_cards():
    fetcher = fake_fetcher({"shop.example/list": LISTING_WITH_LD})
    rows = extract("https://shop.example/list", fetcher)
    assert len(rows) == 2  # not just the single JSON-LD row
    a = next(r for r in rows if r["Title"] == "Widget A")
    assert a["SKU"] == "WA-1" and a["Image URL"].endswith("/a.jpg")


def test_extract_product_page_not_polluted_by_related_cards():
    html = ('<script type="application/ld+json">{"@type":"Product",'
            '"name":"Widget A","url":"https://shop.example/p/1",'
            '"offers":{"price":"10.00","priceCurrency":"USD"}}</script>'
            + card('<a href="/p/2"><h3>Related B</h3></a><span>$20.00</span>'))
    fetcher = fake_fetcher({"shop.example/p/1": html})
    rows = extract("https://shop.example/p/1", fetcher)
    assert [r["Title"] for r in rows] == ["Widget A"]


def test_extract_rejects_bad_limit():
    with pytest.raises(ValueError):
        extract("https://shop.example/", fake_fetcher({}), limit=0)


def test_cards_product_price_sub_element_not_a_card():
    # books.toscrape shape: article.product_pod > div.product_price
    html = ('<article class="product_pod"><div class="image_container">'
            '<a href="/p/1"><img src="/a.jpg" alt="Book One"></a></div>'
            '<h3><a href="/p/1" title="Book One Full Title">Book One...</a></h3>'
            '<div class="product_price"><p class="price_color">£51.77</p></div>'
            '</article>')
    rows = from_cards(html, BASE)
    assert len(rows) == 1
    assert rows[0]["Title"] == "Book One Full Title"
    assert rows[0]["Price"] == "51.77" and rows[0]["Currency"] == "GBP"
