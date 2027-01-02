# ///////////////////////////////////////////////////////////////
# TEST_AUTH_MODELS - Unit tests for authentication models & contracts
# Project: ezcompiler
# ///////////////////////////////////////////////////////////////

"""Unit tests for auth domain models, redaction, and exceptions."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from ezcompiler import AuthError, AuthProvider, CredentialStorePort, EzCompilerError
from ezcompiler.shared import (
    BackendHealth,
    CredentialProtectionError,
    CredentialScope,
    CredentialValidationError,
    KeyringLockedError,
    KeyringUnavailableError,
    ResolvedCredentials,
)

pytestmark = pytest.mark.unit


class TestAuthModels:
    """Tests for CredentialScope, ResolvedCredentials, and auth exceptions."""

    def test_should_build_isolated_service_name_when_creating_scope(self) -> None:
        scope = CredentialScope(provider="gitlab", host="gitgud.io", account="work")
        assert scope.service_name == "ezcompiler:gitlab:gitgud.io"
        assert scope.account == "work"

    def test_should_redact_all_sensitive_fields_in_repr_and_str(self) -> None:
        creds = ResolvedCredentials(
            provider="r2",
            host="acct.r2.cloudflarestorage.com",
            source="keyring",
            auth_method="s3_sigv4",
            username="ops",
            secret="super-secret-value-999",
            access_key_id="AKIA-SENSITIVE-KEY-123",
            endpoint="https://acct.r2.cloudflarestorage.com",
            refresh_token="refresh-secret-777",
            expires_at="2027-02-01T00:00:00+00:00",
        )
        rendered = f"{creds!r} | {creds}"
        assert "super-secret-value-999" not in rendered
        assert "AKIA-SENSITIVE-KEY-123" not in rendered
        assert "refresh-secret-777" not in rendered
        assert "***" in rendered
        assert creds.sensitive_values() == (
            "super-secret-value-999",
            "AKIA-SENSITIVE-KEY-123",
            "refresh-secret-777",
        )

    def test_should_roundtrip_storage_payload_with_oauth_fields(self) -> None:
        scope = CredentialScope(provider="github", host="github.com", account="bot")
        original = ResolvedCredentials(
            provider="github",
            host="github.com",
            source="keyring",
            auth_method="oauth_device",
            account="bot",
            username="octocat",
            secret="ghu_secret_token",
            refresh_token="ghr_refresh_token",
            expires_at="2027-05-01T12:00:00+00:00",
            client_id="Iv1.0123456789abcdef",
            scopes=("repo", "read:user"),
        )
        payload = original.to_storage_payload()
        restored = ResolvedCredentials.from_storage_payload(scope, payload)
        assert restored == original
        assert restored.scope == scope

    def test_should_evaluate_token_expiration_accurately(self) -> None:
        now = datetime(2027, 1, 2, 12, 0, 0, tzinfo=UTC)

        non_expiring = ResolvedCredentials(
            provider="github",
            host="github.com",
            source="env",
            auth_method="token",
            secret="tok",
        )
        assert not non_expiring.is_expired(now)

        future = ResolvedCredentials(
            provider="github",
            host="github.com",
            source="keyring",
            auth_method="oauth_device",
            secret="tok",
            expires_at=(now + timedelta(minutes=10)).isoformat(),
        )
        assert not future.is_expired(now)

        within_leeway = ResolvedCredentials(
            provider="github",
            host="github.com",
            source="keyring",
            auth_method="oauth_device",
            secret="tok",
            expires_at=(now + timedelta(seconds=30)).isoformat(),
        )
        assert within_leeway.is_expired(now, leeway_seconds=60)

        naive_past = ResolvedCredentials(
            provider="gitlab",
            host="gitlab.com",
            source="keyring",
            auth_method="oauth_device",
            secret="tok",
            expires_at="2026-12-31T00:00:00",
        )
        assert naive_past.is_expired(now)

        corrupt = ResolvedCredentials(
            provider="gitlab",
            host="gitlab.com",
            source="keyring",
            auth_method="oauth_device",
            secret="tok",
            expires_at="not-a-timestamp",
        )
        assert corrupt.is_expired(now)

    def test_should_inherit_all_auth_exceptions_from_ezcompiler_error(self) -> None:
        for exc_cls in (
            AuthError,
            KeyringUnavailableError,
            KeyringLockedError,
            CredentialValidationError,
            CredentialProtectionError,
        ):
            assert issubclass(exc_cls, AuthError)
            assert issubclass(exc_cls, EzCompilerError)

    def test_should_satisfy_credential_store_port_structurally(self) -> None:
        class _DummyStore:
            def check_backend(self) -> BackendHealth:
                return BackendHealth("dummy", trusted=True, available=True)

            def get_secret(self, service: str, account: str) -> str | None:
                return None

            def set_secret(self, service: str, account: str, secret: str) -> None:
                return None

            def delete_secret(self, service: str, account: str) -> bool:
                return False

            def get_store_name(self) -> str:
                return "dummy"

        assert isinstance(_DummyStore(), CredentialStorePort)
        assert AuthProvider is not None
