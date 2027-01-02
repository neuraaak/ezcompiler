# ///////////////////////////////////////////////////////////////
# TEST_AUTH_CLIENT - Unit tests for provider validation & OAuth
# Project: ezcompiler
# ///////////////////////////////////////////////////////////////

"""Unit tests for _AuthClient (validation, OAuth Device Flow, refresh)."""

# ruff: noqa: S105  # synthetic test token fixtures only

from __future__ import annotations

import json
from typing import Any
from unittest.mock import MagicMock

import pytest

from ezcompiler.adapters import AuthClientFactory
from ezcompiler.shared import ResolvedCredentials
from ezcompiler.shared.exceptions import CredentialValidationError

pytestmark = pytest.mark.unit


def _raw(
    status_code: int = 200,
    *,
    body: dict[str, Any] | bytes = b"{}",
    url: str = "https://example.test",
) -> MagicMock:
    resp = MagicMock()
    resp.status_code = status_code
    resp.headers = {}
    resp.content = json.dumps(body).encode("utf-8") if isinstance(body, dict) else body
    resp.url = url
    return resp


class TestRemoteCredentialValidation:
    """Tests for pre-save remote validation across all 5 providers."""

    def test_should_validate_github_token_and_enrich_login(self) -> None:
        session = MagicMock()
        session.request.return_value = _raw(200, body={"login": "neuraaak"})
        client = AuthClientFactory.create_client(session=session)

        creds = ResolvedCredentials(
            provider="github",
            host="github.com",
            source="keyring",
            auth_method="token",
            secret="ghp_valid",
        )
        validated = client.validate_credentials(creds)
        assert validated.username == "neuraaak"

        session.request.return_value = _raw(401, body={"message": "Bad credentials"})
        with pytest.raises(CredentialValidationError, match="HTTP 401"):
            client.validate_credentials(creds)

    def test_should_validate_gitlab_self_hosted_for_pat_oauth_and_job_token(
        self,
    ) -> None:
        session = MagicMock()
        session.request.return_value = _raw(200, body={"username": "toltegard"})
        client = AuthClientFactory.create_client(session=session)

        for method, expected_header in (
            ("token", "PRIVATE-TOKEN"),
            ("oauth_device", "Authorization"),
            ("job_token", "JOB-TOKEN"),
        ):
            creds = ResolvedCredentials(
                provider="gitlab",
                host="gitgud.io",
                source="keyring",
                auth_method=method,  # type: ignore[arg-type]
                secret="gl_tok",
            )
            validated = client.validate_credentials(creds)
            assert validated.username == "toltegard"
            assert validated.endpoint == "https://gitgud.io"
            call_headers = session.request.call_args.kwargs["headers"]
            assert expected_header in call_headers

    def test_should_validate_bitbucket_api_token_and_access_token(self) -> None:
        session = MagicMock()
        session.request.return_value = _raw(200, body={"username": "toltegard"})
        client = AuthClientFactory.create_client(session=session)

        basic_creds = ResolvedCredentials(
            provider="bitbucket",
            host="bitbucket.org",
            source="keyring",
            auth_method="basic",
            username="dev@example.com",
            secret="bb_api_tok",
        )
        assert (
            client.validate_credentials(
                basic_creds, repo="toltegard/hydrus-media-bridge"
            )
            == basic_creds
        )
        assert session.request.call_count == 2

        bearer_creds = ResolvedCredentials(
            provider="bitbucket",
            host="bitbucket.org",
            source="keyring",
            auth_method="bearer",
            secret="bb_access_tok",
        )
        with pytest.raises(CredentialValidationError, match="--repo"):
            client.validate_credentials(bearer_creds)

        session.request.reset_mock()
        session.request.return_value = _raw(200, body={"slug": "hydrus-media-bridge"})
        assert (
            client.validate_credentials(
                bearer_creds, repo="toltegard/hydrus-media-bridge"
            )
            == bearer_creds
        )
        assert (
            session.request.call_args.kwargs["headers"]["Authorization"]
            == "Bearer bb_access_tok"
        )

    def test_should_validate_r2_with_head_bucket_and_guide_on_list_buckets_403(
        self,
    ) -> None:
        s3 = MagicMock()
        client = AuthClientFactory.create_client(
            boto3_client_factory=lambda *_a, **_kw: s3
        )
        creds = ResolvedCredentials(
            provider="r2",
            host="r2.cloudflarestorage.com",
            source="keyring",
            auth_method="s3_sigv4",
            access_key_id="ak",
            secret="sk",
            endpoint="https://acct.r2.cloudflarestorage.com",
        )

        # Bucket-scoped validation uses HeadBucket.
        assert client.validate_credentials(creds, bucket="repository") == creds
        s3.head_bucket.assert_called_once_with(Bucket="repository")

        # Without bucket, 403 on ListBuckets produces explicit --bucket hint.
        class _ClientError(Exception):
            def __init__(self) -> None:
                super().__init__("AccessDenied")
                self.response = {
                    "Error": {"Code": "AccessDenied"},
                    "ResponseMetadata": {"HTTPStatusCode": 403},
                }

        s3.list_buckets.side_effect = _ClientError()
        with pytest.raises(CredentialValidationError, match="--bucket"):
            client.validate_credentials(creds)

    def test_should_validate_server_health_endpoint(self) -> None:
        session = MagicMock()
        session.request.return_value = _raw(200, body={"status": "ok"})
        client = AuthClientFactory.create_client(session=session)
        creds = ResolvedCredentials(
            provider="server",
            host="uploads.example.com",
            source="keyring",
            auth_method="bearer",
            secret="srv_tok",
            endpoint="https://uploads.example.com",
        )
        assert client.validate_credentials(creds) == creds

        session.request.return_value = _raw(403, body={"message": "forbidden"})
        with pytest.raises(CredentialValidationError, match="HTTP 403"):
            client.validate_credentials(creds)


class TestOAuthDeviceFlowAndRefresh:
    """Tests for GitHub/GitLab OAuth 2.0 Device Flow and token refresh."""

    def test_should_resolve_oauth_client_id_and_reject_unsupported_providers(
        self,
    ) -> None:
        assert (
            AuthClientFactory.resolve_oauth_client_id(
                "github", "explicit_id", env={"EZCOMPILER_GITHUB_CLIENT_ID": "env_id"}
            )
            == "explicit_id"
        )
        assert (
            AuthClientFactory.resolve_oauth_client_id(
                "gitlab", None, env={"EZCOMPILER_GITLAB_CLIENT_ID": "gl_env_id"}
            )
            == "gl_env_id"
        )
        with pytest.raises(CredentialValidationError, match="client_id"):
            AuthClientFactory.resolve_oauth_client_id("github", None, env={})
        with pytest.raises(CredentialValidationError, match="not supported"):
            AuthClientFactory.resolve_oauth_client_id("bitbucket", "cid", env={})

    def test_should_complete_github_device_flow_handling_pending_and_slow_down(
        self,
    ) -> None:
        sleeps: list[float] = []
        now = [0.0]

        def _sleep(sec: float) -> None:
            sleeps.append(sec)
            now[0] += sec

        session = MagicMock()
        session.request.side_effect = [
            # start_device_flow
            _raw(
                200,
                body={
                    "device_code": "dev_secret_1",
                    "user_code": "ABCD-1234",
                    "verification_uri": "https://github.com/login/device",
                    "expires_in": 900,
                    "interval": 5,
                },
            ),
            # poll 1: pending
            _raw(200, body={"error": "authorization_pending"}),
            # poll 2: slow_down
            _raw(200, body={"error": "slow_down", "interval": 10}),
            # poll 3: token granted
            _raw(
                200,
                body={
                    "access_token": "ghu_oauth_token",
                    "refresh_token": "ghr_refresh_token",
                    "expires_in": 28800,
                    "scope": "repo read:user",
                },
            ),
            # validate /user
            _raw(200, body={"login": "neuraaak"}),
        ]
        client = AuthClientFactory.create_client(
            session=session,
            sleep_fn=_sleep,
            monotonic_fn=lambda: now[0],
        )

        prompt = client.start_device_flow("github", host="github.com", client_id="cid")
        assert prompt.user_code == "ABCD-1234"
        assert "dev_secret_1" not in repr(prompt)

        creds = client.poll_device_flow(prompt, account="work")
        assert creds.auth_method == "oauth_device"
        assert creds.secret == "ghu_oauth_token"
        assert creds.refresh_token == "ghr_refresh_token"
        assert creds.username == "neuraaak"
        assert creds.account == "work"
        assert creds.client_id == "cid"
        assert creds.expires_at != ""
        assert sleeps == [5.0, 5.0, 10.0]

    def test_should_handle_gitlab_device_flow_and_terminal_errors(self) -> None:
        session = MagicMock()
        session.request.side_effect = [
            _raw(
                200,
                body={
                    "device_code": "gl_dev",
                    "user_code": "GL-9999",
                    "verification_uri": "https://gitgud.io/oauth/device",
                    "verification_uri_complete": "https://gitgud.io/oauth/device?user_code=GL-9999",
                    "expires_in": 300,
                    "interval": 2,
                },
            ),
            _raw(400, body={"error": "access_denied"}),
        ]
        client = AuthClientFactory.create_client(
            session=session,
            sleep_fn=lambda _s: None,
            monotonic_fn=lambda: 0.0,
        )
        prompt = client.start_device_flow("gitlab", host="gitgud.io", client_id="gl_id")
        assert prompt.host == "gitgud.io"
        with pytest.raises(CredentialValidationError, match="denied"):
            client.poll_device_flow(prompt)

        # Expired token response.
        session.request.side_effect = [_raw(400, body={"error": "expired_token"})]
        with pytest.raises(CredentialValidationError, match="expired"):
            client.poll_device_flow(prompt)

    def test_should_refresh_oauth_token_and_reject_non_refreshable_creds(self) -> None:
        session = MagicMock()
        session.request.side_effect = [
            _raw(
                200,
                body={
                    "access_token": "gl_new_token",
                    "refresh_token": "gl_rotated_refresh",
                    "expires_in": 7200,
                },
            ),
            _raw(200, body={"username": "toltegard"}),
        ]
        client = AuthClientFactory.create_client(session=session)
        existing = ResolvedCredentials(
            provider="gitlab",
            host="gitgud.io",
            source="keyring",
            auth_method="oauth_device",
            secret="gl_old_token",
            refresh_token="gl_old_refresh",
            client_id="gl_cid",
        )
        refreshed = client.refresh_oauth_token(existing)
        assert refreshed.secret == "gl_new_token"
        assert refreshed.refresh_token == "gl_rotated_refresh"
        assert refreshed.username == "toltegard"

        no_refresh = ResolvedCredentials(
            provider="github",
            host="github.com",
            source="keyring",
            auth_method="token",
            secret="ghp_pat",
        )
        with pytest.raises(CredentialValidationError, match="refresh token"):
            client.refresh_oauth_token(no_refresh)
