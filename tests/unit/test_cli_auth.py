# ///////////////////////////////////////////////////////////////
# TEST_CLI_AUTH - Unit tests for `ezcompiler auth` CLI commands
# Project: ezcompiler
# ///////////////////////////////////////////////////////////////

"""CLI tests for `ezcompiler auth login|status|logout|switch|refresh`."""

# ruff: noqa: S105  # synthetic test token fixtures only

from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from typer.testing import CliRunner

from ezcompiler.interfaces.cli_interface import main
from ezcompiler.services import AuthService
from ezcompiler.shared import (
    AuthIndexEntry,
    BackendHealth,
    DeviceCodePrompt,
    ResolvedCredentials,
)
from ezcompiler.shared.exceptions import KeyringUnavailableError

pytestmark = [pytest.mark.unit, pytest.mark.cli]

runner = CliRunner()


class _MemoryStore:
    """In-memory CredentialStorePort for CLI tests."""

    def __init__(self, *, trusted: bool = True, dpapi: bool = False) -> None:
        self.secrets: dict[tuple[str, str], str] = {}
        self.trusted = trusted
        self.dpapi = dpapi

    def check_backend(self) -> BackendHealth:
        return BackendHealth(
            backend_name="keyring.backends.Windows.WinVaultKeyring"
            if self.dpapi
            else "keyring.backends.SecretService.Keyring",
            trusted=self.trusted,
            available=self.trusted,
            dpapi_enabled=self.dpapi,
            reason="" if self.trusted else "no vault",
        )

    def get_secret(self, service: str, account: str) -> str | None:
        return self.secrets.get((service, account))

    def set_secret(self, service: str, account: str, secret: str) -> None:
        self.secrets[(service, account)] = secret

    def delete_secret(self, service: str, account: str) -> bool:
        return self.secrets.pop((service, account), None) is not None

    def get_store_name(self) -> str:
        return "memory"


@pytest.fixture
def isolated_auth(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[_MemoryStore, Path, MagicMock]:
    """Wire AuthService to an in-memory store, temp index, and mock auth client."""
    store = _MemoryStore(trusted=True, dpapi=True)
    index_path = tmp_path / "auth-index.json"
    auth_client = MagicMock()
    auth_client.validate_credentials.side_effect = lambda creds, **_kw: creds

    monkeypatch.setattr(
        "ezcompiler.services.auth_service.CredentialStoreFactory.create_store",
        lambda **_kw: store,
    )
    monkeypatch.setattr(
        "ezcompiler.services.auth_service.AuthClientFactory.create_client",
        lambda **_kw: auth_client,
    )
    monkeypatch.setattr(
        "ezcompiler.services.auth_service._default_index_path",
        lambda: index_path,
    )
    for var in (
        "CI",
        "GITHUB_ACTIONS",
        "GITLAB_CI",
        "GITHUB_TOKEN",
        "GH_TOKEN",
        "GITLAB_TOKEN",
        "CI_JOB_TOKEN",
        "GITLAB_URL",
        "BITBUCKET_EMAIL",
        "BITBUCKET_API_TOKEN",
        "BITBUCKET_ACCESS_TOKEN",
        "R2_ACCOUNT_ID",
        "R2_ENDPOINT",
        "R2_ACCESS_KEY_ID",
        "R2_SECRET_ACCESS_KEY",
        "EZCOMPILER_NO_KEYRING",
    ):
        monkeypatch.delenv(var, raising=False)
    return store, index_path, auth_client


class TestAuthCliLogin:
    """Tests for `ezcompiler auth login` across providers and modes."""

    def test_should_login_github_with_token_stdin_without_echoing_secret(
        self, isolated_auth: tuple[_MemoryStore, Path, MagicMock]
    ) -> None:
        store, _idx, auth_client = isolated_auth
        auth_client.validate_credentials.side_effect = lambda creds, **_kw: (
            ResolvedCredentials(
                provider=creds.provider,
                host=creds.host,
                source="keyring",
                auth_method=creds.auth_method,
                account=creds.account,
                username="neuraaak",
                secret=creds.secret,
            )
        )
        secret = "ghp_NEVER_PRINT_THIS_TOKEN"
        result = runner.invoke(
            main, ["auth", "login", "github", "--with-token"], input=f"{secret}\n"
        )
        assert result.exit_code == 0, result.output
        assert "Authenticated with github (github.com) as neuraaak" in result.output
        assert secret not in result.output
        assert ("ezcompiler:github:github.com", "default") in store.secrets

    def test_should_login_gitlab_self_hosted_bitbucket_and_r2_with_token(
        self, isolated_auth: tuple[_MemoryStore, Path, MagicMock]
    ) -> None:
        store, _idx, auth_client = isolated_auth

        res_gl = runner.invoke(
            main,
            [
                "auth",
                "login",
                "gitlab",
                "--hostname",
                "gitgud.io",
                "--with-token",
            ],
            input="glpat_secret\n",
        )
        assert res_gl.exit_code == 0, res_gl.output
        assert "gitgud.io" in res_gl.output
        assert "glpat_secret" not in res_gl.output

        res_bb = runner.invoke(
            main,
            [
                "auth",
                "login",
                "bitbucket",
                "--email",
                "dev@example.com",
                "--with-token",
            ],
            input="bb_api_secret\n",
        )
        assert res_bb.exit_code == 0, res_bb.output
        assert "bitbucket (bitbucket.org)" in res_bb.output
        assert "bb_api_secret" not in res_bb.output

        res_r2 = runner.invoke(
            main,
            [
                "auth",
                "login",
                "r2",
                "--account-id",
                "acct1234",
                "--access-key-id",
                "ak_secret",
                "--bucket",
                "repository",
                "--with-token",
            ],
            input="sk_secret\n",
        )
        assert res_r2.exit_code == 0, res_r2.output
        assert "sk_secret" not in res_r2.output
        assert auth_client.validate_credentials.call_args.kwargs["bucket"] == (
            "repository"
        )
        assert ("ezcompiler:r2:r2.cloudflarestorage.com", "default") in store.secrets

    def test_should_run_oauth_device_flow_login(
        self, isolated_auth: tuple[_MemoryStore, Path, MagicMock]
    ) -> None:
        _store, _idx, auth_client = isolated_auth
        prompt = DeviceCodePrompt(
            provider="github",
            host="github.com",
            device_code="dev_code_hidden",
            user_code="WXYZ-5678",
            verification_uri="https://github.com/login/device",
            client_id="gh_client_id",
        )
        auth_client.start_device_flow.return_value = prompt
        auth_client.poll_device_flow.return_value = ResolvedCredentials(
            provider="github",
            host="github.com",
            source="keyring",
            auth_method="oauth_device",
            username="neuraaak",
            secret="ghu_device_secret",
            refresh_token="ghr_refresh",
            client_id="gh_client_id",
        )

        result = runner.invoke(
            main,
            [
                "auth",
                "login",
                "github",
                "--device",
                "--client-id",
                "gh_client_id",
                "--no-browser",
            ],
        )
        assert result.exit_code == 0, result.output
        assert "WXYZ-5678" in result.output
        assert "https://github.com/login/device" in result.output
        assert "dev_code_hidden" not in result.output
        assert "ghu_device_secret" not in result.output

    def test_should_reject_interactive_login_in_ci_and_mutually_exclusive_flags(
        self,
        isolated_auth: tuple[_MemoryStore, Path, MagicMock],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setenv("CI", "true")
        res_ci = runner.invoke(main, ["auth", "login", "github"])
        assert res_ci.exit_code == 1
        assert "non-interactive/CI" in res_ci.output

        res_conflict = runner.invoke(
            main, ["auth", "login", "github", "--device", "--with-token"]
        )
        assert res_conflict.exit_code != 0

    def test_should_fail_fast_when_keyring_is_untrusted(
        self, isolated_auth: tuple[_MemoryStore, Path, MagicMock]
    ) -> None:
        store, _idx, _auth_client = isolated_auth
        store.trusted = False
        result = runner.invoke(
            main, ["auth", "login", "github", "--with-token"], input="tok\n"
        )
        assert result.exit_code == 1
        assert "no vault" in result.output


class TestAuthCliStatusLogoutSwitchRefresh:
    """Tests for status, logout, switch, and refresh commands."""

    def test_should_display_status_verify_switch_refresh_and_logout(
        self, isolated_auth: tuple[_MemoryStore, Path, MagicMock]
    ) -> None:
        store, idx, auth_client = isolated_auth
        AuthService.store_credentials(
            ResolvedCredentials(
                provider="github",
                host="github.com",
                source="keyring",
                auth_method="oauth_device",
                account="personal",
                username="alice",
                secret="ghu_alice_secret",
                refresh_token="ghr_alice_refresh",
                client_id="cid",
            ),
            store=store,
            index_path=idx,
        )
        AuthService.store_credentials(
            ResolvedCredentials(
                provider="github",
                host="github.com",
                source="keyring",
                auth_method="token",
                account="work",
                username="alice-corp",
                secret="ghp_work_secret",
            ),
            store=store,
            index_path=idx,
        )

        # status --verify never prints any secret.
        res_status = runner.invoke(main, ["auth", "status", "github", "--verify"])
        assert res_status.exit_code == 0, res_status.output
        assert "Windows DPAPI" in res_status.output
        assert "alice-corp" in res_status.output
        assert "Verified github (github.com)" in res_status.output
        assert "ghp_work_secret" not in res_status.output
        assert "ghu_alice_secret" not in res_status.output

        # switch active account back to personal.
        res_switch = runner.invoke(main, ["auth", "switch", "github", "personal"])
        assert res_switch.exit_code == 0, res_switch.output
        assert "switched to 'personal'" in res_switch.output

        # refresh OAuth token on active account 'personal'.
        auth_client.refresh_oauth_token.return_value = ResolvedCredentials(
            provider="github",
            host="github.com",
            source="keyring",
            auth_method="oauth_device",
            account="personal",
            username="alice",
            secret="ghu_refreshed_secret",
            refresh_token="ghr_rotated",
            client_id="cid",
        )
        res_refresh = runner.invoke(main, ["auth", "refresh", "github"])
        assert res_refresh.exit_code == 0, res_refresh.output
        assert "Refreshed github (github.com)" in res_refresh.output
        assert "ghu_refreshed_secret" not in res_refresh.output

        # logout prints local removal + remote revocation link.
        res_logout = runner.invoke(
            main, ["auth", "logout", "github", "--account", "personal"]
        )
        assert res_logout.exit_code == 0, res_logout.output
        assert "does not revoke the token remotely" in res_logout.output
        assert "https://github.com/settings/tokens" in res_logout.output

        # logging out an absent entry reports cleanly.
        res_again = runner.invoke(
            main, ["auth", "logout", "gitlab", "--hostname", "gitgud.io"]
        )
        assert res_again.exit_code == 0
        assert "No locally stored gitlab credentials" in res_again.output

    def test_should_handle_auth_errors_cleanly_in_switch_and_refresh(
        self, isolated_auth: tuple[_MemoryStore, Path, MagicMock], monkeypatch: Any
    ) -> None:
        res_sw = runner.invoke(main, ["auth", "switch", "github", "missing"])
        assert res_sw.exit_code == 1
        assert "not registered" in res_sw.output

        res_ref = runner.invoke(main, ["auth", "refresh", "github"])
        assert res_ref.exit_code == 1
        assert "No stored github credentials" in res_ref.output

        monkeypatch.setattr(
            AuthService,
            "check_backend",
            lambda *_a, **_kw: (_ for _ in ()).throw(KeyringUnavailableError("broken")),
        )
        res_st = runner.invoke(main, ["auth", "status"])
        assert res_st.exit_code == 1
        assert "broken" in res_st.output

        assert AuthIndexEntry is not None
