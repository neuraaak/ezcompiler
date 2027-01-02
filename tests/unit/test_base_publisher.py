# ///////////////////////////////////////////////////////////////
# TEST_BASE_PUBLISHER - Unit tests for REST BasePublisher helpers
# Project: ezcompiler
# ///////////////////////////////////////////////////////////////

"""Unit tests for shared validation and credential helpers on BasePublisher."""

# ruff: noqa: S105  # synthetic test token fixtures only

from __future__ import annotations

from pathlib import Path

import pytest

from ezcompiler.adapters.base_publisher import BasePublisher
from ezcompiler.shared import ResolvedCredentials
from ezcompiler.shared.exceptions import PublishAuthError, PublishError

pytestmark = pytest.mark.unit


class _DummyPublisher(BasePublisher):
    _provider_name = "github"

    def preflight(self) -> None:
        self._require_credentials()
        self._require_repo()

    def exists(self, tag: str) -> bool:
        return False

    def get_tag_commit(self, tag: str) -> str | None:
        return None

    def commit_exists(self, commit: str) -> bool:
        return False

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
        return "https://example.test/release"

    def get_publisher_name(self) -> str:
        return "Dummy"


def test_should_return_injected_credentials() -> None:
    creds = ResolvedCredentials(
        provider="github",
        host="github.com",
        source="env",
        auth_method="token",
        secret="ghp_test",
    )
    pub = _DummyPublisher({"credentials": creds, "repo": "o/r"})
    assert pub._require_credentials() is creds
    assert pub._require_repo() == "o/r"
    assert pub.config["repo"] == "o/r"


def test_should_raise_deferred_auth_error_when_credentials_missing() -> None:
    pub = _DummyPublisher({"auth_error": "Missing GITHUB_TOKEN"})
    with pytest.raises(PublishAuthError, match="Missing GITHUB_TOKEN"):
        pub._require_credentials()


def test_should_raise_default_auth_error_when_neither_creds_nor_message() -> None:
    pub = _DummyPublisher()
    with pytest.raises(PublishAuthError, match="ezcompiler auth login github"):
        pub._require_credentials()


def test_should_reject_missing_repo() -> None:
    pub = _DummyPublisher()
    with pytest.raises(PublishError, match="release_endpoint"):
        pub._require_repo()


@pytest.mark.parametrize("bad_tag", ["", "-v1.0.0", "v1.0 0", "v1.0\n0"])
def test_should_reject_invalid_tags(bad_tag: str) -> None:
    with pytest.raises(PublishError, match="Invalid release tag"):
        BasePublisher._validate_tag(bad_tag)


@pytest.mark.parametrize("bad_sha", ["", "123456", "not-a-hex-sha", "a" * 41])
def test_should_reject_invalid_commit_shas(bad_sha: str) -> None:
    with pytest.raises(PublishError, match="Invalid Git commit SHA"):
        BasePublisher._validate_commit(bad_sha)


def test_should_accept_valid_commit_shas() -> None:
    assert BasePublisher._validate_commit("abc1234") == "abc1234"
    assert BasePublisher._validate_commit(" " + "a" * 40 + " ") == "a" * 40


def test_should_reject_empty_missing_or_duplicate_assets(tmp_path: Path) -> None:
    with pytest.raises(PublishError, match="No asset"):
        BasePublisher._validate_assets([])

    missing = tmp_path / "missing.zip"
    with pytest.raises(PublishError, match="Asset not found"):
        BasePublisher._validate_assets([missing])

    dir_a = tmp_path / "a"
    dir_b = tmp_path / "b"
    dir_a.mkdir()
    dir_b.mkdir()
    f1 = dir_a / "App-1.0.0.zip"
    f2 = dir_b / "App-1.0.0.zip"
    f1.write_bytes(b"1")
    f2.write_bytes(b"2")
    with pytest.raises(PublishError, match="Duplicate release asset"):
        BasePublisher._validate_assets([f1, f2])
