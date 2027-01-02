# ///////////////////////////////////////////////////////////////
# HTTP_EXCEPTIONS - HTTP transport and host security exceptions
# Project: ezcompiler
# ///////////////////////////////////////////////////////////////

"""Specialized exceptions for ezcompiler's hardened HTTP client."""

from __future__ import annotations

# ///////////////////////////////////////////////////////////////
# IMPORTS
# ///////////////////////////////////////////////////////////////
from ._base import EzCompilerError

# ///////////////////////////////////////////////////////////////
# EXCEPTIONS
# ///////////////////////////////////////////////////////////////


class HttpRequestError(EzCompilerError):
    """Base exception for HTTP transport failures."""


class HttpHostError(HttpRequestError):
    """Raised when a request targets an untrusted host or insecure scheme."""


class HttpRedirectError(HttpRequestError):
    """Raised when an authenticated request receives an unexpected redirect."""


class HttpStatusError(HttpRequestError):
    """Raised when an HTTP endpoint returns an unexpected error status."""

    def __init__(self, message: str, *, status_code: int) -> None:
        super().__init__(message)
        self.status_code = status_code
