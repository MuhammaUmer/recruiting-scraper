from pathlib import Path

# Project directories
BASE_DIR = Path(__file__).resolve().parent

OUTPUT_DIR = BASE_DIR / "output"
LOG_DIR = BASE_DIR / "logs"
PROGRESS_DIR = BASE_DIR / "progress"

# Create required directories automatically
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
LOG_DIR.mkdir(parents=True, exist_ok=True)
PROGRESS_DIR.mkdir(parents=True, exist_ok=True)


# HTTP settings
REQUEST_TIMEOUT = 30

# Identifying User-Agent (2026-12-10): we say who we are, why, and how to
# contact us. No browser impersonation / fingerprint spoofing — the
# extraction method must be sustainable for client work. Stores that
# block this UA are handled by the cascade (other public endpoints) or
# marked blocked; we never evade a block.
USER_AGENT = (
    "PriceEyeBot/1.0 (Vexlera Agentic AI public catalogue research; "
    "+https://vexlera.notion.site/VEXLERA-AGENTIC-AI-HOME-42e812f3533f80bd899ff95d8e393874; "
    "contact: umermir1033@gmail.com)"
)

REQUEST_DELAY = 1.5
# Per-domain minimum gap between requests (configurable; default slow).
PER_DOMAIN_DELAY = 2.0
MAX_RETRIES = 3
RETRY_BACKOFF_FACTOR = 2.0
# Random jitter added to exponential backoff so retries never sync up.
BACKOFF_JITTER_SECONDS = 0.5

# Disk cache for public GET responses (politeness + resume). Enabled by
# the production entry point (main.py); unit tests construct engines
# without it so mocked responses are never served from disk.
CACHE_DIR = BASE_DIR / "http_cache"
CACHE_TTL_SECONDS = 6 * 3600

# Rate limit policy (HTTP 429)
# "pause_on_limit": respect Retry-After once if short (<= MAX_RETRY_AFTER),
# otherwise stop extraction cleanly, preserve partial data, and allow resume.
RATE_LIMIT_POLICY = "pause_on_limit"
MAX_429_RETRIES = 1
MAX_RETRY_AFTER = 30


# Browser settings
BROWSER_HEADLESS = True
BROWSER_TIMEOUT_MS = 30000


# Extraction defaults
DEFAULT_MAX_PRODUCTS = 500

# Currency pinning (P0 fix, v3): Shopify JSON requests are pinned to this
# currency so prices in one report are always comparable. Change only when
# the client explicitly asks for a different reporting currency.
DEFAULT_CURRENCY = "USD"


# PriceEye plan (confirmed by Umer 2026-11-26): $100/month for monthly +
# weekly reports. Do not invent other prices — change only when Umer says so.
PRICEYE_PLAN_PRICE_USD = 100
PRICEYE_PLAN_NAME = "$100/month — Monthly + Weekly Reports"
PRICEYE_PLAN_INCLUDES = (
    "1 monthly E-Commerce Intelligence Report + weekly competitor monitoring "
    "reports + Products To Add advice file with each monthly report"
)


# PriceEye packages (Umer, 2026-11-26): TWO packages only — no third.
# Package 1 (Starter) $100/month and Package 2 (Ads Management)
# $200/month. Both prices are confirmed by Umer; set them in this one
# place (PRICEYE_PACKAGES) — code, UI and cover sheets all read from here.
# Each package gates a different set of features in the code and the UI.
PRICEYE_PACKAGES = {
    "Starter": {
        "name": "Starter",
        "price_usd_per_month": 100,
        "price_text": "$100/month",
        "services": [
            "Monthly E-Commerce Intelligence Report",
            "Weekly competitor monitoring reports",
            "Cluster scan — compare SELECTED product types only (matching + nearly-matching report)",
            "Products To Add advice file (Shopify one-click import CSV)",
            "Monitoring dashboard (onboarding, weekly cadence, price position)",
        ],
    },
    "Ads Management": {
        "name": "Ads Management",
        "price_usd_per_month": 200,
        "price_text": "$200/month",
        "services": [
            "Everything in Starter",
            "Weekly Sales Report (needs the client's Shopify access for real sales figures; without it, the weekly report covers competitor prices, new products and price changes)",
            "AI advisor (Gemini) — smart product predictions + 1-2 sentence AI advice per product",
            "Specialised / nearly-matching product search",
            "Add new products from the dashboard (export selected products to Shopify CSV)",
            "Ads Management — Meta + other ad networks (client connects their own accounts)",
            "Ad video from the client, or AI video generation using the CLIENT's AI API key",
            "Ad prompt + ad creation + posting, audience setup together with the client",
            "Clicks & sales tracking once Meta Pixel is connected (client pays all ad spend)",
        ],
    },
}
PRICEYE_DEFAULT_PACKAGE = "Starter"
# Ad spend rule (confirmed by Umer 2026-11-26): the CUSTOMER connects their
# own Meta account and other ad accounts, and the CUSTOMER pays the ad
# network when it asks for payment. PriceEye NEVER pays for ads. PriceEye
# charges only the plan price ($100/month Starter or $200/month Ads
# Management).
PRICEYE_AD_SPEND_RULE = (
    "Ad spend is always the client's: the customer connects their own Meta "
    "account and other ad accounts with PriceEye and pays the ad network "
    "directly. PriceEye never pays for ads — PriceEye charges only the plan "
    "price ($100/month Starter or $200/month Ads Management)."
)


def get_priceeye_package(name=None):
    """Return the package dict for `name` (default: Starter). Unknown names
    fall back to Starter — never crash an export over a package name."""
    key = (name or PRICEYE_DEFAULT_PACKAGE).strip()
    pkg = PRICEYE_PACKAGES.get(key) or PRICEYE_PACKAGES[PRICEYE_DEFAULT_PACKAGE]
    return dict(pkg, services=list(pkg["services"]))


# Export settings
DEFAULT_OUTPUT_FORMAT = "xlsx"
SUPPORTED_OUTPUT_FORMATS = ["csv", "xlsx"]
