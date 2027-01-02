# ///////////////////////////////////////////////////////////////
# AUTH_EXCEPTIONS - Authentication and credential store exceptions
# Project: ezcompiler
# ///////////////////////////////////////////////////////////////

"""Specialized exceptions for authentication and secure credential storage."""

from __future__ import annotations

# ///////////////////////////////////////////////////////////////
# IMPORTS
# ///////////////////////////////////////////////////////////////
from ._base import EzCompilerError

# ///////////////////////////////////////////////////////////////
# EXCEPTIONS
# ///////////////////////////////////////////////////////////////


class AuthError(EzCompilerError):
    """Base exception for authentication and credential resolution errors."""


class KeyringUnavailableError(AuthError):
    """Raised when no trusted OS credential store backend is available."""


class KeyringLockedError(AuthError):
    """Raised when the OS credential store is locked or cannot be unlocked."""


class CredentialValidationError(AuthError):
    """Raised when credentials are missing, partial, conflicting, or invalid."""


class CredentialProtectionError(AuthError):
    """Raised when OS-level credential protection (such as DPAPI) fails."""
