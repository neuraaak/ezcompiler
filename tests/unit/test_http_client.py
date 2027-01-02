# ///////////////////////////////////////////////////////////////
# TEST_HTTP_CLIENT - Unit tests for hardened _HttpClient
# Project: ezcompiler
# ///////////////////////////////////////////////////////////////

"""Unit tests for _HttpClient security invariants, retries, and redaction."""

# ruff: noqa: S105  # synthetic test token fixtures only

from __future__ import annotations

import json
from typing import Any
from unittest.mock import MagicMock

import pytest
import requests

from ezcompiler.adapters import HttpClientFactory
from ezcompiler.shared.exceptions import (
    HttpHostError,
    HttpRedirectError,
    HttpRequestError,
)

pytestmark = pytest.mark.unit


def _fake_raw_response(
    status_code: int = 200,
    *,
    body: bytes | dict[str, Any] = b"{}",
    headers: dict[str, str] | None = None,
    url: str = "https://api.github.com/user",
) -> MagicMock:
    raw = MagicMock()
    raw.status_code = status_code
    raw.headers = headers or {}
    raw.content = json.dumps(body).encode("utf-8") if isinstance(body, dict) else body
    raw.url = url
    return raw


class TestHttpClientSecurity:
    """Tests for host allowlist, HTTPS enforcement, redirects, and redaction."""

    def test_should_reject_empty_allowlist(self) -> None:
        with pytest.raises(HttpHostError, match="at least one"):
            HttpClientFactory.create_client([])

    @pytest.mark.parametrize(
        "bad_url",
        [
            "http://api.github.com/user",
            "https://evil.example.com/user",
            "https://user:pass@api.github.com/user",
            "https:///no-host",
        ],
    )
    def test_should_block_untrusted_host_or_insecure_url(self, bad_url: str) -> None:
        session = MagicMock()
        client = HttpClientFactory.create_client(("api.github.com",), session=session)
        with pytest.raises(HttpHostError):
            client.request("GET", bad_url)
        session.request.assert_not_called()

    def test_should_block_unexpected_redirects_on_authenticated_calls(self) -> None:
        session = MagicMock()
        session.request.return_value = _fake_raw_response(
            302, headers={"Location": "https://attacker.example/steal"}
        )
        client = HttpClientFactory.create_client(("api.github.com",), session=session)
        with pytest.raises(HttpRedirectError, match="never forwarded across redirects"):
            client.request("GET", "https://api.github.com/user")

        # Explicitly allowing redirect status returns the 302 without following.
        resp = client.request(
            "GET", "https://api.github.com/user", allow_redirect_status=True
        )
        assert resp.status_code == 302
        assert resp.header("location") == "https://attacker.example/steal"

    def test_should_redact_secrets_in_errors_and_safe_error_summary(self) -> None:
        secret = "ghp_SUPER_SECRET_999"
        session = MagicMock()
        session.request.side_effect = requests.ConnectionError(
            f"failed with token {secret}"
        )
        client = HttpClientFactory.create_client(
            ("api.github.com",),
            secrets=(secret,),
            max_retries=0,
            session=session,
        )
        with pytest.raises(HttpRequestError) as exc_info:
            client.request("GET", "https://api.github.com/user")
        assert secret not in str(exc_info.value)
        assert "***" in str(exc_info.value)

        # Safe error summary extracts JSON message and ignores raw HTML.
        session.request.side_effect = None
        session.request.return_value = _fake_raw_response(
            401, body={"message": f"Bad credentials {secret}"}
        )
        resp = client.request("GET", "https://api.github.com/user")
        summary = resp.safe_error_summary((secret,))
        assert "HTTP 401" in summary
        assert secret not in summary
        assert "***" in summary

        session.request.return_value = _fake_raw_response(
            500, body=f"<html>echo {secret}</html>".encode()
        )
        html_resp = client.request("GET", "https://api.github.com/user")
        assert html_resp.safe_error_summary((secret,)) == "HTTP 500"
        with pytest.raises(HttpRequestError, match="Expected JSON"):
            html_resp.json()


class TestHttpClientRetries:
    """Tests for safe idempotent retries and Retry-After handling."""

    def test_should_retry_idempotent_get_on_429_and_connection_error(self) -> None:
        sleeps: list[float] = []
        session = MagicMock()
        session.request.side_effect = [
            requests.ConnectionError("transient"),
            _fake_raw_response(429, headers={"Retry-After": "120"}),
            _fake_raw_response(200, body={"login": "octocat"}),
        ]
        client = HttpClientFactory.create_client(
            ("api.github.com",),
            max_retries=3,
            session=session,
            sleep_fn=sleeps.append,
        )
        resp = client.request("GET", "https://api.github.com/user")
        assert resp.ok is True
        assert resp.json() == {"login": "octocat"}
        # Retry-After=120 is capped at 60s.
        assert sleeps == [1.0, 60.0]

    def test_should_not_retry_non_idempotent_post_by_default(self) -> None:
        sleeps: list[float] = []
        session = MagicMock()
        session.request.return_value = _fake_raw_response(503, body={"message": "busy"})
        client = HttpClientFactory.create_client(
            ("api.github.com",),
            max_retries=3,
            session=session,
            sleep_fn=sleeps.append,
        )
        resp = client.request("POST", "https://api.github.com/repos/o/r/releases")
        assert resp.status_code == 503
        assert session.request.call_count == 1
        assert sleeps == []


class TestHttpClientStreamingAndPagination:
    """Tests for disk-streamed uploads, multipart bodies, and Link pagination."""

    def test_upload_file_streams_with_exact_length_and_rewinds_on_put_retry(
        self, tmp_path
    ) -> None:
        payload_file = tmp_path / "pkg.bin"
        payload_file.write_bytes(b"hello-stream")

        captured_bodies: list[bytes] = []

        def _fake_req(**kwargs: Any) -> MagicMock:
            captured_bodies.append(kwargs["data"].read())
            if len(captured_bodies) == 1:
                return _fake_raw_response(503, body={"message": "retry"})
            return _fake_raw_response(201, body={"ok": True})

        session = MagicMock()
        session.request.side_effect = _fake_req
        client = HttpClientFactory.create_client(
            ("gitlab.com",), session=session, max_retries=2, sleep_fn=lambda _: None
        )

        resp = client.upload_file(
            "PUT", "https://gitlab.com/api/v4/pkg/pkg.bin", payload_file
        )
        assert resp.status_code == 201
        assert captured_bodies == [b"hello-stream", b"hello-stream"]
        assert session.request.call_args.kwargs["headers"]["Content-Length"] == str(
            len(b"hello-stream")
        )

    def test_upload_multipart_file_streams_body_and_sets_boundary(
        self, tmp_path
    ) -> None:
        payload_file = tmp_path / "App-1.0.0.zip"
        payload_file.write_bytes(b"ZIPDATA")

        captured: dict[str, Any] = {}

        def _fake_req(**kwargs: Any) -> MagicMock:
            body_obj = kwargs["data"]
            captured["len"] = len(body_obj)
            captured["bytes"] = body_obj.read()
            captured["headers"] = kwargs["headers"]
            return _fake_raw_response(201)

        session = MagicMock()
        session.request.side_effect = _fake_req
        client = HttpClientFactory.create_client(
            ("api.bitbucket.org",), session=session
        )

        resp = client.upload_multipart_file(
            "https://api.bitbucket.org/2.0/repositories/w/r/downloads",
            payload_file,
            field_name="files",
            extra_fields={"note": "v1"},
        )
        assert resp.status_code == 201
        assert len(captured["bytes"]) == captured["len"]
        assert captured["headers"]["Content-Length"] == str(captured["len"])
        assert captured["headers"]["Content-Type"].startswith(
            "multipart/form-data; boundary="
        )
        assert b'name="files"; filename="App-1.0.0.zip"' in captured["bytes"]
        assert b"ZIPDATA" in captured["bytes"]

    def test_iter_link_pages_follows_next_and_blocks_untrusted_host(self) -> None:
        session = MagicMock()
        session.request.side_effect = [
            _fake_raw_response(
                200,
                body=json.dumps([{"id": 1}]).encode(),
                headers={
                    "Link": '<https://api.github.com/items?page=2>; rel="next", <https://api.github.com/items?page=2>; rel="last"'
                },
            ),
            _fake_raw_response(200, body=json.dumps([{"id": 2}]).encode()),
        ]
        client = HttpClientFactory.create_client(("api.github.com",), session=session)

        pages = list(client.iter_link_pages("https://api.github.com/items"))
        assert [p.json() for p in pages] == [[{"id": 1}], [{"id": 2}]]

        # Untrusted host in Link header must be blocked!
        session_evil = MagicMock()
        session_evil.request.side_effect = [
            _fake_raw_response(
                200,
                body=json.dumps([{"id": 1}]).encode(),
                headers={"Link": '<https://evil.example/items?page=2>; rel="next"'},
            )
        ]
        client_evil = HttpClientFactory.create_client(
            ("api.github.com",), session=session_evil
        )
        it = client_evil.iter_link_pages("https://api.github.com/items")
        assert next(it).json() == [{"id": 1}]
        with pytest.raises(HttpHostError, match="untrusted host"):
            next(it)
