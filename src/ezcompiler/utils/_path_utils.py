# ///////////////////////////////////////////////////////////////
# PATH_UTILS - Path helpers
# Project: ezcompiler
# ///////////////////////////////////////////////////////////////

"""
Path utilities - Helpers for paths written in the configuration.

Utils layer can only use DEBUG and ERROR log levels.
"""

from __future__ import annotations

# ///////////////////////////////////////////////////////////////
# IMPORTS
# ///////////////////////////////////////////////////////////////
# Standard library imports
import os
import re

# Local imports
from ..shared.exceptions import ConfigurationError

# ///////////////////////////////////////////////////////////////
# CONSTANTS
# ///////////////////////////////////////////////////////////////

# "$$" and "%%" stand for a literal "$" and "%".
_ENV_REFERENCE = re.compile(
    r"(?P<escape>\$\$|%%)"
    r"|\$\{(?P<braced>[^{}]+)\}"
    r"|\$(?P<plain>[A-Za-z_]\w*)"
    r"|%(?P<percent>[\w.()-]+)%"
)

# ///////////////////////////////////////////////////////////////
# FUNCTIONS
# ///////////////////////////////////////////////////////////////


def _reference_name(match: re.Match[str]) -> str | None:
    """Variable named by a reference, or None for an escaped character."""
    return match["braced"] or match["plain"] or match["percent"]


def references_env_vars(path: str) -> bool:
    """Tell whether ``path`` holds a ``%VAR%``, ``$VAR`` or ``${VAR}``."""
    return any(_reference_name(m) for m in _ENV_REFERENCE.finditer(path))


def expand_env_vars(path: str) -> str:
    """
    Replace ``%VAR%``, ``$VAR`` and ``${VAR}`` with their values.

    Unlike ``os.path.expandvars``, a variable without a value is an error
    instead of staying in the path, the syntax is the same on every platform,
    and an apostrophe in a folder name does not stop the expansion.

    Args:
        path: Path as written in the configuration

    Returns:
        str: The path with every variable replaced

    Raises:
        ConfigurationError: If a variable is undefined or empty
    """

    def value(match: re.Match[str]) -> str:
        name = _reference_name(match)
        if name is None:
            return match["escape"][0]
        # An empty value would turn "%ROOT%/apps" into "/apps".
        if not os.environ.get(name):
            raise ConfigurationError(
                f"Environment variable '{name}' is not set, but the "
                f"destination '{path}' uses it."
            )
        return os.environ[name]

    return _ENV_REFERENCE.sub(value, path)
