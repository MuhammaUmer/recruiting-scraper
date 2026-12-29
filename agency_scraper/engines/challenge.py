"""Bot-challenge detection (Cloudflare et al.) — detect, never evade.

When a store serves a challenge page we classify it as access-restricted
so the extraction cascade can back off, try a different legitimate public
endpoint (e.g. /products.json when HTML is challenged), or mark the store
blocked and move on. We never solve CAPTCHAs, spoof fingerprints, or use
credentials to get past a challenge.
"""

STRONG_MARKERS = (
    "challenge-platform",
    "cf-challenge",
    "cf_chl_opt",
    "cdn-cgi/challenge-platform",
    "just a moment...",
    "attention required! | cloudflare",
    "checking your browser before accessing",
    "enable javascript and cookies to continue",
)


def detect_challenge(status_code, headers, text):
    """Return a short reason string if this looks like a bot challenge.

    Conservative: strong body markers, or Cloudflare's explicit
    ``cf-mitigated: challenge`` header. A normal page that merely embeds
    a Turnstile widget is not flagged.
    """
    hdrs = {}
    if isinstance(headers, dict):
        hdrs = {str(k).lower(): str(v).lower() for k, v in headers.items()}
    if hdrs.get("cf-mitigated") == "challenge":
        return "cloudflare_challenge (cf-mitigated header)"

    body = text.lower() if isinstance(text, str) else ""
    if not body:
        return None
    for marker in STRONG_MARKERS:
        if marker in body:
            # On HTTP 200 require the marker to dominate the page (a real
            # product page mentioning the phrase in copy stays usable).
            if status_code == 200 and len(body) > 20000 and marker not in (
                "challenge-platform",
                "cdn-cgi/challenge-platform",
            ):
                continue
            return f"cloudflare_challenge (marker: {marker})"
    return None
