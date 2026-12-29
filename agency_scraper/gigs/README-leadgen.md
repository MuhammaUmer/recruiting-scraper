# Lead Generation Scraper
Companies -> founder/decision-maker leads CSV. Only emails the site
itself publishes (mailto/contact/about pages), scored: 5 founder,
4 named person, 3 hello/info, 2 wholesale/press, 1 support.
Every email carries its source URL. No guessing, ever.

```bash
cd ~/workspace/scraper-v3
# company sites directly
.venv/bin/python -m agency_scraper.gigs.leadgen \
  --url https://store-one.com --url https://store-two.com \
  --niche beauty --out output/leads.csv
# or a file of URLs, or a public directory page
.venv/bin/python -m agency_scraper.gigs.leadgen --urls companies.txt --out output/leads.csv
.venv/bin/python -m agency_scraper.gigs.leadgen --directory https://directory.example/beauty --limit 30 --out output/leads.csv
```
Output columns: Company, Website, Founder/Decision Maker, Role, Email,
Email Score, Email Source URL, Phone, Niche, Location, Source URL.

## Completeness gate (2026-12-11)
Only complete rows ship: every required field present and valid
(email/phone/URL/price/date formats checked). Missing fields are
enriched from other public pages of the same site first; rows still
incomplete are excluded from the output/sample, flagged with their
missing fields in `<stem>-incomplete.csv`, and never counted.
`<stem>-completeness.json` reports total/complete/excluded and
missing count + rate per field.
