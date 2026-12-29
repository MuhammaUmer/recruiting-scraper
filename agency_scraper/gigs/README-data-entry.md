# Data Entry / Cleaning / Enrichment Tool
Messy CSV -> clean CSV + JSON report. Dedupes, normalizes
names/emails/phones/URLs, flags invalid/missing, optionally fills
missing fields from each row's own public website.

```bash
cd ~/workspace/scraper-v3
.venv/bin/python -m agency_scraper.gigs.data_clean \
  --input messy.csv --out output/clean.csv --report output/clean-report.json
# with enrichment from public websites
.venv/bin/python -m agency_scraper.gigs.data_clean \
  --input messy.csv --enrich --out output/clean.csv
```
Accepted headers (any case): company/business, name/contact/founder,
email, phone/mobile, website/url/domain, location/city, niche/industry,
role/title. Output: Company, Name, Role, Email, Phone, Website,
Location, Niche, Flags.

## Completeness gate (2026-12-11)
Only complete rows ship: every required field present and valid
(email/phone/URL/price/date formats checked). Missing fields are
enriched from other public pages of the same site first; rows still
incomplete are excluded from the output/sample, flagged with their
missing fields in `<stem>-incomplete.csv`, and never counted.
`<stem>-completeness.json` reports total/complete/excluded and
missing count + rate per field.
