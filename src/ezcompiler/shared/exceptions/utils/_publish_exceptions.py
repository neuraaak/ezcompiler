# ///////////////////////////////////////////////////////////////
# PUBLISH_EXCEPTIONS - Release publication exceptions
# Project: ezcompiler
# ///////////////////////////////////////////////////////////////

"""Specialized exceptions for release publication."""

from __future__ import annotations

# ///////////////////////////////////////////////////////////////
# IMPORTS
# ///////////////////////////////////////////////////////////////
from ._base import EzCompilerError

# ///////////////////////////////////////////////////////////////
# EXCEPTIONS
# ///////////////////////////////////////////////////////////////


class PublishError(EzCompilerError):
    """Base exception for release publication errors (canonical)."""


class PublisherTypeError(PublishError):
    """Raised when the requested publisher type is not supported."""


class PublishCliError(PublishError):
    """Deprecated compatibility exception from external CLI publishers (removed in 6.0 cleanup)."""


class PublishAuthError(PublishError):
    """Raised when release publication authentication fails or is missing."""


class PublishConflictError(PublishError):
    """Raised when a release, draft, or versioned asset already exists remotely."""


class PublishTagMismatchError(PublishError):
    """Raised when a remote Git tag is missing or points to an unexpected commit."""
