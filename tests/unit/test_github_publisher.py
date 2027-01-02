# ///////////////////////////////////////////////////////////////
# TEST_GITHUB_PUBLISHER - Unit tests for REST GitHubPublisher
# Project: ezcompiler
# ///////////////////////////////////////////////////////////////

"""Unit tests for GitHubPublisher REST API workflows, atomicity, and security."""

# ruff: noqa: S105  # synthetic test token fixtures only

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest

from ezcompiler.adapters import HttpClientFactory, PublisherFactory
from ezcompiler.shared import ResolvedCredentials
from ezcompiler.shared.exceptions import (
    PublishAuthError,
    PublishConflictError,
    PublishError,
)

pytestmark = pytest.mark.unit

_SYNTHETIC_TOKEN = "ghp_SyntheticTokenValueForUnitTestsOnly123456"


def _raw_resp(
    status_code: int = 200,
    payload: Any = None,
    *,
    headers: dict[str, str] | None = None,
    url: str = "https://api.github.com/test",
) -> MagicMock:
    resp = MagicMock()
    resp.status_code = status_code
    resp.headers = headers or {}
    resp.url = url
    if payload is None:
        resp.content = b""
    elif isinstance(payload, bytes):
        resp.content = payload
    else:
        resp.content = json.dumps(payload).encode("utf-8")
    return resp


def _make_publisher(
    responses: list[MagicMock],
    *,
    repo: str = "neuraaak/ezcompiler",
    token: str = _SYNTHETIC_TOKEN,
) -> tuple[Any, MagicMock]:
    session = MagicMock()
    session.request.side_effect = responses
    http_client = HttpClientFactory.create_client(
        allowed_hosts=("api.github.com", "uploads.github.com"),
        secrets=(token,),
        session=session,
        max_retries=0,
    )
    creds = ResolvedCredentials(
        provider="github",
        host="github.com",
        source="env",
        auth_method="token",
        secret=token,
    )
    pub = PublisherFactory.create_publisher(
        "github",
        {"repo": repo, "credentials": creds, "http_client": http_client},
    )
    return pub, session


def test_publisher_name_has_no_gh_cli_reference() -> None:
    pub = PublisherFactory.create_publisher("github", {"repo": "o/r"})
    assert pub.get_publisher_name() == "GitHub Releases"


# ------------------------------------------------
# preflight()
# ------------------------------------------------


def test_preflight_succeeds_when_repo_accessible_with_push() -> None:
    pub, session = _make_publisher(
        [
            _raw_resp(
                200, {"full_name": "neuraaak/ezcompiler", "permissions": {"push": True}}
            )
        ]
    )
    pub.preflight()
    call = session.request.call_args.kwargs
    assert call["method"] == "GET"
    assert call["url"] == "https://api.github.com/repos/neuraaak/ezcompiler"
    assert call["headers"]["Authorization"] == f"Bearer {_SYNTHETIC_TOKEN}"
    assert call["headers"]["X-GitHub-Api-Version"] == "2022-11-28"
    assert call["allow_redirects"] is False


def test_preflight_rejects_401_as_auth_error() -> None:
    pub, _ = _make_publisher([_raw_resp(401, {"message": "Bad credentials"})])
    with pytest.raises(PublishAuthError, match="ezcompiler auth login github"):
        pub.preflight()


def test_preflight_rejects_missing_push_permission() -> None:
    pub, _ = _make_publisher([_raw_resp(200, {"permissions": {"push": False}})])
    with pytest.raises(PublishAuthError, match="push permission"):
        pub.preflight()


def test_preflight_rejects_404_repo() -> None:
    pub, _ = _make_publisher([_raw_resp(404, {"message": "Not Found"})])
    with pytest.raises(PublishError, match="not found"):
        pub.preflight()


def test_preflight_redacts_secret_even_if_echoed_in_error() -> None:
    pub, _ = _make_publisher(
        [_raw_resp(403, {"message": f"Denied for {_SYNTHETIC_TOKEN}"})]
    )
    with pytest.raises(PublishAuthError) as exc_info:
        pub.preflight()
    assert _SYNTHETIC_TOKEN not in str(exc_info.value)


# ------------------------------------------------
# exists()
# ------------------------------------------------


def test_exists_returns_true_on_200() -> None:
    pub, _ = _make_publisher([_raw_resp(200, {"id": 1, "tag_name": "v1.0.0"})])
    assert pub.exists("v1.0.0") is True


def test_exists_verifies_repo_before_reporting_false_on_404() -> None:
    # First 404 on /releases/tags/v1.0.0, then 200 on /repos/o/r
    pub, session = _make_publisher(
        [
            _raw_resp(404, {"message": "Not Found"}),
            _raw_resp(200, {"full_name": "neuraaak/ezcompiler"}),
        ]
    )
    assert pub.exists("v1.0.0") is False
    assert session.request.call_count == 2


def test_exists_never_treats_repo_404_or_401_as_absent_release() -> None:
    pub, _ = _make_publisher(
        [
            _raw_resp(404, {"message": "Not Found"}),
            _raw_resp(404, {"message": "Not Found"}),
        ]
    )
    with pytest.raises(PublishError, match="not found"):
        pub.exists("v1.0.0")


def test_exists_raises_auth_error_on_401() -> None:
    pub, _ = _make_publisher([_raw_resp(401, {"message": "Bad credentials"})])
    with pytest.raises(PublishAuthError):
        pub.exists("v1.0.0")


# ------------------------------------------------
# get_tag_commit() & commit_exists()
# ------------------------------------------------


def test_get_tag_commit_returns_sha_for_lightweight_tag() -> None:
    sha = "a" * 40
    pub, _ = _make_publisher(
        [
            _raw_resp(
                200,
                {"ref": "refs/tags/v1.0.0", "object": {"type": "commit", "sha": sha}},
            )
        ]
    )
    assert pub.get_tag_commit("v1.0.0") == sha


def test_get_tag_commit_dereferences_annotated_tag() -> None:
    tag_obj_sha = "1" * 40
    commit_sha = "2" * 40
    pub, session = _make_publisher(
        [
            _raw_resp(200, {"object": {"type": "tag", "sha": tag_obj_sha}}),
            _raw_resp(200, {"object": {"type": "commit", "sha": commit_sha}}),
        ]
    )
    assert pub.get_tag_commit("v1.0.0") == commit_sha
    assert session.request.call_count == 2
    assert f"/git/tags/{tag_obj_sha}" in session.request.call_args_list[1].kwargs["url"]


def test_get_tag_commit_returns_none_when_tag_absent() -> None:
    pub, _ = _make_publisher([_raw_resp(404, {"message": "Not Found"})])
    assert pub.get_tag_commit("v9.9.9") is None


def test_commit_exists_handles_200_and_404() -> None:
    sha = "b" * 40
    pub_ok, _ = _make_publisher([_raw_resp(200, {"sha": sha})])
    assert pub_ok.commit_exists(sha) is True

    pub_missing, _ = _make_publisher([_raw_resp(422, {"message": "No commit found"})])
    assert pub_missing.commit_exists(sha) is False


# ------------------------------------------------
# publish(): draft -> upload -> patch atomicity & --resume
# ------------------------------------------------


def test_publish_creates_draft_uploads_assets_then_finalizes(tmp_path: Path) -> None:
    exe = tmp_path / "App-1.0.0-setup.exe"
    zip_file = tmp_path / "App-1.0.0.zip"
    exe.write_bytes(b"installer-bytes")
    zip_file.write_bytes(b"zip-bytes")

    pub, session = _make_publisher(
        [
            # 1. GET /releases (no existing draft)
            _raw_resp(200, []),
            # 2. POST /releases (create draft)
            _raw_resp(
                201,
                {
                    "id": 42,
                    "draft": True,
                    "html_url": "https://github.com/neuraaak/ezcompiler/releases/tag/untagged-42",
                    "upload_url": "https://uploads.github.com/repos/neuraaak/ezcompiler/releases/42/assets{?name,label}",
                },
            ),
            # 3. POST uploads.github.com (exe)
            _raw_resp(201, {"id": 101, "name": exe.name, "state": "uploaded"}),
            # 4. POST uploads.github.com (zip)
            _raw_resp(201, {"id": 102, "name": zip_file.name, "state": "uploaded"}),
            # 5. PATCH /releases/42 {"draft": False}
            _raw_resp(
                200,
                {
                    "id": 42,
                    "draft": False,
                    "html_url": "https://github.com/neuraaak/ezcompiler/releases/tag/v1.0.0",
                },
            ),
        ]
    )

    url = pub.publish(
        [exe, zip_file],
        tag="v1.0.0",
        title="App v1.0.0",
        notes=None,
        prerelease=False,
        draft=False,
        target_commit="c" * 40,
    )

    assert url == "https://github.com/neuraaak/ezcompiler/releases/tag/v1.0.0"
    calls = session.request.call_args_list
    assert len(calls) == 5

    # Draft creation payload
    create_kw = calls[1].kwargs
    assert create_kw["method"] == "POST"
    assert create_kw["json"]["draft"] is True
    assert create_kw["json"]["generate_release_notes"] is True
    assert create_kw["json"]["target_commitish"] == "c" * 40

    # Asset uploads go to uploads.github.com with exact Content-Length
    upload_1 = calls[2].kwargs
    assert (
        upload_1["url"]
        == "https://uploads.github.com/repos/neuraaak/ezcompiler/releases/42/assets"
    )
    assert upload_1["params"] == {"name": exe.name}
    assert upload_1["headers"]["Content-Length"] == str(len(b"installer-bytes"))

    # Finalize PATCH sets draft=False
    patch_kw = calls[4].kwargs
    assert patch_kw["method"] == "PATCH"
    assert patch_kw["json"] == {"draft": False}


def test_publish_leaves_draft_when_draft_true(tmp_path: Path) -> None:
    asset = tmp_path / "App-1.0.0.zip"
    asset.write_bytes(b"zip")
    pub, session = _make_publisher(
        [
            _raw_resp(200, []),
            _raw_resp(
                201,
                {
                    "id": 7,
                    "draft": True,
                    "html_url": "https://github.com/neuraaak/ezcompiler/releases/tag/draft-7",
                    "upload_url": "https://uploads.github.com/repos/neuraaak/ezcompiler/releases/7/assets{?name,label}",
                },
            ),
            _raw_resp(201, {"id": 10, "state": "uploaded"}),
        ]
    )

    url = pub.publish(
        [asset], tag="v1.0.0", title="App v1.0.0", notes="Literal notes", draft=True
    )
    assert url.endswith("/draft-7")
    assert session.request.call_count == 3
    assert session.request.call_args_list[1].kwargs["json"]["body"] == "Literal notes"


def test_publish_blocks_untrusted_upload_url_host(tmp_path: Path) -> None:
    asset = tmp_path / "App-1.0.0.zip"
    asset.write_bytes(b"zip")
    pub, session = _make_publisher(
        [
            _raw_resp(200, []),
            _raw_resp(
                201,
                {
                    "id": 9,
                    "draft": True,
                    "html_url": "https://github.com/o/r/releases/9",
                    "upload_url": "https://evil.example/upload{?name}",
                },
            ),
        ]
    )
    with pytest.raises(PublishError, match="unsafe GitHub upload_url"):
        pub.publish([asset], tag="v1.0.0", title="App v1.0.0")
    assert session.request.call_count == 2


def test_publish_reports_draft_id_and_resume_hint_when_upload_fails(
    tmp_path: Path,
) -> None:
    asset = tmp_path / "App-1.0.0.zip"
    asset.write_bytes(b"zip")
    pub, _ = _make_publisher(
        [
            _raw_resp(200, []),
            _raw_resp(
                201,
                {
                    "id": 99,
                    "draft": True,
                    "html_url": "https://github.com/o/r/releases/99",
                    "upload_url": "https://uploads.github.com/repos/neuraaak/ezcompiler/releases/99/assets{?name}",
                },
            ),
            _raw_resp(502, {"message": "Bad Gateway"}),
        ]
    )
    with pytest.raises(PublishError, match="id=99.*--resume"):
        pub.publish([asset], tag="v1.0.0", title="App v1.0.0")


def test_publish_refuses_existing_draft_without_resume(tmp_path: Path) -> None:
    asset = tmp_path / "App-1.0.0.zip"
    asset.write_bytes(b"zip")
    pub, _ = _make_publisher(
        [
            _raw_resp(
                200,
                [
                    {
                        "id": 55,
                        "draft": True,
                        "tag_name": "v1.0.0",
                        "assets": [],
                    }
                ],
            )
        ]
    )
    with pytest.raises(PublishConflictError, match="id=55.*--resume"):
        pub.publish([asset], tag="v1.0.0", title="App v1.0.0", resume=False)


def test_publish_resume_reuses_uploaded_asset_and_replaces_starter_asset(
    tmp_path: Path,
) -> None:
    exe = tmp_path / "App-1.0.0-setup.exe"
    zip_file = tmp_path / "App-1.0.0.zip"
    exe.write_bytes(b"12345")
    zip_file.write_bytes(b"abcdef")

    pub, session = _make_publisher(
        [
            # 1. Existing draft with exe already uploaded & zip stuck in 'starter'
            _raw_resp(
                200,
                [
                    {
                        "id": 55,
                        "draft": True,
                        "tag_name": "v1.0.0",
                        "html_url": "https://github.com/neuraaak/ezcompiler/releases/55",
                        "upload_url": "https://uploads.github.com/repos/neuraaak/ezcompiler/releases/55/assets{?name}",
                        "assets": [
                            {
                                "id": 201,
                                "name": exe.name,
                                "state": "uploaded",
                                "size": 5,
                            },
                            {
                                "id": 202,
                                "name": zip_file.name,
                                "state": "starter",
                                "size": 2,
                            },
                        ],
                    }
                ],
            ),
            # 2. DELETE broken starter asset 202
            _raw_resp(204),
            # 3. Upload missing zip_file (exe skipped!)
            _raw_resp(201, {"id": 203, "name": zip_file.name, "state": "uploaded"}),
            # 4. PATCH draft=False
            _raw_resp(
                200,
                {
                    "id": 55,
                    "draft": False,
                    "html_url": "https://github.com/neuraaak/ezcompiler/releases/tag/v1.0.0",
                },
            ),
        ]
    )

    url = pub.publish([exe, zip_file], tag="v1.0.0", title="App v1.0.0", resume=True)
    assert url == "https://github.com/neuraaak/ezcompiler/releases/tag/v1.0.0"
    calls = session.request.call_args_list
    assert len(calls) == 4
    assert calls[1].kwargs["method"] == "DELETE"
    assert calls[1].kwargs["url"].endswith("/releases/assets/202")
    assert calls[2].kwargs["params"] == {"name": zip_file.name}
    assert calls[3].kwargs["method"] == "PATCH"
