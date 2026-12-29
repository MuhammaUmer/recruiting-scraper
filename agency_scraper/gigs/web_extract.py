"""Generic web scraping / data extraction: any public listing page -> rows.

Routes, in order: Shopify public catalogue JSON (``/products.json``,
``/collections/<handle>/products.json`` or ``/products/<handle>.json``
matching the requested URL, paginated, currency from ``/meta.json``),
then HTML: JSON-LD Product rows merged with generic repeated-card
extraction (title link + price + image + SKU). Output CSV or JSON:
title, price, currency, SKU, image, URL, attributes.

``limit`` caps variant rows returned; when it truncates a larger
catalogue a warning is logged (raise ``--limit`` for a full catalogue).
"""
from __future__ import annotations

import argparse
import json
import logging
import re
import sys
from pathlib import Path
from typing import Dict, List, Optional
from urllib.parse import urljoin, urlparse

from .common import (PoliteFetcher, clean_text, dedupe, domain_of,
                     json_ld_objects, normalize_url, soup, write_csv)
from .completeness import gate_rows, missing_fields, write_gated_csv

logger = logging.getLogger("gigs.web_extract")
COLUMNS = ["Title", "Price", "Currency", "SKU", "Image URL", "URL",
           "Attributes", "Source URL"]
# Longest symbol first so A$/CA$/US$ win over bare $ (=USD).
SYMBOL_CURRENCY = [("AU$", "AUD"), ("A$", "AUD"), ("CA$", "CAD"),
                   ("C$", "CAD"), ("NZ$", "NZD"), ("HK$", "HKD"),
                   ("US$", "USD"), ("R$", "BRL"), ("$", "USD"),
                   ("£", "GBP"), ("€", "EUR"), ("¥", "JPY"), ("₹", "INR")]
CURRENCY = dict(SYMBOL_CURRENCY)
_CODES = "USD|EUR|GBP|AUD|CAD|NZD|HKD|JPY|INR|CHF|BRL"
_NUM = r"\d{1,3}(?:[.,\s]\d{3})+(?:[.,]\d{1,2})?|\d+(?:[.,]\d{1,2})?"
PRICE_RE = re.compile(
    r"(?P<sym>" + "|".join(re.escape(s) for s, _ in SYMBOL_CURRENCY) +
    r")\s?(?P<symnum>" + _NUM + r")"
    r"|\b(?P<code1>" + _CODES + r")\s?(?P<codenum1>" + _NUM + r")"
    r"|(?P<codenum2>" + _NUM + r")\s?(?P<code2>" + _CODES + r")\b")
# Explicit "SKU:" label may be alpha-only; style/item/model prose
# ("Style: modern") must not become a SKU, so those require a digit.
SKU_RE = re.compile(r"\bSKU[:#\s]*([A-Z0-9][A-Z0-9\-_/]{2,})\b", re.I)
STYLE_SKU_RE = re.compile(
    r"\b(?:style|item|model)[:#\s]*([A-Z0-9][A-Z0-9\-]*\d[A-Z0-9\-]*)\b", re.I)
_BAD_LINK = re.compile(r"wishlist|quick|compare|add-to-cart|/cart\b", re.I)
_COMPARE_CLASS = re.compile(
    r"compare|was[-_ ]?price|old[-_ ]?price|list[-_ ]?price|rrp|strike", re.I)
_PLACEHOLDER_IMG = re.compile(r"placeholder|blank|spacer|loading|1x1", re.I)
MAX_SHOPIFY_PAGES = 50


def _row(title, price="", currency="", sku="", image="", url="",
         attrs=None, source=""):
    return {"Title": clean_text(title), "Price": _price_str(price),
            "Currency": clean_text(currency).upper(), "SKU": clean_text(sku),
            "Image URL": image or "", "URL": url,
            "Attributes": json.dumps(attrs or {}, ensure_ascii=False),
            "Source URL": source}


def _price_str(value) -> str:
    if value is None or value == "":
        return ""
    if isinstance(value, (int, float)):
        return f"{value:.2f}"
    text = clean_text(value)
    m = PRICE_RE.search(text)
    if m:  # e.g. JSON-LD price "$19.99" / "19.99 USD"
        return _parse_number(m.group("symnum") or m.group("codenum1")
                             or m.group("codenum2"))
    return text.replace(",", "") if re.fullmatch(r"[\d,]+(?:\.\d+)?", text) else text


def _parse_number(text: str) -> str:
    """Normalise 1,299.00 / 1.299,00 / 49,95 / 1.299 to a decimal string."""
    text = re.sub(r"\s", "", text or "")
    if "," in text and "." in text:
        if text.rfind(",") > text.rfind("."):  # 1.299,00
            text = text.replace(".", "").replace(",", ".")
        else:  # 1,299.00
            text = text.replace(",", "")
    elif "," in text:
        # 1,299 / 1,299,000 = thousands; 49,95 / 49,5 = decimal comma
        text = text.replace(",", "") if re.fullmatch(
            r"\d{1,3}(,\d{3})+", text) else text.replace(",", ".")
    elif re.fullmatch(r"\d{1,3}(\.\d{3})+", text):
        text = text.replace(".", "")  # €1.299 thousands, no cents
    return text


def _price_match(text: str):
    """First price in text -> (price_str, currency) or ('', '')."""
    m = PRICE_RE.search(text or "")
    if not m:
        return "", ""
    if m.group("sym"):
        return _parse_number(m.group("symnum")), CURRENCY[m.group("sym")]
    code = m.group("code1") or m.group("code2")
    return _parse_number(m.group("codenum1") or m.group("codenum2")), code


# ---------------------------------------------------------------- Shopify
def from_shopify_json(data: dict, base_url: str,
                      currency: str = "") -> List[Dict]:
    rows = []
    products = data.get("products")
    if products is None and isinstance(data.get("product"), dict):
        products = [data["product"]]
    for prod in products or []:
        if not isinstance(prod, dict):
            continue
        variants = prod.get("variants") or [{}]
        images = [i for i in (prod.get("images") or []) if isinstance(i, dict)]
        by_id = {i.get("id"): i.get("src", "") for i in images}
        handle = prod.get("handle") or ""
        url = urljoin(base_url, f"/products/{handle}") if handle else base_url
        for v in variants:
            if not isinstance(v, dict):
                continue
            featured = v.get("featured_image") or {}
            image = (featured.get("src") if isinstance(featured, dict) else "") \
                or by_id.get(v.get("image_id"), "") \
                or (images[0].get("src", "") if images else "")
            if image:
                image = urljoin(base_url, image)
            rows.append(_row(
                prod.get("title", ""), v.get("price", ""), currency,
                v.get("sku", ""), image, url,
                {"vendor": prod.get("vendor", ""),
                 "product_type": prod.get("product_type", ""),
                 "variant": v.get("title", ""),
                 "variant_id": v.get("id"),
                 "compare_at_price": v.get("compare_at_price"),
                 "available": v.get("available")},
                base_url))
    # Pagination overlap / repeated variants: exact dupes only, variants
    # sharing title+URL+price but differing SKU/variant are kept.
    return dedupe(rows, ["Title", "URL", "Price", "SKU", "Attributes"])


def _shopify_endpoint(url: str) -> str:
    """Catalogue endpoint matching the requested URL's scope."""
    parsed = urlparse(url)
    origin = f"{parsed.scheme}://{parsed.netloc}"
    path = parsed.path.rstrip("/")
    m = re.match(r"^(/collections/[^/]+)$", path)
    if m:
        return origin + m.group(1) + "/products.json"
    m = re.match(r"^(/products/[^/]+)$", path)
    if m:
        return origin + m.group(1) + ".json"
    return origin + "/products.json"


def _shopify_currency(fetcher, url: str) -> str:
    parsed = urlparse(url)
    try:
        data = json.loads(fetcher.get(
            f"{parsed.scheme}://{parsed.netloc}/meta.json"))
        return clean_text(data.get("currency", "")).upper()
    except Exception as exc:  # best effort; prices still usable
        logger.info("web_extract: meta.json currency unavailable (%s)", exc)
        return ""


def _from_shopify(fetcher, url: str, limit: int) -> List[Dict]:
    endpoint = _shopify_endpoint(url)
    single = endpoint.endswith(".json") and "/products/" in endpoint \
        and not endpoint.endswith("/products.json")
    rows: List[Dict] = []
    for page in range(1, MAX_SHOPIFY_PAGES + 1):
        sep = "&" if "?" in endpoint else "?"
        raw = fetcher.get(endpoint if single else
                          f"{endpoint}{sep}limit=250&page={page}")
        data = json.loads(raw)
        if not isinstance(data, dict) or not (
                data.get("products") or data.get("product")):
            break
        page_rows = from_shopify_json(data, url)
        rows = dedupe(rows + page_rows,
                      ["Title", "URL", "Price", "SKU", "Attributes"])
        n_products = len(data.get("products") or [data.get("product")])
        if single or n_products < 250:
            break
        if len(rows) >= limit:
            logger.warning(
                "web_extract: limit=%d truncates Shopify catalogue at %s "
                "(more products exist; raise --limit for the full set)",
                limit, endpoint)
            break
    else:
        logger.warning("web_extract: stopped at %d Shopify pages for %s",
                       MAX_SHOPIFY_PAGES, endpoint)
    if rows:
        currency = _shopify_currency(fetcher, url)
        for row in rows:
            row["Currency"] = currency
    return rows


# ---------------------------------------------------------------- JSON-LD
def _types(obj: dict) -> List[str]:
    t = obj.get("@type", "")
    return [str(x) for x in t] if isinstance(t, list) else [str(t)]


def _ld_image(image, base_url: str) -> str:
    if isinstance(image, list):
        image = image[0] if image else ""
    if isinstance(image, dict):
        image = image.get("url") or image.get("contentUrl") or ""
    return urljoin(base_url, image) if image else ""


def _ld_offer(obj: dict):
    offers = obj.get("offers") or {}
    if isinstance(offers, list):
        offers = next((o for o in offers if isinstance(o, dict)
                       and (o.get("price") or o.get("lowPrice"))),
                      offers[0] if offers else {})
    if not isinstance(offers, dict):
        return "", ""
    spec = offers.get("priceSpecification") or {}
    if isinstance(spec, list):
        spec = spec[0] if spec else {}
    if not isinstance(spec, dict):
        spec = {}
    price = (offers.get("price") or offers.get("lowPrice")
             or spec.get("price") or "")
    currency = (offers.get("priceCurrency") or spec.get("priceCurrency")
                or "")
    if price and not currency:  # price may embed the currency
        _, currency = _price_match(str(price))
    return price, currency


def from_json_ld(html: str, base_url: str) -> List[Dict]:
    rows = []
    for obj in json_ld_objects(html):
        if not ({"Product"} & set(_types(obj))):
            continue  # ItemList/Offer wrappers: nested Products surface too
        if not obj.get("name"):
            continue
        price, currency = _ld_offer(obj)
        brand = obj.get("brand") or ""
        if isinstance(brand, list):
            brand = brand[0] if brand else ""
        if isinstance(brand, dict):
            brand = brand.get("name", "")
        url = obj.get("url") or obj.get("@id") or ""
        if isinstance(url, dict):
            url = url.get("@id", "")
        rows.append(_row(
            obj["name"], price, currency,
            obj.get("sku") or obj.get("mpn") or obj.get("gtin13")
            or obj.get("gtin") or "",
            _ld_image(obj.get("image", ""), base_url),
            urljoin(base_url, url) if url else base_url,
            {"brand": brand}, base_url))
    return dedupe(rows, ["Title", "URL", "Price", "SKU"])


# ------------------------------------------------------------------- cards
def _card_image(block, base_url: str) -> str:
    img = block.find("img")
    if not img:
        return ""
    candidates = []
    for attr in ("data-src", "data-lazy-src", "data-original",
                 "data-srcset", "srcset", "src"):
        value = img.get(attr)
        if not value:
            continue
        if "srcset" in attr:  # pick the widest candidate
            parts = [p.strip().split() for p in value.split(",") if p.strip()]
            parts = [p for p in parts if p]
            if parts:
                def width(p):
                    m = re.match(r"(\d+)w", p[1]) if len(p) > 1 else None
                    return int(m.group(1)) if m else 0
                candidates.append(max(parts, key=width)[0])
        else:
            candidates.append(value)
    for cand in candidates:
        cand = cand.strip()
        if cand and not cand.startswith("data:") \
                and not _PLACEHOLDER_IMG.search(cand):
            return urljoin(base_url, cand)
    return ""


def _card_link(block, base_url: str, title: str) -> str:
    best, best_score = None, -10 ** 9
    for link in block.find_all("a", href=True):
        href = link["href"].strip()
        if not href or href.startswith(("#", "javascript:", "mailto:", "tel:")):
            continue
        score = 0
        if link.find(["h1", "h2", "h3", "h4"]):
            score += 3
        text = clean_text(link.get_text(" "))
        if title and (title.lower() in text.lower()
                      or text.lower() in title.lower() and len(text) > 2):
            score += 2
        if re.search(r"/products?/|/p/|/items?/|/shop/", href):
            score += 1
        if _BAD_LINK.search(href) or _BAD_LINK.search(text):
            score -= 5
        if score > best_score:
            best, best_score = href, score
    return urljoin(base_url, best) if best else base_url


def _card_text(block) -> str:
    """Block text without struck-through / compare-at prices."""
    clone = soup(str(block))
    for tag in clone.find_all(["s", "del", "strike"]):
        tag.decompose()
    for tag in clone.find_all(attrs={"class": _COMPARE_CLASS}):
        tag.decompose()
    return clean_text(clone.get_text(" "))


def from_cards(html: str, base_url: str, container: str = "",
               limit: int = 500) -> List[Dict]:
    s = soup(html)
    blocks = s.select(container) if container else s.find_all(
        ["article", "li", "div"], class_=re.compile(r"product|item|card|listing", re.I))
    # Drop grid wrappers (a block containing 2+ matched cards would
    # duplicate its first card). A lone inner match is usually a
    # sub-element like div.product_price, not a card, so its ancestor
    # card must be kept; single-chain nesting is removed by dedupe.
    block_ids = {id(b) for b in blocks}
    blocks = [b for b in blocks
              if sum(1 for d in b.find_all(True) if id(d) in block_ids) < 2]
    rows = []
    for block in blocks:
        text = _card_text(block)
        price, currency = _price_match(text)
        heading = block.find(["h1", "h2", "h3", "h4"])
        title = clean_text(heading.get_text(" ")) if heading else ""
        # Full title often sits in a[title] when heading text is truncated
        for link in block.find_all("a", title=True):
            attr_title = clean_text(link["title"])
            if len(attr_title) > len(title) and (
                    not title or title.rstrip(".…") in attr_title
                    or attr_title.lower().startswith(title.lower()[:12])):
                title = attr_title
                break
        image = _card_image(block, base_url)
        if not title:
            img = block.find("img")
            title = clean_text(img.get("alt")) if img else ""
        if not title:
            link = block.find("a", href=True)
            title = clean_text(link.get_text(" ")) if link else ""
            if title and price:  # link text may embed the price
                title = clean_text(PRICE_RE.sub("", title))
        if not title or len(title) < 3:
            continue
        if not container and not price and not image:
            continue  # auto-detected nav/menu junk, not a listing card
        sku_m = SKU_RE.search(text) or STYLE_SKU_RE.search(text)
        rows.append(_row(
            title, price, currency,
            sku_m.group(1).strip("-") if sku_m else "",
            image, _card_link(block, base_url, title), {}, base_url))
    return dedupe(rows, ["Title", "URL", "Price"])[:limit]


# ------------------------------------------------------------------ extract
def _merge(ld_rows: List[Dict], card_rows: List[Dict]) -> List[Dict]:
    """Union by URL, JSON-LD fields first, blanks filled from cards."""
    merged: Dict[str, Dict] = {}
    order = []
    for row in ld_rows + card_rows:
        key = (row["URL"].rstrip("/").lower() or row["Title"].lower())
        if key not in merged:
            merged[key] = dict(row)
            order.append(key)
        else:
            for field, value in row.items():
                if value and not merged[key].get(field):
                    merged[key][field] = value
    return [merged[k] for k in order]


def enrich_incomplete(rows: List[Dict], fetcher: PoliteFetcher,
                      max_fetches: int = 50) -> List[Dict]:
    """Fill missing SKU/price/image/currency from each product's own
    public page (Shopify .json / JSON-LD / cards). Never invents: a
    field the store does not publish stays missing and the gate
    excludes the row from the sellable output."""
    fetched: Dict[str, List[Dict]] = {}
    fetches = 0
    for row in rows:
        if not missing_fields(row, "web_extract"):
            continue
        target = row.get("URL", "")
        if not target or target == row.get("Source URL"):
            continue
        if target not in fetched:
            if fetches >= max_fetches:
                continue
            fetches += 1
            try:
                fetched[target] = _from_shopify(fetcher, target, 20)
            except Exception:
                fetched[target] = []
            if not fetched[target]:
                try:
                    fetched[target] = from_json_ld(
                        fetcher.get(target), target)
                except Exception as exc:
                    logger.info("web_extract enrich %s skipped (%s)",
                                target, exc)
                    fetched[target] = []
        for cand in fetched[target]:
            # same product: title match, or single-variant page row
            if cand.get("Title", "").lower() not in (
                    row.get("Title", "").lower(),) and len(fetched[target]) > 1:
                continue
            for field in ("Price", "Currency", "SKU", "Image URL"):
                if not row.get(field) and cand.get(field):
                    row[field] = cand[field]
            if row.get("Attributes") in ("", "{}") and \
                    cand.get("Attributes") not in ("", "{}"):
                row["Attributes"] = cand["Attributes"]
            break
    return rows


def extract(url: str, fetcher: Optional[PoliteFetcher] = None,
            container: str = "", limit: int = 500) -> List[Dict]:
    if limit <= 0:
        raise ValueError("limit must be a positive integer")
    fetcher = fetcher or PoliteFetcher()
    url = normalize_url(url)
    # Shopify public catalogue endpoint first (robots-checked like PriceEye)
    try:
        rows = _from_shopify(fetcher, url, limit)
        if rows:
            return enrich_incomplete(rows[:limit], fetcher)
    except Exception as exc:
        logger.info("web_extract: products.json not usable (%s); HTML routes", exc)
    html = fetcher.get(url)
    ld_rows = from_json_ld(html, url)
    # A lone JSON-LD product at this very URL is a product page: don't
    # pollute it with related-product cards.
    if len(ld_rows) == 1 and \
            ld_rows[0]["URL"].rstrip("/").lower() == url.rstrip("/").lower():
        return enrich_incomplete(ld_rows, fetcher)
    rows = _merge(ld_rows, from_cards(html, url, container, limit))
    return enrich_incomplete(rows[:limit], fetcher)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="web-extract",
        description="Generic extraction scraper: public URL -> product/listing rows CSV/JSON.")
    p.add_argument("--url", required=True, help="public page/store URL")
    p.add_argument("--out", default="output/extracted.csv")
    p.add_argument("--format", choices=["csv", "json"], default="csv")
    p.add_argument("--selector", default="", help="CSS selector for listing cards")
    p.add_argument("--limit", type=int, default=500)
    args = p.parse_args(argv)
    if args.limit <= 0:
        p.error("--limit must be a positive integer")
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    rows = extract(args.url, container=args.selector, limit=args.limit)
    # Completeness gate: only complete rows are sellable/counted.
    if args.format == "json":
        complete, incomplete, report = gate_rows(rows, "web_extract")
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(json.dumps(complete, indent=2),
                                  encoding="utf-8")
        inc = Path(args.out).with_name(
            Path(args.out).stem + "-incomplete.json")
        inc.write_text(json.dumps(incomplete, indent=2), encoding="utf-8")
        rep = Path(args.out).with_name(
            Path(args.out).stem + "-completeness.json")
        report = {**report, "out": args.out, "incomplete_out": str(inc),
                  "report_out": str(rep)}
        rep.write_text(json.dumps(report, indent=2), encoding="utf-8")
    else:
        report = write_gated_csv(args.out, COLUMNS, rows, "web_extract")
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
