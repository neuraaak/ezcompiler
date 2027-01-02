# ///////////////////////////////////////////////////////////////
# TEST_BITBUCKET_PUBLISHER - Unit tests for REST BitbucketPublisher
# Project: ezcompiler
# ///////////////////////////////////////////////////////////////

"""Unit tests for BitbucketPublisher Downloads REST 2.0 protocol and security."""

# ruff: noqa: S105  # synthetic test token fixtures only

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from ezcompiler._types import PublisherPort
from ezcompiler.adapters import HttpClientFactory, PublisherFactory
from ezcompiler.adapters._bitbucket_publisher import (
    BITBUCKET_MAX_FILE_BYTES,
    manifest_filename,
)
from ezcompiler.shared import ResolvedCredentials
from ezcompiler.shared.exceptions import (
    PublishAuthError,
    PublishConflictError,
    PublishError,
)

pytestmark = pytest.mark.unit

_SYNTHETIC_TOKEN = "ATBB_SyntheticBitbucketTokenForUnitTestsOnly123456"
_SYNTHETIC_EMAIL = "dev@example.test"


def _raw_resp(
    status_code: int = 200,
    payload: Any = None,
    *,
    headers: dict[str, str] | None = None,
    url: str = "https://api.bitbucket.org/2.0/test",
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
    repo: str = "toltegard/hydrus-media-bridge",
    project_name: str = "Hydrus-Media-Bridge",
    version: str = "2.9.1",
    auth_method: str = "basic",
    email: str = _SYNTHETIC_EMAIL,
    token: str = _SYNTHETIC_TOKEN,
    redirect_session: MagicMock | None = None,
) -> tuple[Any, MagicMock]:
    session = MagicMock()
    session.request.side_effect = responses
    http_client = HttpClientFactory.create_client(
        allowed_hosts=("api.bitbucket.org",),
        secrets=(token,),
        session=session,
        max_retries=0,
    )
    creds = ResolvedCredentials(
        provider="bitbucket",
        host="bitbucket.org",
        source="env",
        auth_method=auth_method,  # type: ignore[arg-type]
        username=email if auth_method == "basic" else "",
        secret=token,
    )
    cfg: dict[str, Any] = {
        "repo": repo,
        "project_name": project_name,
        "version": version,
        "credentials": creds,
        "http_client": http_client,
    }
    if redirect_session is not None:
        cfg["redirect_session"] = redirect_session
    pub = PublisherFactory.create_publisher("bitbucket", cfg)
    return pub, session


def _extract_uploaded_json(multipart_bytes: bytes) -> tuple[str, dict[str, Any]]:
    """Extract filename and parsed JSON payload from a multipart POST body."""
    text = multipart_bytes.decode("utf-8")
    # Locate filename="..." and JSON body after \r\n\r\n
    marker = 'filename="'
    start = text.index(marker) + len(marker)
    end = text.index('"', start)
    filename = text[start:end]
    body_start = text.index("\r\n\r\n") + 4
    body_end = text.rindex("\r\n--")
    return filename, json.loads(text[body_start:body_end])


def test_bitbucket_publisher_satisfies_port_and_name() -> None:
    pub = PublisherFactory.create_publisher("bitbucket", {"repo": "ws/repo"})
    assert isinstance(pub, PublisherPort)
    assert pub.get_publisher_name() == "Bitbucket Cloud Downloads"
    assert manifest_filename("v2.9.1") == "release-v2.9.1.json"


# ------------------------------------------------
# preflight() & auth modes
# ------------------------------------------------


def test_preflight_uses_basic_auth_for_atlassian_api_token() -> None:
    pub, session = _make_publisher(
        [
            _raw_resp(
                200, {"slug": "hydrus-media-bridge", "mainbranch": {"name": "main"}}
            )
        ],
        auth_method="basic",
    )
    pub.preflight()
    call = session.request.call_args.kwargs
    assert (
        call["url"]
        == "https://api.bitbucket.org/2.0/repositories/toltegard/hydrus-media-bridge"
    )
    assert call["auth"] == (_SYNTHETIC_EMAIL, _SYNTHETIC_TOKEN)
    assert "Authorization" not in call["headers"]
    assert call["allow_redirects"] is False


def test_preflight_uses_bearer_auth_for_access_token() -> None:
    pub, session = _make_publisher(
        [_raw_resp(200, {"slug": "hydrus-media-bridge"})],
        auth_method="bearer",
    )
    pub.preflight()
    call = session.request.call_args.kwargs
    assert call["auth"] is None
    assert call["headers"]["Authorization"] == f"Bearer {_SYNTHETIC_TOKEN}"


def test_preflight_errors_and_secret_redaction() -> None:
    pub_401, _ = _make_publisher(
        [_raw_resp(401, {"error": {"message": "Invalid credentials"}})]
    )
    with pytest.raises(PublishAuthError, match="App Passwords were retired"):
        pub_401.preflight()

    pub_403, _ = _make_publisher(
        [_raw_resp(403, {"error": {"message": f"Denied {_SYNTHETIC_TOKEN}"}})]
    )
    with pytest.raises(PublishAuthError) as exc_info:
        pub_403.preflight()
    assert _SYNTHETIC_TOKEN not in str(exc_info.value)

    pub_404, _ = _make_publisher([_raw_resp(404, {"error": {"message": "Not found"}})])
    with pytest.raises(PublishError, match="was not found"):
        pub_404.preflight()


# ------------------------------------------------
# exists() with pagination, get_tag_commit(), commit_exists()
# ------------------------------------------------


def test_exists_follows_bitbucket_pagination_and_checks_manifest() -> None:
    pub, session = _make_publisher(
        [
            # preflight auto-run since unverified
            _raw_resp(200, {"slug": "hydrus-media-bridge"}),
            # page 1 of downloads
            _raw_resp(
                200,
                {
                    "values": [{"name": "other.zip", "size": 10}],
                    "next": "https://api.bitbucket.org/2.0/repositories/toltegard/hydrus-media-bridge/downloads?page=2",
                },
            ),
            # page 2 of downloads contains manifest
            _raw_resp(
                200,
                {"values": [{"name": "release-v2.9.1.json", "size": 400}]},
            ),
        ]
    )
    assert pub.exists("v2.9.1") is True
    assert session.request.call_count == 3


def test_get_tag_commit_and_commit_exists() -> None:
    sha = "b" * 40
    pub, _ = _make_publisher(
        [
            _raw_resp(200, {"name": "v2.9.1", "target": {"hash": sha}}),
            _raw_resp(404, {"error": {"message": "Not found"}}),
            _raw_resp(200, {"hash": sha}),
            _raw_resp(404, {"error": {"message": "Not found"}}),
        ]
    )
    assert pub.get_tag_commit("v2.9.1") == sha
    assert pub.get_tag_commit("v9.9.9") is None
    assert pub.commit_exists(sha) is True
    assert pub.commit_exists("c" * 40) is False


# ------------------------------------------------
# publish(): atomic upload order, manifests, latest.json & 302 safety
# ------------------------------------------------


def test_publish_uploads_binaries_then_version_manifest_then_latest(
    tmp_path: Path,
) -> None:
    exe = tmp_path / "Hydrus-Media-Bridge-2.9.1-setup.exe"
    zip_file = tmp_path / "Hydrus-Media-Bridge-2.9.1.zip"
    exe.write_bytes(b"installer-binary")
    zip_file.write_bytes(b"portable-zip")
    sha = "a" * 40

    uploaded_bodies: list[bytes] = []

    def _side_effect(**kwargs: Any) -> MagicMock:
        method = kwargs["method"]
        url = kwargs["url"]
        if method == "GET" and url.endswith("/downloads"):
            return _raw_resp(200, {"values": []})
        if method == "GET" and "/refs/tags/v2.9.1" in url:
            return _raw_resp(200, {"name": "v2.9.1", "target": {"hash": sha}})
        if method == "POST" and url.endswith("/downloads"):
            uploaded_bodies.append(kwargs["data"].read())
            return _raw_resp(201)
        raise AssertionError(f"Unexpected call: {method} {url}")

    session = MagicMock()
    session.request.side_effect = _side_effect
    http_client = HttpClientFactory.create_client(
        allowed_hosts=("api.bitbucket.org",),
        secrets=(_SYNTHETIC_TOKEN,),
        session=session,
        max_retries=0,
    )
    creds = ResolvedCredentials(
        provider="bitbucket",
        host="bitbucket.org",
        source="env",
        auth_method="bearer",
        secret=_SYNTHETIC_TOKEN,
    )
    pub = PublisherFactory.create_publisher(
        "bitbucket",
        {
            "repo": "toltegard/hydrus-media-bridge",
            "project_name": "Hydrus-Media-Bridge",
            "version": "2.9.1",
            "credentials": creds,
            "http_client": http_client,
        },
    )

    url = pub.publish(
        [exe, zip_file],
        tag="v2.9.1",
        title="Hydrus-Media-Bridge v2.9.1",
        notes="Changelog body",
    )

    assert url == "https://bitbucket.org/toltegard/hydrus-media-bridge/downloads/"
    # Order: 1) exe, 2) zip, 3) release-v2.9.1.json, 4) latest.json
    assert len(uploaded_bodies) == 4
    assert b'filename="Hydrus-Media-Bridge-2.9.1-setup.exe"' in uploaded_bodies[0]
    assert b'filename="Hydrus-Media-Bridge-2.9.1.zip"' in uploaded_bodies[1]

    rel_name, rel_doc = _extract_uploaded_json(uploaded_bodies[2])
    assert rel_name == "release-v2.9.1.json"
    assert rel_doc["schema_version"] == 1
    assert rel_doc["project"] == "Hydrus-Media-Bridge"
    assert rel_doc["version"] == "2.9.1"
    assert rel_doc["tag"] == "v2.9.1"
    assert rel_doc["commit"] == sha
    assert rel_doc["prerelease"] is False
    assert (
        rel_doc["assets"][0]["sha256"]
        == hashlib.sha256(b"installer-binary").hexdigest()
    )
    assert rel_doc["assets"][1]["sha256"] == hashlib.sha256(b"portable-zip").hexdigest()

    latest_name, latest_doc = _extract_uploaded_json(uploaded_bodies[3])
    assert latest_name == "latest.json"
    assert latest_doc["version"] == "2.9.1"
    assert latest_doc["manifest"] == "release-v2.9.1.json"
    assert latest_doc["commit"] == sha


def test_publish_skips_latest_json_for_prerelease_or_draft(tmp_path: Path) -> None:
    asset = tmp_path / "App-3.0.0rc1.zip"
    asset.write_bytes(b"rc1")
    sha = "d" * 40
    pub, session = _make_publisher(
        [
            _raw_resp(200, {"values": []}),
            _raw_resp(200, {"name": "v3.0.0rc1", "target": {"hash": sha}}),
            _raw_resp(201),  # binary
            _raw_resp(201),  # release-v3.0.0rc1.json
        ],
        version="3.0.0rc1",
    )
    pub.publish([asset], tag="v3.0.0rc1", title="RC1", prerelease=True)
    # Only 2 POSTs (binary + version manifest), no latest.json!
    post_calls = [
        c for c in session.request.call_args_list if c.kwargs["method"] == "POST"
    ]
    assert len(post_calls) == 2


def test_publish_does_not_downgrade_latest_json_and_strips_auth_on_s3_redirect(
    tmp_path: Path,
) -> None:
    asset = tmp_path / "App-2.8.0.zip"
    asset.write_bytes(b"old-patch")
    sha = "e" * 40

    s3_session = MagicMock()
    s3_session.request.return_value = _raw_resp(
        200,
        {"schema_version": 1, "version": "2.9.1", "tag": "v2.9.1"},
        url="https://bbuseruploads.s3.amazonaws.com/latest.json",
    )

    pub, api_session = _make_publisher(
        [
            # Existing downloads already has latest.json
            _raw_resp(200, {"values": [{"name": "latest.json", "size": 200}]}),
            # Existing tag
            _raw_resp(200, {"name": "v2.8.0", "target": {"hash": sha}}),
            # Binary upload
            _raw_resp(201),
            # release-v2.8.0.json upload
            _raw_resp(201),
            # GET /downloads/latest.json -> 302 redirect to S3
            _raw_resp(
                302,
                headers={
                    "Location": "https://bbuseruploads.s3.amazonaws.com/signed/latest.json"
                },
            ),
        ],
        version="2.8.0",
        auth_method="bearer",
        redirect_session=s3_session,
    )

    pub.publish([asset], tag="v2.8.0", title="Backport 2.8.0")

    # Verify S3 redirect fetch carried ZERO auth credentials!
    s3_call = s3_session.request.call_args.kwargs
    assert s3_call["url"] == "https://bbuseruploads.s3.amazonaws.com/signed/latest.json"
    assert s3_call["auth"] is None
    assert "Authorization" not in s3_call["headers"]

    # Verify latest.json was NOT overwritten (only 2 POSTs: binary + release-v2.8.0.json)
    post_calls = [
        c for c in api_session.request.call_args_list if c.kwargs["method"] == "POST"
    ]
    assert len(post_calls) == 2


def test_publish_refuses_existing_manifest_or_incomplete_files_without_resume(
    tmp_path: Path,
) -> None:
    asset = tmp_path / "App-2.9.1.zip"
    asset.write_bytes(b"zip")

    # Existing version manifest -> conflict
    pub_exists, _ = _make_publisher(
        [_raw_resp(200, {"values": [{"name": "release-v2.9.1.json", "size": 300}]})]
    )
    with pytest.raises(PublishConflictError, match="release-v2.9.1.json"):
        pub_exists.publish([asset], tag="v2.9.1", title="T")

    # Existing binary without manifest & resume=False -> incomplete conflict
    pub_partial, _ = _make_publisher(
        [_raw_resp(200, {"values": [{"name": asset.name, "size": 3}]})]
    )
    with pytest.raises(PublishConflictError, match="--resume"):
        pub_partial.publish([asset], tag="v2.9.1", title="T", resume=False)


def test_publish_resume_skips_matching_asset_and_replaces_mismatched_asset(
    tmp_path: Path,
) -> None:
    exe = tmp_path / "App-2.9.1-setup.exe"
    zip_file = tmp_path / "App-2.9.1.zip"
    exe.write_bytes(b"12345")
    zip_file.write_bytes(b"abcdef")
    sha = "f" * 40

    pub, session = _make_publisher(
        [
            # Downloads: exe has matching size (5), zip has truncated size (2)
            _raw_resp(
                200,
                {
                    "values": [
                        {"name": exe.name, "size": 5},
                        {"name": zip_file.name, "size": 2},
                    ]
                },
            ),
            # DELETE mismatched zip
            _raw_resp(204),
            # GET tag commit
            _raw_resp(200, {"name": "v2.9.1", "target": {"hash": sha}}),
            # POST zip (exe skipped!)
            _raw_resp(201),
            # POST release-v2.9.1.json
            _raw_resp(201),
            # POST latest.json
            _raw_resp(201),
        ]
    )

    pub.publish([exe, zip_file], tag="v2.9.1", title="T", resume=True)
    methods = [c.kwargs["method"] for c in session.request.call_args_list]
    assert methods == ["GET", "DELETE", "GET", "POST", "POST", "POST"]
    assert (
        session.request.call_args_list[1]
        .kwargs["url"]
        .endswith(f"/downloads/{zip_file.name}")
    )


def test_publish_creates_remote_tag_when_absent(tmp_path: Path) -> None:
    asset = tmp_path / "App-2.9.1.zip"
    asset.write_bytes(b"zip")
    sha = "1" * 40
    pub, session = _make_publisher(
        [
            _raw_resp(200, {"values": []}),  # downloads
            _raw_resp(404),  # tag absent
            _raw_resp(
                201, {"name": "v2.9.1", "target": {"hash": sha}}
            ),  # POST /refs/tags
            _raw_resp(201),  # binary
            _raw_resp(201),  # manifest
            _raw_resp(201),  # latest.json
        ]
    )
    pub.publish([asset], tag="v2.9.1", title="T", target_commit=sha)
    tag_post = session.request.call_args_list[2].kwargs
    assert tag_post["method"] == "POST"
    assert tag_post["url"].endswith("/refs/tags")
    assert tag_post["json"] == {"name": "v2.9.1", "target": {"hash": sha}}


def test_publish_rejects_asset_exceeding_1gb_limit(tmp_path: Path) -> None:
    big = tmp_path / "huge.exe"
    big.write_bytes(b"x")
    pub, session = _make_publisher([])

    fake_stat = MagicMock()
    fake_stat.st_mode = 0o100644
    fake_stat.st_size = BITBUCKET_MAX_FILE_BYTES + 1
    with (
        patch.object(Path, "stat", return_value=fake_stat),
        pytest.raises(PublishError, match="1 GB"),
    ):
        pub.publish([big], tag="v1.0.0", title="T")
    session.request.assert_not_called()
