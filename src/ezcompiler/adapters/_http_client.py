# ///////////////////////////////////////////////////////////////
# HTTP_CLIENT - Hardened HTTP client for REST APIs & auth flows
# Project: ezcompiler
# ///////////////////////////////////////////////////////////////

"""Hardened HTTP client built on ``requests`` for REST publishers and auth.

Security invariants enforced on every call:
- Explicit ``allowed_hosts`` allowlist (no secret ever leaves allowed hosts).
- HTTPS enforced by default (``allow_http=False``).
- ``allow_redirects=False`` by default on authenticated requests so credentials
  are never forwarded across redirects.
- Explicit connect/read timeouts.
- Safe retries on idempotent requests only (``GET``, ``HEAD``, or explicit
  ``retry=True``) for ``429``/``502``/``503``/``504`` and connection errors.
- Error messages never echo raw response bodies or known secrets.
"""

from __future__ import annotations

# ///////////////////////////////////////////////////////////////
# IMPORTS
# ///////////////////////////////////////////////////////////////
# Standard library imports
import json
import time
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

# Third-party imports
import requests

# Local imports
from .._version import __version__
from ..shared.exceptions import (
    HttpHostError,
    HttpRedirectError,
    HttpRequestError,
)

# ///////////////////////////////////////////////////////////////
# CONSTANTS
# ///////////////////////////////////////////////////////////////

DEFAULT_TIMEOUT: tuple[float, float] = (10.0, 30.0)
"""Default ``(connect, read)`` timeout in seconds for JSON API calls."""

UPLOAD_TIMEOUT: tuple[float, float] = (10.0, 600.0)
"""Default ``(connect, read)`` timeout in seconds for large binary uploads."""

_RETRYABLE_STATUSES: frozenset[int] = frozenset({429, 502, 503, 504})
_IDEMPOTENT_METHODS: frozenset[str] = frozenset({"GET", "HEAD"})
_MAX_RETRY_AFTER_SECONDS = 60.0
_MAX_ERROR_CHARS = 240

# ///////////////////////////////////////////////////////////////
# HELPERS
# ///////////////////////////////////////////////////////////////


def _redact(text: str, secrets: Iterable[str]) -> str:
    """Replace any non-empty secret substring with ``***``."""
    cleaned = text
    for secret in secrets:
        if secret:
            cleaned = cleaned.replace(secret, "***")
    return cleaned


def _parse_retry_after(header_value: str | None) -> float | None:
    """Parse a numeric ``Retry-After`` header, capped safely."""
    if not header_value:
        return None
    try:
        seconds = float(header_value.strip())
    except ValueError:
        return None
    if seconds < 0:
        return 0.0
    return min(seconds, _MAX_RETRY_AFTER_SECONDS)


def _normalize_host_entry(host: str) -> str:
    """Normalize an allowlist host entry to lowercase ``host[:port]``."""
    cleaned = host.strip().lower().rstrip(".")
    if "://" in cleaned:
        parsed = urlparse(cleaned)
        hostname = (parsed.hostname or "").lower().rstrip(".")
        return f"{hostname}:{parsed.port}" if parsed.port else hostname
    return cleaned


# ///////////////////////////////////////////////////////////////
# CLASSES
# ///////////////////////////////////////////////////////////////


@dataclass(frozen=True)
class HttpResponse:
    """Immutable HTTP response wrapper with safe JSON and error parsing."""

    status_code: int
    headers: dict[str, str]
    body: bytes
    url: str

    @property
    def ok(self) -> bool:
        """Return True for 2xx responses."""
        return 200 <= self.status_code < 300

    def header(self, name: str, default: str = "") -> str:
        """Case-insensitive HTTP header lookup."""
        target = name.lower()
        for key, value in self.headers.items():
            if key.lower() == target:
                return value
        return default

    def json(self) -> Any:
        """Decode the response body as JSON, raising ``HttpRequestError`` on failure."""
        try:
            return json.loads(self.body.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            raise HttpRequestError(
                f"Expected JSON response from {self.url} (HTTP {self.status_code})."
            ) from exc

    def safe_error_summary(self, secrets: Iterable[str] = ()) -> str:
        """Extract a bounded, redacted error message from a JSON error body.

        Never returns raw HTML or arbitrary response text that could echo
        request headers.
        """
        summary = ""
        try:
            payload = json.loads(self.body.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            payload = None

        if isinstance(payload, dict):
            raw_msg = (
                payload.get("error_description")
                or payload.get("message")
                or (
                    payload.get("error", {}).get("message")
                    if isinstance(payload.get("error"), dict)
                    else payload.get("error")
                )
            )
            if isinstance(raw_msg, str):
                summary = " ".join(raw_msg.split())[:_MAX_ERROR_CHARS]

        if not summary:
            return f"HTTP {self.status_code}"
        return f"HTTP {self.status_code}: {_redact(summary, secrets)}"


class _HttpClient:
    """Host-locked HTTP client wrapping ``requests.Session``.

    Args:
        allowed_hosts: Non-empty collection of allowed ``host`` or ``host:port``
            targets. Every request URL is validated against this allowlist.
        secrets: Known sensitive values to scrub from all error messages.
        allow_http: Allow plaintext ``http://`` URLs (default: False).
        timeout: Default ``(connect, read)`` timeout in seconds.
        max_retries: Maximum number of retries on idempotent transient failures.
        session: Optional ``requests.Session`` override (testing seam).
        sleep_fn: Optional sleep callable for retry backoff (testing seam).
    """

    def __init__(
        self,
        allowed_hosts: Iterable[str],
        *,
        secrets: Iterable[str] = (),
        allow_http: bool = False,
        timeout: tuple[float, float] = DEFAULT_TIMEOUT,
        max_retries: int = 3,
        session: requests.Session | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        normalized = frozenset(
            _normalize_host_entry(h) for h in allowed_hosts if h.strip()
        )
        if not normalized:
            raise HttpHostError("HttpClient requires at least one allowed host.")
        self._allowed_hosts = normalized
        self._secrets = tuple(s for s in secrets if s)
        self._allow_http = allow_http
        self._timeout = timeout
        self._max_retries = max(0, max_retries)
        self._session = session or requests.Session()
        self._sleep = sleep_fn

    @property
    def allowed_hosts(self) -> frozenset[str]:
        """Return the immutable host allowlist."""
        return self._allowed_hosts

    def validate_url(self, url: str) -> str:
        """Validate ``url`` against scheme, credential, and host allowlist rules."""
        parsed = urlparse(url)
        scheme = parsed.scheme.lower()
        allowed_schemes = ("https", "http") if self._allow_http else ("https",)
        if scheme not in allowed_schemes:
            raise HttpHostError(f"Blocked request with disallowed scheme '{scheme}'.")
        if parsed.username is not None or parsed.password is not None:
            raise HttpHostError("Blocked request containing embedded URL credentials.")

        hostname = (parsed.hostname or "").lower().rstrip(".")
        if not hostname:
            raise HttpHostError("Blocked request with missing hostname.")
        host_key = f"{hostname}:{parsed.port}" if parsed.port else hostname
        if host_key not in self._allowed_hosts and hostname not in self._allowed_hosts:
            raise HttpHostError(
                f"Blocked request to untrusted host '{host_key}'. "
                f"Allowed: {', '.join(sorted(self._allowed_hosts))}."
            )
        return url

    def request(
        self,
        method: str,
        url: str,
        *,
        headers: Mapping[str, str] | None = None,
        params: Mapping[str, Any] | None = None,
        json_body: Any | None = None,
        data: Any | None = None,
        auth: tuple[str, str] | None = None,
        timeout: tuple[float, float] | float | None = None,
        allow_redirects: bool = False,
        allow_redirect_status: bool = False,
        retry: bool | None = None,
    ) -> HttpResponse:
        """Execute a validated HTTP request with safe retries and redaction."""
        self.validate_url(url)
        verb = method.upper()
        should_retry = (verb in _IDEMPOTENT_METHODS) if retry is None else retry
        max_attempts = (self._max_retries + 1) if should_retry else 1

        req_headers = {"User-Agent": f"EzCompiler/{__version__}"}
        if headers:
            req_headers.update(headers)
        effective_timeout = self._timeout if timeout is None else timeout

        for attempt in range(max_attempts):
            response = self._send_once(
                verb,
                url,
                headers=req_headers,
                params=params,
                json_body=json_body,
                data=data,
                auth=auth,
                timeout=effective_timeout,
                allow_redirects=allow_redirects,
                can_retry=attempt < max_attempts - 1,
                attempt=attempt,
            )
            if response is None:
                continue
            if (
                should_retry
                and response.status_code in _RETRYABLE_STATUSES
                and attempt < max_attempts - 1
            ):
                delay = _parse_retry_after(response.header("Retry-After"))
                backoff = delay if delay is not None else min(2.0**attempt, 16.0)
                self._sleep(backoff)
                continue
            if (
                300 <= response.status_code < 400
                and not allow_redirects
                and not allow_redirect_status
            ):
                location = response.header("Location")
                target = f" to '{location}'" if location else ""
                raise HttpRedirectError(
                    f"Blocked unexpected HTTP {response.status_code} redirect{target}. "
                    "Credentials are never forwarded across redirects."
                )
            return response

        raise HttpRequestError(
            f"HTTP {verb} request to {url} failed after {max_attempts} attempt(s)."
        )

    def _send_once(
        self,
        verb: str,
        url: str,
        *,
        headers: dict[str, str],
        params: Mapping[str, Any] | None,
        json_body: Any | None,
        data: Any | None,
        auth: tuple[str, str] | None,
        timeout: tuple[float, float] | float,
        allow_redirects: bool,
        can_retry: bool,
        attempt: int,
    ) -> HttpResponse | None:
        """Send one HTTP attempt; return ``None`` when retrying a network error."""
        try:
            raw = self._session.request(
                method=verb,
                url=url,
                headers=headers,
                params=params,
                json=json_body,
                data=data,
                auth=auth,
                timeout=timeout,
                allow_redirects=allow_redirects,
            )
        except (requests.ConnectionError, requests.Timeout) as exc:
            if can_retry:
                self._sleep(min(2.0**attempt, 16.0))
                return None
            msg = _redact(str(exc), self._secrets)
            raise HttpRequestError(f"Network error contacting {url}: {msg}") from exc
        except requests.RequestException as exc:
            msg = _redact(str(exc), self._secrets)
            raise HttpRequestError(
                f"HTTP request error contacting {url}: {msg}"
            ) from exc

        return HttpResponse(
            status_code=raw.status_code,
            headers=dict(raw.headers),
            body=raw.content,
            url=str(raw.url or url),
        )
