# ///////////////////////////////////////////////////////////////
# _TUF_STATUS - Snapshot of the local TUF tree
# Project: ezcompiler
# ///////////////////////////////////////////////////////////////

"""Value objects describing the local signed TUF tree."""

from __future__ import annotations

# ///////////////////////////////////////////////////////////////
# IMPORTS
# ///////////////////////////////////////////////////////////////
# Standard library imports
import math
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

# ///////////////////////////////////////////////////////////////
# CONSTANTS
# ///////////////////////////////////////////////////////////////

# Metadata lifetimes of a new or re-signed tree, in days. Long enough for an
# application released every few weeks or months.
DEFAULT_TUF_EXPIRATION_DAYS: dict[str, int] = {
    "root": 365,
    "targets": 365,
    "snapshot": 365,
    "timestamp": 365,
}

# ///////////////////////////////////////////////////////////////
# CLASSES
# ///////////////////////////////////////////////////////////////


@dataclass(frozen=True)
class TufVersion:
    """One application version signed in the tree."""

    version: str
    required: bool
    has_patch: bool


@dataclass(frozen=True)
class TufStatus:
    """State of the local tree, as clients would see it once published."""

    repo_dir: Path
    versions: tuple[TufVersion, ...]
    expirations: dict[str, datetime]
    withdrawn: tuple[str, ...]

    def days_left(self, role: str, *, now: datetime | None = None) -> int:
        """Days before ``role`` expires, 0 or less once it has expired.

        Rounded up to the next day: a role signed for 7 days has 7 days left
        right after signing.
        """
        remaining = self.expirations[role] - (now or datetime.now(UTC))
        return math.ceil(remaining.total_seconds() / 86400)

    def expiring_roles(
        self, within_days: int, *, now: datetime | None = None
    ) -> dict[str, int]:
        """Roles with fewer than ``within_days`` days left, expired ones included.

        Returns:
            dict[str, int]: Days left by role name.
        """
        left = {role: self.days_left(role, now=now) for role in self.expirations}
        return {role: days for role, days in left.items() if days < within_days}
