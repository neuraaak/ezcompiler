# ///////////////////////////////////////////////////////////////
# TEST_GITLAB_PUBLISHER - Unit tests for REST GitLabPublisher
# Project: ezcompiler
# ///////////////////////////////////////////////////////////////

"""Unit tests for GitLabPublisher REST API v4 and Generic Package Registry."""

# ruff: noqa: S105  # synthetic test token fixtures only

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest

from ezcompiler._types import PublisherPort
from ezcompiler.adapters import HttpClientFactory, PublisherFactory
from ezcompiler.shared import ResolvedCredentials
from ezcompiler.shared.exceptions import (
    PublishAuthError,
    PublishConflictError,
    PublishError,
)

pytestmark = pytest.mark.unit

_SYNTHETIC_TOKEN = "glpat-SyntheticTokenValueForUnitTestsOnly123456"


def _raw_resp(
    status_code: int = 200,
    payload: Any = None,
    *,
    headers: dict[str, str] | None = None,
    url: str = "https://gitlab.com/api/v4/test",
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
    repo: str = "group/sub/my-app",
    host: str = "gitgud.io",
    token: str = _SYNTHETIC_TOKEN,
    auth_method: str = "token",
) -> tuple[Any, MagicMock]:
    session = MagicMock()
    session.request.side_effect = responses
    http_client = HttpClientFactory.create_client(
        allowed_hosts=(host,),
        secrets=(token,),
        session=session,
        max_retries=0,
    )
    creds = ResolvedCredentials(
        provider="gitlab",
        host=host,
        source="env",
        auth_method=auth_method,  # type: ignore[arg-type]
        secret=token,
    )
    pub = PublisherFactory.create_publisher(
        "gitlab",
        {
            "repo": repo,
            "host": host,
            "credentials": creds,
            "http_client": http_client,
        },
    )
    return pub, session


def test_gitlab_publisher_satisfies_port_and_name() -> None:
    pub = PublisherFactory.create_publisher("gitlab", {"repo": "group/proj"})
    assert isinstance(pub, PublisherPort)
    assert pub.get_publisher_name() == "GitLab Releases"


# ------------------------------------------------
# preflight() & auth methods
# ------------------------------------------------


@pytest.mark.parametrize(
    ("auth_method", "expected_header", "expected_value"),
    [
        ("token", "PRIVATE-TOKEN", _SYNTHETIC_TOKEN),
        ("job_token", "JOB-TOKEN", _SYNTHETIC_TOKEN),
        ("oauth_device", "Authorization", f"Bearer {_SYNTHETIC_TOKEN}"),
    ],
)
def test_preflight_sends_correct_auth_header_and_encodes_subgroups(
    auth_method: str, expected_header: str, expected_value: str
) -> None:
    pub, session = _make_publisher(
        [_raw_resp(200, {"id": 12, "default_branch": "main"})],
        repo="org/team/my-app",
        host="gitgud.io",
        auth_method=auth_method,
    )
    pub.preflight()
    call = session.request.call_args.kwargs
    assert call["method"] == "GET"
    assert call["url"] == "https://gitgud.io/api/v4/projects/org%2Fteam%2Fmy-app"
    assert call["headers"][expected_header] == expected_value
    assert call["allow_redirects"] is False


def test_preflight_rejects_401_403_404_and_redacts_secret() -> None:
    pub_401, _ = _make_publisher([_raw_resp(401, {"message": "401 Unauthorized"})])
    with pytest.raises(PublishAuthError, match="ezcompiler auth login gitlab"):
        pub_401.preflight()

    pub_403, _ = _make_publisher(
        [_raw_resp(403, {"message": f"Denied {_SYNTHETIC_TOKEN}"})]
    )
    with pytest.raises(PublishAuthError) as exc_info:
        pub_403.preflight()
    assert _SYNTHETIC_TOKEN not in str(exc_info.value)

    pub_404, _ = _make_publisher([_raw_resp(404, {"message": "404 Project Not Found"})])
    with pytest.raises(PublishError, match="was not found"):
        pub_404.preflight()


# ------------------------------------------------
# exists(), get_tag_commit(), commit_exists()
# ------------------------------------------------


def test_exists_returns_true_on_200_and_verifies_project_on_404() -> None:
    pub_yes, _ = _make_publisher([_raw_resp(200, {"tag_name": "v1.0.0"})])
    assert pub_yes.exists("v1.0.0") is True

    pub_no, session = _make_publisher(
        [
            _raw_resp(404, {"message": "404 Not Found"}),
            _raw_resp(200, {"id": 1, "default_branch": "main"}),
        ]
    )
    assert pub_no.exists("v1.0.0") is False
    assert session.request.call_count == 2

    # Never report False when the project itself is unreachable
    pub_bad, _ = _make_publisher(
        [
            _raw_resp(404, {"message": "404 Not Found"}),
            _raw_resp(404, {"message": "404 Project Not Found"}),
        ]
    )
    with pytest.raises(PublishError, match="was not found"):
        pub_bad.exists("v1.0.0")


def test_get_tag_commit_and_commit_exists() -> None:
    sha = "a" * 40
    pub, _ = _make_publisher(
        [
            _raw_resp(200, {"name": "v1.0.0", "commit": {"id": sha}}),
            _raw_resp(404, {"message": "404 Tag Not Found"}),
            _raw_resp(200, {"id": sha}),
            _raw_resp(404, {"message": "404 Commit Not Found"}),
        ]
    )
    assert pub.get_tag_commit("v1.0.0") == sha
    assert pub.get_tag_commit("v9.9.9") is None
    assert pub.commit_exists(sha) is True
    assert pub.commit_exists("b" * 40) is False


# ------------------------------------------------
# publish(): Generic Package Registry -> Release creation
# ------------------------------------------------


def test_publish_uploads_generic_packages_before_creating_release(
    tmp_path: Path,
) -> None:
    exe = tmp_path / "App-2.1.0-setup.exe"
    zip_file = tmp_path / "App-2.1.0.zip"
    exe.write_bytes(b"exe-data")
    zip_file.write_bytes(b"zip-data")

    pub, session = _make_publisher(
        [
            # 1. PUT exe into Generic Package Registry
            _raw_resp(201, {"message": "201 Created"}),
            # 2. PUT zip into Generic Package Registry
            _raw_resp(201, {"message": "201 Created"}),
            # 3. POST /releases linking both packages
            _raw_resp(
                201,
                {
                    "tag_name": "v2.1.0",
                    "_links": {
                        "self": "https://gitgud.io/group/sub/my-app/-/releases/v2.1.0"
                    },
                },
            ),
        ],
        repo="group/sub/my-app",
        host="gitgud.io",
    )

    url = pub.publish(
        [exe, zip_file],
        tag="v2.1.0",
        title="App v2.1.0",
        notes="Release notes",
        target_commit="c" * 40,
    )

    assert url == "https://gitgud.io/group/sub/my-app/-/releases/v2.1.0"
    calls = session.request.call_args_list
    assert len(calls) == 3

    # Package 1 PUT
    put1 = calls[0].kwargs
    assert put1["method"] == "PUT"
    assert (
        put1["url"]
        == "https://gitgud.io/api/v4/projects/group%2Fsub%2Fmy-app/packages/generic/my-app/2.1.0/App-2.1.0-setup.exe"
    )
    assert put1["params"] == {"status": "default"}
    assert put1["headers"]["Content-Length"] == str(len(b"exe-data"))

    # Release POST last with direct_asset_path and link_type="package"
    post = calls[2].kwargs
    assert post["method"] == "POST"
    assert (
        post["url"] == "https://gitgud.io/api/v4/projects/group%2Fsub%2Fmy-app/releases"
    )
    body = post["json"]
    assert body["tag_name"] == "v2.1.0"
    assert body["name"] == "App v2.1.0"
    assert body["description"] == "Release notes"
    assert body["ref"] == "c" * 40
    links = body["assets"]["links"]
    assert len(links) == 2
    assert links[0]["direct_asset_path"] == "/App-2.1.0-setup.exe"
    assert links[0]["link_type"] == "package"
    assert links[1]["direct_asset_path"] == "/App-2.1.0.zip"


def test_publish_refuses_draft_explicitly(tmp_path: Path) -> None:
    asset = tmp_path / "App-1.0.0.zip"
    asset.write_bytes(b"zip")
    pub, session = _make_publisher([])
    with pytest.raises(PublishError, match="does not support draft"):
        pub.publish([asset], tag="v1.0.0", title="App v1.0.0", draft=True)
    session.request.assert_not_called()


def test_publish_aborts_before_creating_release_if_package_upload_fails(
    tmp_path: Path,
) -> None:
    asset = tmp_path / "App-1.0.0.zip"
    asset.write_bytes(b"zip")
    pub, session = _make_publisher([_raw_resp(404, {"message": "404 Not Found"})])
    with pytest.raises(PublishError, match="Package Registry"):
        pub.publish([asset], tag="v1.0.0", title="App v1.0.0")
    assert session.request.call_count == 1


def test_publish_maps_409_to_publish_conflict_error(tmp_path: Path) -> None:
    asset = tmp_path / "App-1.0.0.zip"
    asset.write_bytes(b"zip")
    pub, _ = _make_publisher(
        [
            _raw_resp(201, {"message": "201 Created"}),
            _raw_resp(409, {"message": "Release already exists"}),
        ]
    )
    with pytest.raises(PublishConflictError, match="already exists"):
        pub.publish([asset], tag="v1.0.0", title="App v1.0.0")


def test_publish_uses_default_branch_ref_when_creating_missing_tag_without_commit(
    tmp_path: Path,
) -> None:
    asset = tmp_path / "App-1.0.0.zip"
    asset.write_bytes(b"zip")
    pub, session = _make_publisher(
        [
            # preflight captures default_branch="main"
            _raw_resp(200, {"id": 1, "default_branch": "main"}),
            # get_tag_commit observes tag missing
            _raw_resp(404, {"message": "Not Found"}),
            # PUT generic package
            _raw_resp(201, {"message": "201 Created"}),
            # POST release
            _raw_resp(201, {"tag_name": "v1.0.0"}),
        ]
    )
    pub.preflight()
    assert pub.get_tag_commit("v1.0.0") is None
    url = pub.publish([asset], tag="v1.0.0", title="App v1.0.0")
    assert url == "https://gitgud.io/group/sub/my-app/-/releases/v1.0.0"
    post_body = session.request.call_args_list[3].kwargs["json"]
    assert post_body["ref"] == "main"
