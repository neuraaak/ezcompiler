# ///////////////////////////////////////////////////////////////
# PUBLISHER_FACTORY - Factory for creating publisher instances
# Project: ezcompiler
# ///////////////////////////////////////////////////////////////

"""
Publisher factory - Factory for creating release publisher instances.

Callers go through this factory rather than instantiating concrete
publishers, which stay private to the adapters package.
"""

from __future__ import annotations

# ///////////////////////////////////////////////////////////////
# IMPORTS
# ///////////////////////////////////////////////////////////////
# Standard library imports
from typing import Any

# Local imports
from .._types import PublisherPort
from ..shared.exceptions import PublisherTypeError
from ._bitbucket_publisher import BitbucketPublisher
from ._github_publisher import GitHubPublisher
from ._gitlab_publisher import GitLabPublisher

# ///////////////////////////////////////////////////////////////
# CONSTANTS
# ///////////////////////////////////////////////////////////////

_SUPPORTED: tuple[str, ...] = ("github", "gitlab", "bitbucket")

# ///////////////////////////////////////////////////////////////
# CLASSES
# ///////////////////////////////////////////////////////////////


class PublisherFactory:
    """
    Factory class for creating release publisher instances.

    Example:
        >>> publisher = PublisherFactory.create_publisher("github", {"repo": "o/r"})
        >>> PublisherFactory.get_supported_types()
        ['github', 'gitlab', 'bitbucket']
    """

    # ////////////////////////////////////////////////
    # FACTORY METHODS
    # ////////////////////////////////////////////////

    @staticmethod
    def create_publisher(
        publish_type: str, config: dict[str, Any] | None = None
    ) -> PublisherPort:
        """
        Create a publisher instance based on the specified type.

        Args:
            publish_type: Platform name ("github", "gitlab", or "bitbucket").
            config: Configuration dictionary for the publisher (default: None).

        Returns:
            PublisherPort: Configured publisher instance (satisfies the Port).

        Raises:
            PublisherTypeError: If the platform is not supported.
        """
        publish_type = publish_type.lower()

        if publish_type == "github":
            return GitHubPublisher(config)

        if publish_type == "gitlab":
            return GitLabPublisher(config)

        if publish_type == "bitbucket":
            return BitbucketPublisher(config)

        raise PublisherTypeError(
            f"Unsupported publication platform: '{publish_type}'. "
            f"Supported: {', '.join(_SUPPORTED)}."
        )

    @staticmethod
    def get_supported_types() -> list[str]:
        """
        Get the list of supported publication platforms.

        Returns:
            list[str]: Supported platform names.
        """
        return list(_SUPPORTED)
