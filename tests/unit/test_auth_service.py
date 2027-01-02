# ///////////////////////////////////////////////////////////////
# TEST_AUTH_SERVICE - Unit tests for AuthService credential resolution
# Project: ezcompiler
# ///////////////////////////////////////////////////////////////

"""Unit tests for AuthService: env priority, anti-mix, keyring, isolation."""

# ruff: noqa: S105  # synthetic test token fixtures only

from __future__ import annotations

import logging
from pathlib import Path

import pytest

from ezcompiler.services import AuthService
from ezcompiler.shared import BackendHealth, ResolvedCredentials
from ezcompiler.shared.exceptions import AuthError, CredentialValidationError

pytestmark = pytest.mark.unit


class _MemoryCredentialStore:
    """In-memory CredentialStorePort test double (never touches OS keyring)."""

    def __init__(self, *, available: bool = True) -> None:
        self.secrets: dict[tuple[str, str], str] = {}
        self.available = available

    def check_backend(self) -> BackendHealth:
        return BackendHealth(
            backend_name="memory.TrustedStore",
            trusted=self.available,
            available=self.available,
        )

    def get_secret(self, service: str, account: str) -> str | None:
        return self.secrets.get((service, account))

    def set_secret(self, service: str, account: str, secret: str) -> None:
        self.secrets[(service, account)] = secret

    def delete_secret(self, service: str, account: str) -> bool:
        return self.secrets.pop((service, account), None) is not None

    def get_store_name(self) -> str:
        return "memory.TrustedStore"


class TestHostAndEnvironmentHelpers:
    """Tests for host normalization, R2 endpoints, and CI/keyring flags."""

    def test_should_normalize_hosts_and_gitlab_url_env(self) -> None:
        assert AuthService.normalize_host("github") == "github.com"
        assert AuthService.normalize_host("bitbucket") == "bitbucket.org"
        assert AuthService.normalize_host("gitlab", env={}) == "gitlab.com"
        assert (
            AuthService.normalize_host(
                "gitlab", env={"GITLAB_URL": "https://GitGud.io/"}
            )
            == "gitgud.io"
        )
        assert (
            AuthService.normalize_host("gitlab", "https://gitlab.internal:8443/")
            == "gitlab.internal:8443"
        )
        assert AuthService.normalize_host("server") == "default"
        assert (
            AuthService.normalize_host("server", "http://localhost:8080")
            == "localhost:8080"
        )

    @pytest.mark.parametrize(
        "bad_host",
        [
            "http://gitgud.io",
            "https://user:pass@gitgud.io",
            "https://gitgud.io/some/path",
            "https://gitgud.io?q=1",
            "https://gitgud.io#frag",
            "bad host.com",
            "bad..host.com",
            "ftp://gitgud.io",
        ],
    )
    def test_should_reject_unsafe_or_malformed_host(self, bad_host: str) -> None:
        with pytest.raises(CredentialValidationError):
            AuthService.normalize_host("gitlab", bad_host)

    def test_should_reject_unknown_provider(self) -> None:
        with pytest.raises(CredentialValidationError, match="Unsupported"):
            AuthService.normalize_host("gitea")

    def test_should_normalize_r2_endpoint_from_url_or_account_id(self) -> None:
        url, host = AuthService.normalize_r2_endpoint(account_id="AbCd1234Ef")
        assert url == "https://abcd1234ef.r2.cloudflarestorage.com"
        assert host == "abcd1234ef.r2.cloudflarestorage.com"

        url2, host2 = AuthService.normalize_r2_endpoint(
            endpoint="https://acct.eu.r2.cloudflarestorage.com/"
        )
        assert url2 == "https://acct.eu.r2.cloudflarestorage.com"
        assert host2 == "acct.eu.r2.cloudflarestorage.com"

        with pytest.raises(CredentialValidationError):
            AuthService.normalize_r2_endpoint(account_id="../evil")
        with pytest.raises(CredentialValidationError):
            AuthService.normalize_r2_endpoint(endpoint="http://insecure.r2.local")

    def test_should_detect_ci_and_no_keyring_flags(self) -> None:
        assert AuthService.is_ci_environment({}) is False
        assert AuthService.is_ci_environment({"CI": "false"}) is False
        assert AuthService.is_ci_environment({"CI": "true"}) is True
        assert AuthService.is_ci_environment({"GITHUB_ACTIONS": "true"}) is True
        assert AuthService.is_ci_environment({"GITLAB_CI": "1"}) is True
        assert AuthService.is_keyring_disabled({}) is False
        assert AuthService.is_keyring_disabled({"EZCOMPILER_NO_KEYRING": "1"}) is True
        assert (
            AuthService.is_keyring_disabled({"EZCOMPILER_NO_KEYRING": "true"}) is True
        )

    def test_should_redact_secrets_from_arbitrary_text(self) -> None:
        cleaned = AuthService.redact_text(
            "Header Bearer tok_12345 failed for key AKIA_999",
            ("tok_12345", "AKIA_999", ""),
        )
        assert cleaned == "Header Bearer *** failed for key ***"


class TestCredentialResolution:
    """Tests for strict env -> keyring -> error credential resolution."""

    def test_should_prefer_github_token_over_gh_token_and_keyring(
        self, tmp_path: Path
    ) -> None:
        store = _MemoryCredentialStore()
        idx = tmp_path / "auth-index.json"
        AuthService.store_credentials(
            ResolvedCredentials(
                provider="github",
                host="github.com",
                source="keyring",
                auth_method="token",
                secret="keyring_gh_tok",
            ),
            store=store,
            index_path=idx,
        )

        from_primary = AuthService.resolve_credentials(
            "github",
            env={"GITHUB_TOKEN": "env_primary", "GH_TOKEN": "env_fallback"},
            store=store,
            index_path=idx,
        )
        assert from_primary.source == "env"
        assert from_primary.secret == "env_primary"

        from_fallback = AuthService.resolve_credentials(
            "github",
            env={"GH_TOKEN": "env_fallback"},
            store=store,
            index_path=idx,
        )
        assert from_fallback.source == "env"
        assert from_fallback.secret == "env_fallback"

        from_keyring = AuthService.resolve_credentials(
            "github",
            env={},
            store=store,
            index_path=idx,
        )
        assert from_keyring.source == "keyring"
        assert from_keyring.secret == "keyring_gh_tok"

    def test_should_resolve_gitlab_env_and_fallback_when_only_gitlab_url_is_set(
        self, tmp_path: Path
    ) -> None:
        store = _MemoryCredentialStore()
        idx = tmp_path / "auth-index.json"
        AuthService.store_credentials(
            ResolvedCredentials(
                provider="gitlab",
                host="gitgud.io",
                source="keyring",
                auth_method="token",
                secret="gitgud_secret",
            ),
            store=store,
            index_path=idx,
        )

        # GITLAB_URL is public config, not a partial secret: resolves gitgud.io keyring.
        creds = AuthService.resolve_credentials(
            "gitlab",
            env={"GITLAB_URL": "https://gitgud.io"},
            store=store,
            index_path=idx,
        )
        assert creds.source == "keyring"
        assert creds.host == "gitgud.io"
        assert creds.secret == "gitgud_secret"

        # CI_JOB_TOKEN works when GITLAB_TOKEN is unset.
        ci_creds = AuthService.resolve_credentials(
            "gitlab",
            env={"CI_JOB_TOKEN": "ci_job_secret", "GITLAB_URL": "https://gitgud.io"},
            store=store,
            index_path=idx,
        )
        assert ci_creds.source == "env"
        assert ci_creds.auth_method == "job_token"
        assert ci_creds.secret == "ci_job_secret"

        # GITLAB_TOKEN takes priority over CI_JOB_TOKEN.
        pat_creds = AuthService.resolve_credentials(
            "gitlab",
            env={"GITLAB_TOKEN": "glpat_tok", "CI_JOB_TOKEN": "ci_job_secret"},
            store=store,
            index_path=idx,
        )
        assert pat_creds.auth_method == "token"
        assert pat_creds.secret == "glpat_tok"

    def test_should_reject_partial_or_conflicting_bitbucket_env_without_keyring_fallback(
        self, tmp_path: Path
    ) -> None:
        store = _MemoryCredentialStore()
        idx = tmp_path / "auth-index.json"
        AuthService.store_credentials(
            ResolvedCredentials(
                provider="bitbucket",
                host="bitbucket.org",
                source="keyring",
                auth_method="basic",
                username="stored@example.com",
                secret="stored_bb_token",
            ),
            store=store,
            index_path=idx,
        )

        # Partial Basic env must NEVER fall back to keyring.
        with pytest.raises(CredentialValidationError, match="BITBUCKET_API_TOKEN"):
            AuthService.resolve_credentials(
                "bitbucket",
                env={"BITBUCKET_EMAIL": "me@example.com"},
                store=store,
                index_path=idx,
            )
        with pytest.raises(CredentialValidationError, match="BITBUCKET_EMAIL"):
            AuthService.resolve_credentials(
                "bitbucket",
                env={"BITBUCKET_API_TOKEN": "partial_tok"},
                store=store,
                index_path=idx,
            )

        # Conflicting Bearer + Basic must fail loudly.
        with pytest.raises(CredentialValidationError, match="Conflicting"):
            AuthService.resolve_credentials(
                "bitbucket",
                env={
                    "BITBUCKET_ACCESS_TOKEN": "bearer_tok",
                    "BITBUCKET_EMAIL": "me@example.com",
                },
                store=store,
                index_path=idx,
            )

        # Valid Basic and valid Bearer both resolve cleanly.
        basic = AuthService.resolve_credentials(
            "bitbucket",
            env={
                "BITBUCKET_EMAIL": "me@example.com",
                "BITBUCKET_API_TOKEN": "bb_api_tok",
            },
            store=store,
            index_path=idx,
        )
        assert basic.auth_method == "basic"
        assert basic.username == "me@example.com"
        assert basic.secret == "bb_api_tok"

        bearer = AuthService.resolve_credentials(
            "bitbucket",
            env={"BITBUCKET_ACCESS_TOKEN": "bb_repo_tok"},
            store=store,
            index_path=idx,
        )
        assert bearer.auth_method == "bearer"
        assert bearer.secret == "bb_repo_tok"

    def test_should_resolve_r2_env_and_reject_partial_env_without_mixing(
        self, tmp_path: Path
    ) -> None:
        store = _MemoryCredentialStore()
        idx = tmp_path / "auth-index.json"
        AuthService.store_credentials(
            ResolvedCredentials(
                provider="r2",
                host="r2.cloudflarestorage.com",
                source="keyring",
                auth_method="s3_sigv4",
                access_key_id="stored_ak",
                secret="stored_sk",
                endpoint="https://storedacct.r2.cloudflarestorage.com",
            ),
            store=store,
            index_path=idx,
        )

        # Partial R2 env must fail without mixing with keyring.
        with pytest.raises(CredentialValidationError, match="R2_SECRET_ACCESS_KEY"):
            AuthService.resolve_credentials(
                "r2",
                env={"R2_ACCOUNT_ID": "myacct123", "R2_ACCESS_KEY_ID": "env_ak"},
                store=store,
                index_path=idx,
            )

        # Complete R2 env resolves with R2_ENDPOINT taking priority over R2_ACCOUNT_ID.
        env_creds = AuthService.resolve_credentials(
            "r2",
            env={
                "R2_ACCOUNT_ID": "ignored123",
                "R2_ENDPOINT": "https://custom.eu.r2.cloudflarestorage.com/",
                "R2_ACCESS_KEY_ID": "env_ak",
                "R2_SECRET_ACCESS_KEY": "env_sk",
            },
            store=store,
            index_path=idx,
        )
        assert env_creds.source == "env"
        assert env_creds.endpoint == "https://custom.eu.r2.cloudflarestorage.com"
        assert env_creds.access_key_id == "env_ak"
        assert env_creds.secret == "env_sk"

        # Empty env resolves from keyring.
        kr_creds = AuthService.resolve_credentials(
            "r2", env={}, store=store, index_path=idx
        )
        assert kr_creds.source == "keyring"
        assert kr_creds.access_key_id == "stored_ak"

    def test_should_resolve_server_env_and_reject_partial_basic(
        self, tmp_path: Path
    ) -> None:
        store = _MemoryCredentialStore()
        idx = tmp_path / "auth-index.json"

        with pytest.raises(
            CredentialValidationError, match="EZCOMPILER_SERVER_PASSWORD"
        ):
            AuthService.resolve_credentials(
                "server",
                env={"EZCOMPILER_SERVER_USERNAME": "alice"},
                store=store,
                index_path=idx,
            )

        api_creds = AuthService.resolve_credentials(
            "server",
            env={"EZCOMPILER_SERVER_API_KEY": "srv_key"},
            store=store,
            index_path=idx,
        )
        assert api_creds.auth_method == "bearer"
        assert api_creds.secret == "srv_key"

        basic_creds = AuthService.resolve_credentials(
            "server",
            env={
                "EZCOMPILER_SERVER_USERNAME": "alice",
                "EZCOMPILER_SERVER_PASSWORD": "pw",
            },
            store=store,
            index_path=idx,
        )
        assert basic_creds.auth_method == "basic"
        assert basic_creds.username == "alice"

    def test_should_raise_actionable_error_when_missing_or_keyring_disabled(
        self, tmp_path: Path
    ) -> None:
        store = _MemoryCredentialStore()
        idx = tmp_path / "auth-index.json"

        with pytest.raises(
            AuthError, match=r"ezcompiler auth login gitlab --hostname gitgud\.io"
        ):
            AuthService.resolve_credentials(
                "gitlab",
                host="gitgud.io",
                env={},
                store=store,
                index_path=idx,
            )

        AuthService.store_credentials(
            ResolvedCredentials(
                provider="github",
                host="github.com",
                source="keyring",
                auth_method="token",
                secret="kr_tok",
            ),
            store=store,
            index_path=idx,
        )
        with pytest.raises(AuthError, match="keyring lookup is disabled"):
            AuthService.resolve_credentials(
                "github",
                env={"EZCOMPILER_NO_KEYRING": "1"},
                store=store,
                index_path=idx,
            )


class TestHostIsolationAndMultiAccount:
    """Tests for host isolation, multi-account switching, status, and zero leaks."""

    def test_should_isolate_credentials_strictly_by_host(self, tmp_path: Path) -> None:
        store = _MemoryCredentialStore()
        idx = tmp_path / "auth-index.json"
        AuthService.store_credentials(
            ResolvedCredentials(
                provider="gitlab",
                host="gitlab.com",
                source="keyring",
                auth_method="token",
                secret="gitlab_com_secret",
            ),
            store=store,
            index_path=idx,
        )

        # Requesting a different host MUST NOT return gitlab.com's secret.
        with pytest.raises(AuthError, match="gitgud.io"):
            AuthService.resolve_credentials(
                "gitlab", host="gitgud.io", env={}, store=store, index_path=idx
            )

    def test_should_support_multiple_accounts_switch_delete_and_status(
        self, tmp_path: Path
    ) -> None:
        store = _MemoryCredentialStore()
        idx = tmp_path / "auth-index.json"

        AuthService.store_credentials(
            ResolvedCredentials(
                provider="github",
                host="github.com",
                source="keyring",
                auth_method="token",
                account="personal",
                username="alice",
                secret="tok_alice_secret",
            ),
            store=store,
            index_path=idx,
        )
        AuthService.store_credentials(
            ResolvedCredentials(
                provider="github",
                host="github.com",
                source="keyring",
                auth_method="oauth_device",
                account="work",
                username="alice-corp",
                secret="tok_work_secret",
                refresh_token="ref_work_secret",
                expires_at="2020-01-01T00:00:00+00:00",
            ),
            set_active=True,
            store=store,
            index_path=idx,
        )

        # Verify index file contains ZERO secrets on disk.
        index_text = idx.read_text(encoding="utf-8")
        assert "tok_alice_secret" not in index_text
        assert "tok_work_secret" not in index_text
        assert "ref_work_secret" not in index_text

        # Active account is 'work'.
        resolved = AuthService.resolve_credentials(
            "github", env={}, store=store, index_path=idx
        )
        assert resolved.account == "work"
        assert resolved.secret == "tok_work_secret"

        # Switch active account to 'personal'.
        switched = AuthService.switch_account("github", "personal", index_path=idx)
        assert switched.account == "personal"
        assert switched.active is True

        resolved2 = AuthService.resolve_credentials(
            "github", env={}, store=store, index_path=idx
        )
        assert resolved2.account == "personal"
        assert resolved2.secret == "tok_alice_secret"

        # Status lists both accounts and detects expired OAuth token with refresh.
        statuses = AuthService.get_status("github", env={}, store=store, index_path=idx)
        assert len(statuses) == 2
        work_status = next(s for s in statuses if s.account == "work")
        assert work_status.has_refresh_token is True
        assert work_status.expired is True
        assert work_status.active is False

        # Deleting active account promotes the remaining account to active.
        assert (
            AuthService.delete_credentials("github", store=store, index_path=idx)
            is True
        )
        remaining = AuthService.list_accounts("github", index_path=idx)
        assert len(remaining) == 1
        assert remaining[0].account == "work"
        assert remaining[0].active is True

        # Switching to unknown account fails loudly.
        with pytest.raises(AuthError, match="not registered"):
            AuthService.switch_account("github", "ghost", index_path=idx)

    def test_should_never_leak_secrets_in_logs_or_corrupt_payload_errors(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        store = _MemoryCredentialStore()
        idx = tmp_path / "auth-index.json"
        secret_value = "ghp_DO_NOT_LEAK_EVER_987654"

        with caplog.at_level(logging.DEBUG):
            AuthService.store_credentials(
                ResolvedCredentials(
                    provider="github",
                    host="github.com",
                    source="keyring",
                    auth_method="token",
                    secret=secret_value,
                ),
                store=store,
                index_path=idx,
            )
            AuthService.resolve_credentials(
                "github", env={}, store=store, index_path=idx
            )

        assert secret_value not in caplog.text

        # Corrupt stored secret payload must raise AuthError without echoing raw data.
        store.secrets[("ezcompiler:github:github.com", "default")] = (
            "raw_secret_corrupt"
        )
        with pytest.raises(AuthError) as exc_info:
            AuthService.resolve_credentials(
                "github", env={}, store=store, index_path=idx
            )
        assert "raw_secret_corrupt" not in str(exc_info.value)

        # Corrupt index file raises clear AuthError.
        idx.write_text("{broken json", encoding="utf-8")
        with pytest.raises(AuthError, match="Cannot read authentication index"):
            AuthService.list_accounts(index_path=idx)
