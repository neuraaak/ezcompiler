# ///////////////////////////////////////////////////////////////
# TEST_KEYRING_STORE - Unit tests for trusted OS keyring adapter
# Project: ezcompiler
# ///////////////////////////////////////////////////////////////

"""Unit tests for _KeyringStore and CredentialStoreFactory (100% mocked)."""

from __future__ import annotations

from typing import Any

import pytest
from keyring.errors import (
    InitError,
    KeyringError,
    KeyringLocked,
    NoKeyringError,
    PasswordDeleteError,
)

from ezcompiler._types import CredentialStorePort
from ezcompiler.adapters import CredentialStoreFactory
from ezcompiler.adapters._keyring_store import (
    TRUSTED_BACKENDS,
    WINDOWS_MAX_CREDENTIAL_BYTES,
    WINDOWS_VAULT_BACKEND,
    _KeyringStore,
)
from ezcompiler.adapters._windows_dpapi import (
    DPAPI_ENVELOPE_PREFIX,
    WindowsDpapiEnvelope,
)
from ezcompiler.shared.exceptions import (
    AuthError,
    CredentialProtectionError,
    KeyringLockedError,
    KeyringUnavailableError,
)

pytestmark = pytest.mark.unit


def _make_fake_backend(fqn: str, *, priority: float = 5.0) -> Any:
    """Create an in-memory keyring backend stub with an exact module.qualname."""
    module_name, _, class_name = fqn.rpartition(".")

    class _StubBackend:
        def __init__(self) -> None:
            self.store: dict[tuple[str, str], str] = {}

        def get_password(self, service: str, account: str) -> str | None:
            return self.store.get((service, account))

        def set_password(self, service: str, account: str, secret: str) -> None:
            self.store[(service, account)] = secret

        def delete_password(self, service: str, account: str) -> None:
            key = (service, account)
            if key not in self.store:
                raise PasswordDeleteError("not found")
            del self.store[key]

    stub_cls = type(
        class_name,
        (_StubBackend,),
        {"__module__": module_name, "priority": priority},
    )
    return stub_cls()


def _make_chainer(backends: list[Any]) -> Any:
    """Create a ChainerBackend stub wrapping ``backends``."""
    chainer_cls = type(
        "ChainerBackend",
        (),
        {"__module__": "keyring.backends.chainer"},
    )
    inst = chainer_cls()
    inst.backends = backends
    return inst


class TestKeyringBackendTrust:
    """Tests for strict OS backend allowlisting and ChainerBackend unwrapping."""

    @pytest.mark.parametrize("fqn", sorted(TRUSTED_BACKENDS))
    def test_should_accept_every_trusted_os_backend(self, fqn: str) -> None:
        backend = _make_fake_backend(fqn)
        store = _KeyringStore(backend=backend, use_dpapi=False, platform_name="linux")
        health = store.check_backend()
        assert health.trusted is True
        assert health.available is True
        assert health.backend_name == fqn
        assert isinstance(store, CredentialStorePort)

        store.set_secret("ezcompiler:github:github.com", "default", "tok-123")
        assert store.get_secret("ezcompiler:github:github.com", "default") == "tok-123"
        assert store.delete_secret("ezcompiler:github:github.com", "default") is True
        assert store.delete_secret("ezcompiler:github:github.com", "default") is False

    @pytest.mark.parametrize(
        "untrusted_fqn",
        [
            "keyring.backends.fail.Keyring",
            "keyring.backends.null.Keyring",
            "keyrings.alt.file.PlaintextKeyring",
            "keyrings.alt.file.EncryptedKeyring",
            "custom_third_party.UnsafeKeyring",
        ],
    )
    def test_should_refuse_untrusted_or_plaintext_backends(
        self, untrusted_fqn: str
    ) -> None:
        backend = _make_fake_backend(untrusted_fqn)
        store = CredentialStoreFactory.create_store(backend=backend, use_dpapi=False)
        health = store.check_backend()
        assert health.trusted is False
        assert health.available is False
        assert health.reason

        with pytest.raises(KeyringUnavailableError):
            store.set_secret("ezcompiler:github:github.com", "default", "secret")
        with pytest.raises(KeyringUnavailableError):
            store.get_secret("ezcompiler:github:github.com", "default")
        with pytest.raises(KeyringUnavailableError):
            store.delete_secret("ezcompiler:github:github.com", "default")

    def test_should_unwrap_chainer_backend_to_highest_priority_leaf(self) -> None:
        trusted = _make_fake_backend(
            "keyring.backends.SecretService.Keyring", priority=5.0
        )
        plaintext = _make_fake_backend(
            "keyrings.alt.file.PlaintextKeyring", priority=1.0
        )
        chainer = _make_chainer([plaintext, trusted])
        store = _KeyringStore(backend=chainer, use_dpapi=False, platform_name="linux")
        health = store.check_backend()
        assert health.trusted is True
        assert health.backend_name == "keyring.backends.SecretService.Keyring"

    def test_should_reject_chainer_when_only_plaintext_or_fail_is_viable(self) -> None:
        plaintext = _make_fake_backend(
            "keyrings.alt.file.PlaintextKeyring", priority=1.0
        )
        fail_backend = _make_fake_backend("keyring.backends.fail.Keyring", priority=0.0)
        chainer = _make_chainer([fail_backend, plaintext])
        store = _KeyringStore(backend=chainer, use_dpapi=False, platform_name="linux")
        health = store.check_backend()
        assert health.trusted is False
        assert health.backend_name == "keyrings.alt.file.PlaintextKeyring"

        empty_chainer = _make_chainer([])
        empty_store = _KeyringStore(
            backend=empty_chainer, use_dpapi=False, platform_name="linux"
        )
        assert empty_store.check_backend().trusted is False


class TestKeyringWindowsDpapi:
    """Tests for Windows Credential Manager DPAPI wrapping and size limit."""

    def test_should_wrap_and_unwrap_with_dpapi_on_win32(self) -> None:
        backend = _make_fake_backend(WINDOWS_VAULT_BACKEND)
        dpapi = WindowsDpapiEnvelope(
            protect_fn=lambda b: b[::-1],
            unprotect_fn=lambda b: b[::-1],
            platform_name="win32",
        )
        store = _KeyringStore(
            backend=backend,
            use_dpapi=True,
            dpapi_envelope=dpapi,
            platform_name="win32",
        )
        health = store.check_backend()
        assert health.dpapi_enabled is True
        assert "(DPAPI)" in store.get_store_name()

        store.set_secret("ezcompiler:github:github.com", "default", "ghp_raw_secret")
        raw_in_vault = backend.store[("ezcompiler:github:github.com", "default")]
        assert raw_in_vault.startswith(DPAPI_ENVELOPE_PREFIX)
        assert "ghp_raw_secret" not in raw_in_vault
        assert (
            store.get_secret("ezcompiler:github:github.com", "default")
            == "ghp_raw_secret"
        )

    def test_should_reject_payload_exceeding_windows_blob_limit(self) -> None:
        backend = _make_fake_backend(WINDOWS_VAULT_BACKEND)
        store = _KeyringStore(backend=backend, use_dpapi=False, platform_name="win32")
        oversized = "a" * (WINDOWS_MAX_CREDENTIAL_BYTES // 2 + 10)
        with pytest.raises(CredentialProtectionError, match="2560"):
            store.set_secret("ezcompiler:github:github.com", "default", oversized)

    def test_should_reject_empty_secret(self) -> None:
        backend = _make_fake_backend("keyring.backends.SecretService.Keyring")
        store = _KeyringStore(backend=backend, use_dpapi=False, platform_name="linux")
        with pytest.raises(AuthError, match="empty"):
            store.set_secret("ezcompiler:github:github.com", "default", "")


class TestKeyringErrorMapping:
    """Tests for locked, unavailable, and generic keyring error handling."""

    def test_should_map_keyring_locked_on_read_write_delete(self) -> None:
        backend = _make_fake_backend("keyring.backends.SecretService.Keyring")

        def _locked(*_args: Any) -> Any:
            raise KeyringLocked("keyring is locked")

        backend.get_password = _locked
        backend.set_password = _locked
        backend.delete_password = _locked

        store = _KeyringStore(backend=backend, use_dpapi=False, platform_name="linux")
        with pytest.raises(KeyringLockedError):
            store.get_secret("svc", "acct")
        with pytest.raises(KeyringLockedError):
            store.set_secret("svc", "acct", "tok")
        with pytest.raises(KeyringLockedError):
            store.delete_secret("svc", "acct")

    def test_should_map_no_keyring_and_init_errors(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            "ezcompiler.adapters._keyring_store.keyring.get_keyring",
            lambda: (_ for _ in ()).throw(NoKeyringError("no dbus")),
        )
        store = _KeyringStore(use_dpapi=False, platform_name="linux")
        health = store.check_backend()
        assert health.available is False
        assert health.trusted is False
        with pytest.raises(KeyringUnavailableError):
            store.get_secret("svc", "acct")

        backend = _make_fake_backend("keyring.backends.SecretService.Keyring")
        backend.get_password = lambda *_a: (_ for _ in ()).throw(InitError("init fail"))
        backend.set_password = lambda *_a: (_ for _ in ()).throw(KeyringError("io err"))
        backend.delete_password = lambda *_a: (_ for _ in ()).throw(
            KeyringError("del err")
        )
        store2 = _KeyringStore(backend=backend, use_dpapi=False, platform_name="linux")
        with pytest.raises(KeyringUnavailableError):
            store2.get_secret("svc", "acct")
        with pytest.raises(AuthError):
            store2.set_secret("svc", "acct", "tok")
        with pytest.raises(AuthError):
            store2.delete_secret("svc", "acct")
