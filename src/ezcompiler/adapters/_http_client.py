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
import io
import json
import re
import secrets as py_secrets
import time
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, BinaryIO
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
_HEADER_PARAM_ESCAPES = str.maketrans({'"': "%22", "\r": "%0D", "\n": "%0A"})
_LINK_NEXT_RE = re.compile(r'<([^>]+)>\s*;\s*[^,]*\brel="?next"?', re.IGNORECASE)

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


def _parse_next_link(link_header: str) -> str | None:
    """Extract the ``rel="next"`` URL from an RFC 5988 ``Link`` header."""
    if not link_header:
        return None
    for part in link_header.split(","):
        match = _LINK_NEXT_RE.search(part.strip())
        if match:
            return match.group(1).strip()
    return None


class MultipartFileBody:
    """Streaming ``multipart/form-data`` body that reads a file from disk on demand.

    ``requests`` builds a ``files=`` body in memory, costing roughly twice the
    artifact size. This object exposes ``read`` and ``__len__`` so ``requests``
    sends an exact ``Content-Length`` header and streams the file in chunks.
    """

    def __init__(
        self,
        file: BinaryIO,
        file_size: int,
        filename: str,
        *,
        field_name: str = "file",
        extra_fields: Mapping[str, str] | None = None,
        content_type: str = "application/octet-stream",
    ) -> None:
        self.boundary = py_secrets.token_hex(16)
        safe_field = field_name.translate(_HEADER_PARAM_ESCAPES)
        safe_name = filename.translate(_HEADER_PARAM_ESCAPES)

        parts_head: list[str] = []
        for key, value in (extra_fields or {}).items():
            safe_key = key.translate(_HEADER_PARAM_ESCAPES)
            parts_head.append(
                f"--{self.boundary}\r\n"
                f'Content-Disposition: form-data; name="{safe_key}"\r\n\r\n'
                f"{value}\r\n"
            )
        parts_head.append(
            f"--{self.boundary}\r\n"
            "Content-Disposition: form-data; "
            f'name="{safe_field}"; filename="{safe_name}"\r\n'
            f"Content-Type: {content_type}\r\n\r\n"
        )
        head = "".join(parts_head).encode()
        tail = f"\r\n--{self.boundary}--\r\n".encode()
        self._length = len(head) + file_size + len(tail)
        self._parts: list[BinaryIO] = [io.BytesIO(head), file, io.BytesIO(tail)]

    @property
    def content_type(self) -> str:
        """Content-Type header value carrying the boundary."""
        return f"multipart/form-data; boundary={self.boundary}"

    def __len__(self) -> int:
        return self._length

    def read(self, size: int | None = -1) -> bytes:
        """Return up to ``size`` bytes of the body (all of it when negative)."""
        if size is None or size < 0:
            size = self._length
        chunks: list[bytes] = []
        while size > 0 and self._parts:
            chunk = self._parts[0].read(size)
            if not chunk:
                self._parts.pop(0)
                continue
            chunks.append(chunk)
            size -= len(chunk)
        return b"".join(chunks)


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
            if attempt > 0 and data is not None and hasattr(data, "seek"):
                data.seek(0)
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

    def upload_file(
        self,
        method: str,
        url: str,
        file_path: Path,
        *,
        headers: Mapping[str, str] | None = None,
        params: Mapping[str, Any] | None = None,
        content_type: str = "application/octet-stream",
        auth: tuple[str, str] | None = None,
        timeout: tuple[float, float] | float = UPLOAD_TIMEOUT,
        retry: bool | None = None,
    ) -> HttpResponse:
        """Stream a binary file directly from disk with explicit ``Content-Length``."""
        self.validate_url(url)
        if not file_path.is_file():
            raise HttpRequestError(f"Upload file not found: {file_path}")
        file_size = file_path.stat().st_size
        req_headers = dict(headers or {})
        req_headers["Content-Type"] = content_type
        req_headers["Content-Length"] = str(file_size)
        verb = method.upper()
        effective_retry = (verb == "PUT") if retry is None else retry
        with file_path.open("rb") as handle:
            return self.request(
                verb,
                url,
                headers=req_headers,
                params=params,
                data=handle,
                auth=auth,
                timeout=timeout,
                retry=effective_retry,
            )

    def upload_multipart_file(
        self,
        url: str,
        file_path: Path,
        *,
        field_name: str = "files",
        filename: str | None = None,
        extra_fields: Mapping[str, str] | None = None,
        headers: Mapping[str, str] | None = None,
        params: Mapping[str, Any] | None = None,
        auth: tuple[str, str] | None = None,
        timeout: tuple[float, float] | float = UPLOAD_TIMEOUT,
    ) -> HttpResponse:
        """Stream a single file as ``multipart/form-data`` directly from disk."""
        self.validate_url(url)
        if not file_path.is_file():
            raise HttpRequestError(f"Upload file not found: {file_path}")
        file_size = file_path.stat().st_size
        target_name = filename or file_path.name
        with file_path.open("rb") as handle:
            body = MultipartFileBody(
                handle,
                file_size,
                target_name,
                field_name=field_name,
                extra_fields=extra_fields,
            )
            req_headers = dict(headers or {})
            req_headers["Content-Type"] = body.content_type
            req_headers["Content-Length"] = str(len(body))
            return self.request(
                "POST",
                url,
                headers=req_headers,
                params=params,
                data=body,
                auth=auth,
                timeout=timeout,
                retry=False,
            )

    def iter_link_pages(
        self,
        url: str,
        *,
        headers: Mapping[str, str] | None = None,
        params: Mapping[str, Any] | None = None,
        auth: tuple[str, str] | None = None,
        max_pages: int = 50,
    ) -> Iterator[HttpResponse]:
        """Iterate paginated ``GET`` responses following RFC 5988 ``Link`` ``next``."""
        next_url: str | None = url
        next_params = params
        for _ in range(max(1, max_pages)):
            if not next_url:
                break
            response = self.request(
                "GET",
                next_url,
                headers=headers,
                params=next_params,
                auth=auth,
            )
            yield response
            if not response.ok:
                break
            next_url = _parse_next_link(response.header("Link"))
            next_params = None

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
