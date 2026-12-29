# Web Scraping / Data Extraction Scraper
Any public listing page -> rows. Routes: Shopify /products.json,
JSON-LD Product, generic product/listing cards (custom CSS selector
optional).

```bash
cd ~/workspace/scraper-v3
.venv/bin/python -m agency_scraper.gigs.web_extract \
  --url https://store.com/collections/all --out output/extracted.csv
.venv/bin/python -m agency_scraper.gigs.web_extract \
  --url https://site.com/listings --selector ".listing-card" \
  --format json --out output/extracted.json --limit 200
```
Output columns: Title, Price, Currency, SKU, Image URL, URL,
Attributes (JSON), Source URL.

## Completeness gate (2026-12-11)
Only complete rows ship: every required field present and valid
(email/phone/URL/price/date formats checked). Missing fields are
enriched from other public pages of the same site first; rows still
incomplete are excluded from the output/sample, flagged with their
missing fields in `<stem>-incomplete.csv`, and never counted.
`<stem>-completeness.json` reports total/complete/excluded and
missing count + rate per field.
