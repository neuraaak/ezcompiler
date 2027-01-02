from __future__ import annotations

from pathlib import Path

from ezcompiler._types import PublisherPort
from ezcompiler.adapters import PublisherFactory


class _Conforming:
    def preflight(self) -> None:
        return None

    def exists(self, tag: str) -> bool:
        return False

    def get_tag_commit(self, tag: str) -> str | None:
        return "a" * 40

    def commit_exists(self, commit: str) -> bool:
        return True

    def publish(
        self,
        assets: list[Path],
        *,
        tag: str,
        title: str,
        notes: str | None = None,
        prerelease: bool = False,
        draft: bool = False,
        target_commit: str | None = None,
        resume: bool = False,
    ) -> str:
        return f"https://example.test/releases/{tag}"

    def get_publisher_name(self) -> str:
        return "fake"


class _NotConforming:
    def get_publisher_name(self) -> str:
        return "nope"


class _MissingExists:
    def publish(
        self,
        assets: list[Path],
        *,
        tag: str,
        title: str,
        notes: str | None = None,
        prerelease: bool = False,
        draft: bool = False,
        target_commit: str | None = None,
        resume: bool = False,
    ) -> str:
        return ""

    def get_publisher_name(self) -> str:
        return "partial"


def test_conforming_object_is_a_publisher_port() -> None:
    assert isinstance(_Conforming(), PublisherPort)


def test_github_publisher_satisfies_publisher_port() -> None:
    pub = PublisherFactory.create_publisher("github", {"repo": "o/r"})
    assert isinstance(pub, PublisherPort)


def test_object_without_publish_is_not_a_publisher_port() -> None:
    assert not isinstance(_NotConforming(), PublisherPort)


def test_object_missing_exists_is_not_a_publisher_port() -> None:
    assert not isinstance(_MissingExists(), PublisherPort)
