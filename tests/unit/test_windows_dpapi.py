# ///////////////////////////////////////////////////////////////
# TEST_WINDOWS_DPAPI - Unit tests for Windows DPAPI envelope
# Project: ezcompiler
# ///////////////////////////////////////////////////////////////

"""Unit tests for the ctypes Windows DPAPI envelope (100% mocked)."""

from __future__ import annotations

import ctypes
from typing import Any

import pytest

from ezcompiler.adapters import _windows_dpapi as dpapi_mod
from ezcompiler.adapters._windows_dpapi import (
    DPAPI_ENVELOPE_PREFIX,
    WindowsDpapiEnvelope,
)
from ezcompiler.shared.exceptions import CredentialProtectionError

pytestmark = pytest.mark.unit


def _xor_bytes(data: bytes) -> bytes:
    """Deterministic reversible byte transform for testing the envelope seam."""
    return bytes(b ^ 0x5A for b in data)


class TestWindowsDpapiEnvelope:
    """Tests for WindowsDpapiEnvelope protect/unprotect behavior."""

    def test_should_roundtrip_secret_on_win32(self) -> None:
        envelope = WindowsDpapiEnvelope(
            protect_fn=_xor_bytes,
            unprotect_fn=_xor_bytes,
            platform_name="win32",
        )
        assert envelope.is_supported is True
        protected = envelope.protect("ghp_very_secret_token")
        assert protected.startswith(DPAPI_ENVELOPE_PREFIX)
        assert "ghp_very_secret_token" not in protected
        assert envelope.unprotect(protected) == "ghp_very_secret_token"

    def test_should_reject_protect_and_unprotect_on_non_windows(self) -> None:
        envelope = WindowsDpapiEnvelope(
            protect_fn=_xor_bytes,
            unprotect_fn=_xor_bytes,
            platform_name="linux",
        )
        assert envelope.is_supported is False
        with pytest.raises(CredentialProtectionError, match="non-Windows"):
            envelope.protect("secret")
        with pytest.raises(CredentialProtectionError, match="non-Windows"):
            envelope.unprotect("dpapi:v1:AAAA")

    @pytest.mark.parametrize(
        "bad_value",
        [
            "plain-unwrapped-secret",
            DPAPI_ENVELOPE_PREFIX,
            f"{DPAPI_ENVELOPE_PREFIX}!!!not-valid-base64!!!",
        ],
    )
    def test_should_reject_malformed_or_unwrapped_envelope(
        self, bad_value: str
    ) -> None:
        envelope = WindowsDpapiEnvelope(
            protect_fn=_xor_bytes,
            unprotect_fn=_xor_bytes,
            platform_name="win32",
        )
        with pytest.raises(CredentialProtectionError):
            envelope.unprotect(bad_value)

    def test_should_reject_non_utf8_decrypted_bytes(self) -> None:
        envelope = WindowsDpapiEnvelope(
            protect_fn=lambda data: data,
            unprotect_fn=lambda _data: b"\xff\xfe\xfd",
            platform_name="win32",
        )
        wrapped = envelope.protect("ok")
        with pytest.raises(CredentialProtectionError, match="UTF-8"):
            envelope.unprotect(wrapped)

    def test_should_call_crypt32_and_localfree_on_low_level_protect_unprotect(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        freed_pointers: list[int] = []
        pinned_buffers: list[Any] = []

        class _FakeCrypt32:
            def CryptProtectData(
                self,
                in_ptr: Any,
                _desc: str,
                _ent_ptr: Any,
                _reserved: Any,
                _prompt: Any,
                flags: int,
                out_ptr: Any,
            ) -> int:
                assert flags == dpapi_mod._CRYPTPROTECT_UI_FORBIDDEN
                in_blob = in_ptr._obj
                raw = bytes(ctypes.string_at(in_blob.pbData, in_blob.cbData))
                transformed = _xor_bytes(raw)
                buf = (ctypes.c_ubyte * len(transformed)).from_buffer_copy(transformed)
                pinned_buffers.append(buf)
                out_ptr._obj.cbData = len(transformed)
                out_ptr._obj.pbData = buf
                return 1

            def CryptUnprotectData(
                self,
                in_ptr: Any,
                _desc: Any,
                _ent_ptr: Any,
                _reserved: Any,
                _prompt: Any,
                flags: int,
                out_ptr: Any,
            ) -> int:
                assert flags == dpapi_mod._CRYPTPROTECT_UI_FORBIDDEN
                in_blob = in_ptr._obj
                raw = bytes(ctypes.string_at(in_blob.pbData, in_blob.cbData))
                transformed = _xor_bytes(raw)
                buf = (ctypes.c_ubyte * len(transformed)).from_buffer_copy(transformed)
                pinned_buffers.append(buf)
                out_ptr._obj.cbData = len(transformed)
                out_ptr._obj.pbData = buf
                return 1

        class _FakeKernel32:
            def LocalFree(self, ptr: Any) -> int:
                freed_pointers.append(ctypes.addressof(ptr.contents))
                return 0

        monkeypatch.setattr(
            dpapi_mod, "_get_win32_libs", lambda: (_FakeCrypt32(), _FakeKernel32())
        )

        ciphertext = dpapi_mod._crypt_protect_bytes(b"top-secret")
        assert ciphertext != b"top-secret"
        plaintext = dpapi_mod._crypt_unprotect_bytes(ciphertext)
        assert plaintext == b"top-secret"
        assert len(freed_pointers) == 2

    def test_should_raise_when_crypt32_returns_failure(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        class _FailCrypt32:
            def CryptProtectData(self, *_args: Any) -> int:
                return 0

            def CryptUnprotectData(self, *_args: Any) -> int:
                return 0

        class _FakeKernel32:
            def LocalFree(self, _ptr: Any) -> int:
                return 0

        monkeypatch.setattr(
            dpapi_mod, "_get_win32_libs", lambda: (_FailCrypt32(), _FakeKernel32())
        )
        with pytest.raises(CredentialProtectionError, match="CryptProtectData"):
            dpapi_mod._crypt_protect_bytes(b"secret")
        with pytest.raises(CredentialProtectionError, match="CryptUnprotectData"):
            dpapi_mod._crypt_unprotect_bytes(b"cipher")

    def test_should_raise_when_windll_is_absent(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delattr(ctypes, "windll", raising=False)
        with pytest.raises(
            CredentialProtectionError, match="only available on Windows"
        ):
            dpapi_mod._get_win32_libs()
