class ScraperRequestError(Exception):
    """Base exception for HTTP and browser request errors."""

    def __init__(self, message, url=None, status_code=None):
        super().__init__(message)
        self.message = message
        self.url = url
        self.status_code = status_code


class RateLimitError(ScraperRequestError):
    """Raised when the target server responds with HTTP 429 Too Many Requests."""

    def __init__(self, message, url=None, status_code=429, retry_after=None):
        super().__init__(message, url=url, status_code=status_code)
        self.retry_after = retry_after


class AccessRestrictedError(ScraperRequestError):
    """Raised when the target server restricts access (HTTP 401/403).

    ``reason`` classifies the block (e.g. ``cloudflare_challenge``) so the
    cascade can back off / switch public endpoint / mark store blocked.
    Detection only — a challenge is never solved or evaded.
    """

    def __init__(self, message, url=None, status_code=None, reason=None):
        super().__init__(message, url=url, status_code=status_code)
        self.reason = reason


class NotFoundError(ScraperRequestError):
    """Raised when a target resource returns HTTP 404."""


class ServerError(ScraperRequestError):
    """Raised when a target server returns persistent HTTP 5xx errors."""


class NetworkTimeoutError(ScraperRequestError):
    """Raised when a network request times out."""


class ConnectionFailureError(ScraperRequestError):
    """Raised when a network connection fails."""
