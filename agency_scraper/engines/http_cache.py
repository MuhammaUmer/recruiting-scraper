"""Disk cache for polite public-catalogue extraction.

Caching is a politeness feature: repeat runs (resume, weekly monitoring,
report re-generation) reuse a recent public response instead of hitting
the store again. Only HTTP 200 GET bodies are stored, keyed by URL, with
a TTL. Nothing here stores credentials or cookies.
"""

import hashlib
import json
import logging
import time
from pathlib import Path

logger = logging.getLogger(__name__)


class CachedResponse:
    """Minimal response shim matching what the extractors use."""

    def __init__(self, url, status_code, text, headers=None):
        self.url = url
        self.status_code = status_code
        self.text = text
        self.headers = headers or {}
        self.from_cache = True

    def json(self):
        return json.loads(self.text)

    def raise_for_status(self):
        return None


class DiskCache:
    def __init__(self, cache_dir, ttl_seconds=6 * 3600):
        self.cache_dir = Path(cache_dir)
        self.ttl_seconds = ttl_seconds
        self.hits = 0
        self.misses = 0
        try:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            logger.warning("HTTP cache dir unavailable (%s); caching disabled.", exc)
            self.cache_dir = None

    def _path_for(self, url):
        digest = hashlib.sha256(url.encode("utf-8")).hexdigest()
        return self.cache_dir / f"{digest}.json"

    def get(self, url):
        if self.cache_dir is None:
            return None
        path = self._path_for(url)
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.misses += 1
            return None
        age = time.time() - float(payload.get("stored_at", 0))
        if age > self.ttl_seconds or payload.get("url") != url:
            self.misses += 1
            return None
        self.hits += 1
        logger.debug("HTTP cache hit (age %.0fs): %s", age, url)
        return CachedResponse(
            url=url,
            status_code=payload.get("status_code", 200),
            text=payload.get("text", ""),
            headers=payload.get("headers") or {},
        )

    def put(self, url, status_code, text, headers=None):
        if self.cache_dir is None or status_code != 200 or not isinstance(text, str):
            return
        safe_headers = {}
        if isinstance(headers, dict):
            for key in ("Content-Type", "ETag", "Last-Modified"):
                if headers.get(key):
                    safe_headers[key] = str(headers[key])
        payload = {
            "url": url,
            "status_code": status_code,
            "text": text,
            "headers": safe_headers,
            "stored_at": time.time(),
        }
        path = self._path_for(url)
        try:
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(payload), encoding="utf-8")
            tmp.replace(path)
        except OSError as exc:
            logger.debug("HTTP cache write failed for %s: %s", url, exc)
