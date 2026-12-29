# Agency White-Label Scraper (PriceEye, agency branding)
Same competitor pipeline as PriceEye (3 CSVs + summary), email and
cover sheet rewritten under the agency's name/contact/pricing for
resale. Branding via flags or a JSON config.

```bash
cd ~/workspace/scraper-v3
.venv/bin/python -m agency_scraper.gigs.white_label \
  --prospect https://clientstore.com \
  --competitors https://rival1.com https://rival2.com \
  --email owner@clientstore.com \
  --agency "Growth Agency" --agency-email hi@growthagency.com \
  --agency-site https://growthagency.com \
  --price-line "First week free, then \$149/month." \
  --out output/white-label/clientstore
# or --config agency.json with agency_name/agency_email/agency_site/
# agency_phone/price_line/sender_name
```
Output: 3 CSVs, summary.json, email-draft.txt (agency branded),
agency-cover.txt.

## Completeness gate (2026-12-11)
Only complete rows ship: every required field present and valid
(email/phone/URL/price/date formats checked). Missing fields are
enriched from other public pages of the same site first; rows still
incomplete are excluded from the output/sample, flagged with their
missing fields in `<stem>-incomplete.csv`, and never counted.
`<stem>-completeness.json` reports total/complete/excluded and
missing count + rate per field.
