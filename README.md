# Recruiting Lead Scraper

**Author:** Muhammad Umer
**Status:** Working tool, tested on public job postings.

## Problem
Recruiters and agencies need to know which companies are hiring right now.
This tool turns public job postings into a structured hiring-company lead list.

## Features
- JSON-LD JobPosting extraction first, HTML fallback second
- Company, role, location, and posting URL captured per lead
- Deduplication across sources
- Clean CSV export

## Tech
Python, requests, BeautifulSoup, structured-data parsing.

## Run
```bash
pip install -r requirements.txt
# see usage examples below
```

## Honest status
Working prototype. Collects only publicly posted job data; respect site
terms and robots.txt.

---

# Recruiting Lead Scraper
Public job postings -> hiring-company leads CSV (JSON-LD JobPosting
first, HTML fallback).

```bash
cd ~/workspace/scraper-v3
# careers/listing page: follows job links
.venv/bin/python -m agency_scraper.gigs.recruiting \
  --url https://company.com/careers --listing --out output/recruiting.csv
# or direct posting URLs / a file
.venv/bin/python -m agency_scraper.gigs.recruiting --urls postings.txt --out output/recruiting.csv
```
Output columns: Company, Role, Location, Contact, Email, Posting URL,
Date Posted, Source URL.

## Completeness gate (2026-12-11)
Only complete rows ship: every required field present and valid
(email/phone/URL/price/date formats checked). Missing fields are
enriched from other public pages of the same site first; rows still
incomplete are excluded from the output/sample, flagged with their
missing fields in `<stem>-incomplete.csv`, and never counted.
`<stem>-completeness.json` reports total/complete/excluded and
missing count + rate per field.
