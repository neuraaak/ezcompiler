from __future__ import annotations

import pytest

from ezcompiler._types import PublisherPort
from ezcompiler.adapters import PublisherFactory
from ezcompiler.shared.exceptions import PublisherTypeError


def test_should_create_a_github_publisher() -> None:
    pub = PublisherFactory.create_publisher("github")
    assert isinstance(pub, PublisherPort)
    assert "GitHub" in pub.get_publisher_name()


def test_should_create_a_gitlab_publisher() -> None:
    pub = PublisherFactory.create_publisher(
        "gitlab", {"repo": "group/sub/proj", "host": "gitgud.io"}
    )
    assert isinstance(pub, PublisherPort)
    assert "GitLab" in pub.get_publisher_name()
    assert pub.config["host"] == "gitgud.io"


def test_should_create_a_bitbucket_publisher() -> None:
    pub = PublisherFactory.create_publisher(
        "bitbucket", {"repo": "toltegard/hydrus-media-bridge"}
    )
    assert isinstance(pub, PublisherPort)
    assert "Bitbucket" in pub.get_publisher_name()
    assert pub.config["repo"] == "toltegard/hydrus-media-bridge"


def test_should_be_case_insensitive() -> None:
    assert isinstance(PublisherFactory.create_publisher("GitHub"), PublisherPort)
    assert isinstance(PublisherFactory.create_publisher("GitLab"), PublisherPort)
    assert isinstance(PublisherFactory.create_publisher("BitBucket"), PublisherPort)


def test_should_forward_config_to_the_publisher() -> None:
    pub = PublisherFactory.create_publisher("github", {"repo": "o/r"})
    assert pub.config["repo"] == "o/r"


def test_should_reject_an_unknown_type() -> None:
    with pytest.raises(PublisherTypeError, match="nope"):
        PublisherFactory.create_publisher("nope")


def test_should_list_supported_types() -> None:
    assert PublisherFactory.get_supported_types() == ["github", "gitlab", "bitbucket"]


def test_concrete_publishers_are_not_exported_from_adapters() -> None:
    import ezcompiler.adapters as adapters

    assert "GitHubPublisher" not in adapters.__all__
    assert "GitLabPublisher" not in adapters.__all__
    assert "BitbucketPublisher" not in adapters.__all__
    assert "PublisherFactory" in adapters.__all__
