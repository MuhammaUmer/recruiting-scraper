"""robots.txt handling for the scraper (P0 fix, v3).

Fetches and honours each store's robots.txt before scraping:
- Disallow rules are honoured for the HTML/sitemap paths and for the
  public Shopify JSON endpoints. A store whose robots.txt disallows
  /products.json is not scraped through that endpoint.
- Crawl-delay, when present, is honoured by raising the request delay.
- A missing or unreachable robots.txt (404, timeout, connection error)
  is treated as "no restrictions recorded" and logged, never as a
  reason to bypass anything.
"""

import logging
from urllib.parse import urljoin, urlparse
from urllib.robotparser import RobotFileParser

logger = logging.getLogger(__name__)


class RobotsPolicy:
    """Parsed robots.txt policy for one store origin."""

    def __init__(self, base_origin, user_agent, fetched=False, crawl_delay=None, error=None):
        self.base_origin = base_origin
        self.user_agent = user_agent
        self.fetched = fetched
        self.crawl_delay = crawl_delay
        self.error = error
        self._parser = RobotFileParser()
        self._parser.set_url(urljoin(base_origin, "/robots.txt"))

    @classmethod
    def fetch(cls, base_origin, fetch_text, user_agent):
        """Fetch robots.txt with the given fetch_text(url) callable.

        fetch_text must return the response body as text and raise on
        HTTP errors (the scraper's engine does this). Any failure means
        the policy is recorded as not fetched, with no restrictions.
        """
        policy = cls(base_origin, user_agent)
        robots_url = urljoin(base_origin, "/robots.txt")
        try:
            text = fetch_text(robots_url)
        except Exception as exc:  # 404, 403, timeout, connection error
            policy.error = str(exc)
            logger.info("robots.txt not available for %s (%s); proceeding with no recorded restrictions.", base_origin, exc)
            return policy
        try:
            policy._parser.parse(text.splitlines())
            policy.fetched = True
            delay = policy._parser.crawl_delay(user_agent) or policy._parser.crawl_delay("*")
            policy.crawl_delay = float(delay) if delay is not None else None
            logger.info(
                "robots.txt fetched for %s (crawl-delay=%s).",
                base_origin,
                policy.crawl_delay,
            )
        except Exception as exc:
            policy.error = str(exc)
            logger.warning("Could not parse robots.txt for %s: %s", base_origin, exc)
        return policy

    def allows(self, path_or_url):
        """True when the path is allowed for our user-agent (or when no robots.txt was fetched)."""
        if not self.fetched:
            return True
        parsed = urlparse(path_or_url)
        path = parsed.path or "/"
        if parsed.query:
            path = f"{path}?{parsed.query}"
        url = urljoin(self.base_origin, path)
        try:
            return bool(self._parser.can_fetch(self.user_agent, url))
        except Exception:
            return True

    def summary(self):
        if not self.fetched:
            return f"robots.txt not fetched ({self.error or 'unavailable'})"
        parts = ["robots.txt fetched"]
        if self.crawl_delay is not None:
            parts.append(f"crawl-delay={self.crawl_delay}s")
        disallowed = []
        for path in ("/products.json", "/sitemap.xml", "/collections/", "/products/"):
            if not self.allows(path):
                disallowed.append(path)
        if disallowed:
            parts.append("disallows: " + ", ".join(disallowed))
        else:
            parts.append("no Disallow rules affecting scraper paths")
        return "; ".join(parts)
