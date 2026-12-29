"""Per-gig scrapers built on the PriceEye engine (2026-12-11).

leadgen       companies -> founder/decision-maker leads CSV
recruiting    job postings -> hiring-company leads CSV
web_extract   any public listing page -> product/listing rows CSV/JSON
data_clean    messy CSV -> clean deduped CSV + report (+ enrichment)
white_label   PriceEye pipeline rebranded for agency resale
PriceEye itself stays agency_scraper.pipeline, unchanged.
"""
