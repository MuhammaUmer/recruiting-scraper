# Vexlera Gig Scrapers (2026-12-11)

Separate scraper per gig, all on the same PriceEye engine
(identifying UA, robots.txt honoured, per-domain delay, backoff,
challenge = stop, never evade). Public data only, no email guessing.

| Gig | Module | README |
|---|---|---|
| Lead generation | `leadgen.py` | README-leadgen.md |
| Recruiting leads | `recruiting.py` | README-recruiting.md |
| Web scraping / extraction | `web_extract.py` | README-web-scraping.md |
| Data entry / cleaning | `data_clean.py` | README-data-entry.md |
| Agency white-label | `white_label.py` | README-agency-white-label.md |
| PriceEye competitor | `../pipeline.py` | ../../README.md |

Run from `scraper-v3/`:
```bash
.venv/bin/python -m agency_scraper.gigs.leadgen --help
```
Tests: `cd agency_scraper && ../.venv/bin/python -m pytest tests/test_gigs_20261211.py -q`

## Completeness gate (2026-12-11)
Only complete rows ship: every required field present and valid
(email/phone/URL/price/date formats checked). Missing fields are
enriched from other public pages of the same site first; rows still
incomplete are excluded from the output/sample, flagged with their
missing fields in `<stem>-incomplete.csv`, and never counted.
`<stem>-completeness.json` reports total/complete/excluded and
missing count + rate per field.
