from email.utils import parsedate_to_datetime
import logging
import random
import time
from datetime import datetime, timezone
from urllib.parse import urlparse

import requests

import config
from engines.challenge import detect_challenge
from engines.exceptions import (
    AccessRestrictedError,
    ConnectionFailureError,
    NetworkTimeoutError,
    NotFoundError,
    RateLimitError,
    ScraperRequestError,
    ServerError,
)

logger = logging.getLogger(__name__)


class RequestsEngine:
    """Reusable HTTP request engine with timeouts, retries, backoff, and 429 policy."""

    TRANSIENT_STATUS_CODES = {500, 502, 503, 504}

    def __init__(
        self,
        timeout=None,
        delay=None,
        max_retries=None,
        backoff_factor=None,
        max_429_retries=None,
        max_retry_after=None,
        rate_limit_policy=None,
        per_domain_delay=None,
        jitter_seconds=None,
        cache_enabled=False,
        cache_dir=None,
        cache_ttl=None,
    ):
        self.timeout = config.REQUEST_TIMEOUT if timeout is None else timeout
        self.delay = config.REQUEST_DELAY if delay is None else delay
        if per_domain_delay is not None:
            self.per_domain_delay = per_domain_delay
        elif delay is not None:
            self.per_domain_delay = delay
        else:
            self.per_domain_delay = getattr(config, "PER_DOMAIN_DELAY", self.delay)
        self.jitter_seconds = (
            getattr(config, "BACKOFF_JITTER_SECONDS", 0.5)
            if jitter_seconds is None
            else jitter_seconds
        )
        self.cache = None
        if cache_enabled:
            from engines.http_cache import DiskCache

            self.cache = DiskCache(
                cache_dir or config.CACHE_DIR,
                ttl_seconds=cache_ttl or config.CACHE_TTL_SECONDS,
            )
        self.max_retries = config.MAX_RETRIES if max_retries is None else max_retries
        self.backoff_factor = (
            config.RETRY_BACKOFF_FACTOR if backoff_factor is None else backoff_factor
        )
        self.max_429_retries = (
            config.MAX_429_RETRIES
            if max_429_retries is None
            else max_429_retries
        )
        self.max_retry_after = (
            config.MAX_RETRY_AFTER if max_retry_after is None else max_retry_after
        )
        self.rate_limit_policy = (
            config.RATE_LIMIT_POLICY
            if rate_limit_policy is None
            else rate_limit_policy
        )

        self.session = requests.Session()
        self.session.headers.update(
            {
                "User-Agent": config.USER_AGENT,
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,application/json;q=0.8,*/*;q=0.7",
                "Accept-Language": "en-US,en;q=0.9",
            }
        )

        self.last_status_code = None
        self.last_error = None
        self.request_count = 0
        self.cache_hits = 0
        self._last_request_ts = None
        self._domain_last_ts = {}

    def _apply_polite_delay(self, url=None):
        """Global delay + per-domain minimum gap (the stricter wins)."""
        now = time.monotonic()
        waits = []
        if self.delay and self.delay > 0 and self._last_request_ts is not None:
            waits.append(self.delay - (now - self._last_request_ts))
        if url and self.per_domain_delay and self.per_domain_delay > 0:
            domain = urlparse(url).netloc.lower()
            last = self._domain_last_ts.get(domain)
            if last is not None:
                waits.append(self.per_domain_delay - (now - last))
        remaining = max(waits) if waits else 0
        if remaining > 0:
            time.sleep(remaining)

    def _backoff_wait(self, attempt):
        base = self.backoff_factor ** attempt
        jitter = (
            random.uniform(0, self.jitter_seconds) if self.jitter_seconds else 0.0
        )
        return base + jitter

    @staticmethod
    def parse_retry_after(header_value):
        """Parse Retry-After header (seconds or HTTP-date) into non-negative float seconds."""
        if header_value is None:
            return None
        raw = str(header_value).strip()
        if not raw:
            return None
        try:
            seconds = float(raw)
            return max(0.0, seconds)
        except ValueError:
            pass
        try:
            dt = parsedate_to_datetime(raw)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            delta = (dt - datetime.now(timezone.utc)).total_seconds()
            return max(0.0, delta)
        except Exception:
            return None

    def _classify_and_raise_http_error(self, response, url):
        status = getattr(response, "status_code", None)
        if status in (401, 403):
            reason = detect_challenge(
                status, getattr(response, "headers", None), getattr(response, "text", None)
            )
            msg = (
                f"Access restricted (HTTP {status}) for {url}. "
                "Target site denied access; no authentication or access-control bypass attempted."
            )
            if reason:
                msg += f" Bot challenge detected ({reason}); backing off, not evading."
            self.last_error = msg
            logger.warning(msg)
            raise AccessRestrictedError(msg, url=url, status_code=status, reason=reason)

        if status == 404:
            msg = f"Resource not found (HTTP 404): {url}"
            self.last_error = msg
            logger.info(msg)
            raise NotFoundError(msg, url=url, status_code=404)

        if status == 429:
            headers = getattr(response, "headers", {}) or {}
            retry_after = self.parse_retry_after(headers.get("Retry-After"))
            msg = f"Rate limited (HTTP 429) by {url}"
            if retry_after is not None:
                msg += f" (Retry-After: {retry_after:.1f}s)"
            self.last_error = msg
            logger.warning(msg)
            raise RateLimitError(
                msg, url=url, status_code=429, retry_after=retry_after
            )

        if status is not None and 500 <= status < 600:
            msg = f"Server error (HTTP {status}) from {url}"
            self.last_error = msg
            logger.warning(msg)
            raise ServerError(msg, url=url, status_code=status)

        msg = f"HTTP error (status {status}) for {url}"
        self.last_error = msg
        logger.warning(msg)
        raise ScraperRequestError(msg, url=url, status_code=status)

    def fetch(self, url, params=None, headers=None):
        """Perform an HTTP GET request with polite delay, retries, and status classification."""
        self.last_error = None
        self.last_status_code = None

        # Disk cache: a fresh-enough public response means no request at
        # all — the most polite outcome (resume / weekly monitoring).
        if self.cache is not None and params is None:
            cached = self.cache.get(url)
            if cached is not None:
                self.cache_hits += 1
                self.last_status_code = cached.status_code
                logger.info("Served from HTTP cache: %s", url)
                return cached

        transient_attempt = 0
        rate_limit_attempt = 0

        while True:
            self._apply_polite_delay(url)
            self.request_count += 1
            self._last_request_ts = time.monotonic()
            self._domain_last_ts[urlparse(url).netloc.lower()] = (
                self._last_request_ts
            )

            try:
                kwargs = {"timeout": self.timeout}
                if params is not None:
                    kwargs["params"] = params
                if headers is not None:
                    kwargs["headers"] = headers

                response = self.session.get(url, **kwargs)
                status = getattr(response, "status_code", 200)
                self.last_status_code = status

                if status == 429:
                    res_headers = getattr(response, "headers", {}) or {}
                    retry_after = self.parse_retry_after(
                        res_headers.get("Retry-After")
                    )
                    can_retry_429 = (
                        self.rate_limit_policy != "stop_immediately"
                        and rate_limit_attempt < self.max_429_retries
                        and retry_after is not None
                        and retry_after <= self.max_retry_after
                    )
                    if can_retry_429:
                        rate_limit_attempt += 1
                        logger.warning(
                            "HTTP 429 on %s. Respecting Retry-After=%.1fs (retry %s/%s).",
                            url,
                            retry_after,
                            rate_limit_attempt,
                            self.max_429_retries,
                        )
                        time.sleep(retry_after)
                        continue

                    self._classify_and_raise_http_error(response, url)

                if status in (401, 403, 404):
                    self._classify_and_raise_http_error(response, url)

                # Bot challenge (often HTTP 503 or a 200 interstitial):
                # never retry into it, never evade — classify restricted
                # so the cascade can switch public endpoint or stop.
                challenge = detect_challenge(
                    status,
                    getattr(response, "headers", None),
                    getattr(response, "text", None),
                )
                if challenge:
                    msg = (
                        f"Bot challenge at {url} ({challenge}). Backing off; "
                        "no CAPTCHA solving or evasion attempted."
                    )
                    self.last_error = msg
                    logger.warning(msg)
                    raise AccessRestrictedError(
                        msg, url=url, status_code=status, reason=challenge
                    )

                if status in self.TRANSIENT_STATUS_CODES:
                    if transient_attempt < self.max_retries:
                        wait = self._backoff_wait(transient_attempt)
                        transient_attempt += 1
                        logger.warning(
                            "HTTP %s on %s. Backing off %.1fs (retry %s/%s).",
                            status,
                            url,
                            wait,
                            transient_attempt,
                            self.max_retries,
                        )
                        time.sleep(wait)
                        continue
                    self._classify_and_raise_http_error(response, url)

                response.raise_for_status()
                if self.cache is not None and params is None:
                    self.cache.put(
                        url,
                        status,
                        getattr(response, "text", None),
                        getattr(response, "headers", None),
                    )
                return response

            except (
                RateLimitError,
                AccessRestrictedError,
                NotFoundError,
                ServerError,
            ):
                raise
            except requests.Timeout as exc:
                if transient_attempt < self.max_retries:
                    wait = self._backoff_wait(transient_attempt)
                    transient_attempt += 1
                    logger.warning(
                        "Timeout requesting %s. Backing off %.1fs (retry %s/%s).",
                        url,
                        wait,
                        transient_attempt,
                        self.max_retries,
                    )
                    time.sleep(wait)
                    continue
                msg = f"Request timed out after {self.max_retries} retries: {url}"
                self.last_error = msg
                logger.error(msg)
                raise NetworkTimeoutError(msg, url=url, status_code=None) from exc

            except requests.ConnectionError as exc:
                if transient_attempt < self.max_retries:
                    wait = self._backoff_wait(transient_attempt)
                    transient_attempt += 1
                    logger.warning(
                        "Connection error for %s. Backing off %.1fs (retry %s/%s).",
                        url,
                        wait,
                        transient_attempt,
                        self.max_retries,
                    )
                    time.sleep(wait)
                    continue
                msg = f"Connection failed for {url}: {exc}"
                self.last_error = msg
                logger.error(msg)
                raise ConnectionFailureError(msg, url=url, status_code=None) from exc

            except requests.HTTPError as exc:
                resp = getattr(exc, "response", None)
                if resp is not None:
                    self.last_status_code = getattr(resp, "status_code", None)
                    self._classify_and_raise_http_error(resp, url)
                msg = f"HTTP error for {url}: {exc}"
                self.last_error = msg
                logger.error(msg)
                raise ScraperRequestError(msg, url=url) from exc

            except requests.RequestException as exc:
                msg = f"Unexpected request error for {url}: {exc}"
                self.last_error = msg
                logger.error(msg)
                raise ScraperRequestError(msg, url=url) from exc

    def get_html(self, url, params=None, headers=None):
        """Fetch URL and return decoded HTML/text body."""
        response = self.fetch(url, params=params, headers=headers)
        return response.text

    def get_json(self, url, params=None, headers=None):
        """Fetch URL and parse JSON response."""
        response = self.fetch(url, params=params, headers=headers)
        try:
            return response.json()
        except ValueError as exc:
            msg = f"Invalid JSON response from {url}: {exc}"
            self.last_error = msg
            logger.warning(msg)
            raise ScraperRequestError(
                msg, url=url, status_code=getattr(response, "status_code", None)
            ) from exc

    def post_json(self, url, payload=None, headers=None):
        """POST JSON (Shopify Storefront GraphQL) with polite delay.

        Same identifying UA, same challenge/403/429 classification as GET.
        Never cached (POST), never retried into a challenge.
        """
        self.last_error = None
        self.last_status_code = None
        self._apply_polite_delay(url)
        self.request_count += 1
        self._last_request_ts = time.monotonic()
        self._domain_last_ts[urlparse(url).netloc.lower()] = self._last_request_ts
        try:
            response = self.session.post(
                url, json=payload or {}, headers=headers or {},
                timeout=self.timeout,
            )
        except requests.Timeout as exc:
            raise NetworkTimeoutError(
                f"Request timed out: {url}", url=url) from exc
        except requests.RequestException as exc:
            raise ConnectionFailureError(
                f"Connection failed for {url}: {exc}", url=url) from exc
        status = getattr(response, "status_code", 200)
        self.last_status_code = status
        if status in (401, 403, 404, 429) or status >= 500:
            self._classify_and_raise_http_error(response, url)
        challenge = detect_challenge(
            status, getattr(response, "headers", None),
            getattr(response, "text", None))
        if challenge:
            msg = (f"Bot challenge at {url} ({challenge}). Backing off; "
                   "no CAPTCHA solving or evasion attempted.")
            self.last_error = msg
            raise AccessRestrictedError(
                msg, url=url, status_code=status, reason=challenge)
        try:
            return response.json()
        except ValueError as exc:
            raise ScraperRequestError(
                f"Invalid JSON response from {url}: {exc}",
                url=url, status_code=status) from exc

    def close(self):
        try:
            self.session.close()
        except Exception:
            logger.exception("Failed closing RequestsEngine session.")
