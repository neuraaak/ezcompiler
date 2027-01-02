# ///////////////////////////////////////////////////////////////
# WINDOWS_DPAPI - Windows DPAPI envelope via ctypes (crypt32)
# Project: ezcompiler
# ///////////////////////////////////////////////////////////////

"""Optional Windows DPAPI envelope layered over Windows Credential Manager.

Windows Credential Manager already encrypts stored blobs at rest using DPAPI.
Wrapping the serialized credential payload with ``CryptProtectData`` (using
``CRYPTPROTECT_UI_FORBIDDEN`` and application entropy) before storing it keeps
the raw token opaque even when viewed through the Windows Credential Manager UI.
"""

from __future__ import annotations

# ///////////////////////////////////////////////////////////////
# IMPORTS
# ///////////////////////////////////////////////////////////////
# Standard library imports
import base64
import binascii
import ctypes
import sys
from collections.abc import Callable
from typing import Any

# Local imports
from ..shared.exceptions import CredentialProtectionError

# ///////////////////////////////////////////////////////////////
# CONSTANTS
# ///////////////////////////////////////////////////////////////

DPAPI_ENVELOPE_PREFIX = "dpapi:v1:"
"""Prefix identifying a DPAPI-protected base64 credential payload."""

_DPAPI_ENTROPY = b"ezcompiler-v6-credential-envelope"
_CRYPTPROTECT_UI_FORBIDDEN = 0x01

# ///////////////////////////////////////////////////////////////
# CTYPES STRUCTURES
# ///////////////////////////////////////////////////////////////


class _DataBlob(ctypes.Structure):
    """Win32 ``DATA_BLOB`` structure for CryptProtectData/CryptUnprotectData."""

    _fields_ = [
        ("cbData", ctypes.c_uint32),
        ("pbData", ctypes.POINTER(ctypes.c_ubyte)),
    ]


def _make_blob(data: bytes) -> tuple[_DataBlob, ctypes.Array[ctypes.c_ubyte]]:
    """Build a ``DATA_BLOB`` referencing a pinned ctypes byte buffer."""
    buf = (ctypes.c_ubyte * len(data)).from_buffer_copy(data)
    blob = _DataBlob(len(data), buf)
    return blob, buf


def _get_win32_libs() -> tuple[Any, Any]:
    """Return ``(crypt32, kernel32)`` on Windows, or raise on other platforms."""
    windll = getattr(ctypes, "windll", None)
    if windll is None:
        raise CredentialProtectionError(
            "Windows DPAPI is only available on Windows platforms."
        )
    return windll.crypt32, windll.kernel32


def _crypt_protect_bytes(plaintext: bytes) -> bytes:
    """Encrypt ``plaintext`` with Windows DPAPI ``CryptProtectData``."""
    crypt32, kernel32 = _get_win32_libs()
    in_blob, _in_buf = _make_blob(plaintext)
    entropy_blob, _ent_buf = _make_blob(_DPAPI_ENTROPY)
    out_blob = _DataBlob()

    ok = crypt32.CryptProtectData(
        ctypes.byref(in_blob),
        "ezcompiler credential",
        ctypes.byref(entropy_blob),
        None,
        None,
        _CRYPTPROTECT_UI_FORBIDDEN,
        ctypes.byref(out_blob),
    )
    if not ok:
        raise CredentialProtectionError(
            "Windows DPAPI CryptProtectData failed to protect credential."
        )
    try:
        return bytes(ctypes.string_at(out_blob.pbData, out_blob.cbData))
    finally:
        if out_blob.pbData:
            kernel32.LocalFree(out_blob.pbData)


def _crypt_unprotect_bytes(ciphertext: bytes) -> bytes:
    """Decrypt ``ciphertext`` with Windows DPAPI ``CryptUnprotectData``."""
    crypt32, kernel32 = _get_win32_libs()
    in_blob, _in_buf = _make_blob(ciphertext)
    entropy_blob, _ent_buf = _make_blob(_DPAPI_ENTROPY)
    out_blob = _DataBlob()

    ok = crypt32.CryptUnprotectData(
        ctypes.byref(in_blob),
        None,
        ctypes.byref(entropy_blob),
        None,
        None,
        _CRYPTPROTECT_UI_FORBIDDEN,
        ctypes.byref(out_blob),
    )
    if not ok:
        raise CredentialProtectionError(
            "Windows DPAPI CryptUnprotectData failed to decrypt credential. "
            "Re-authenticate with `ezcompiler auth login`."
        )
    try:
        return bytes(ctypes.string_at(out_blob.pbData, out_blob.cbData))
    finally:
        if out_blob.pbData:
            kernel32.LocalFree(out_blob.pbData)


# ///////////////////////////////////////////////////////////////
# CLASSES
# ///////////////////////////////////////////////////////////////


class WindowsDpapiEnvelope:
    """Envelope encrypting/decrypting string secrets with Windows DPAPI.

    Args:
        protect_fn: Override for low-level bytes protection (testing seam).
        unprotect_fn: Override for low-level bytes unprotection (testing seam).
        platform_name: Override for ``sys.platform`` (testing seam).
    """

    def __init__(
        self,
        *,
        protect_fn: Callable[[bytes], bytes] | None = None,
        unprotect_fn: Callable[[bytes], bytes] | None = None,
        platform_name: str | None = None,
    ) -> None:
        self._protect_fn = protect_fn or _crypt_protect_bytes
        self._unprotect_fn = unprotect_fn or _crypt_unprotect_bytes
        self._platform = platform_name if platform_name is not None else sys.platform

    @property
    def is_supported(self) -> bool:
        """Return True when running on Windows."""
        return self._platform == "win32"

    def protect(self, plaintext: str) -> str:
        """Encrypt ``plaintext`` into a ``dpapi:v1:<base64>`` envelope."""
        if not self.is_supported:
            raise CredentialProtectionError(
                "Windows DPAPI envelope cannot be used on non-Windows platforms."
            )
        raw = plaintext.encode("utf-8")
        protected = self._protect_fn(raw)
        encoded = base64.b64encode(protected).decode("ascii")
        return f"{DPAPI_ENVELOPE_PREFIX}{encoded}"

    def unprotect(self, envelope: str) -> str:
        """Decrypt a ``dpapi:v1:<base64>`` envelope back into UTF-8 text."""
        if not self.is_supported:
            raise CredentialProtectionError(
                "Windows DPAPI envelope cannot be used on non-Windows platforms."
            )
        if not envelope.startswith(DPAPI_ENVELOPE_PREFIX):
            raise CredentialProtectionError(
                "Stored Windows credential is missing the expected DPAPI envelope. "
                "Re-authenticate with `ezcompiler auth login`."
            )
        encoded = envelope[len(DPAPI_ENVELOPE_PREFIX) :]
        if not encoded:
            raise CredentialProtectionError(
                "Stored Windows credential DPAPI envelope is empty."
            )
        try:
            ciphertext = base64.b64decode(encoded.encode("ascii"), validate=True)
        except (ValueError, binascii.Error) as exc:
            raise CredentialProtectionError(
                "Stored Windows credential DPAPI envelope is corrupted."
            ) from exc
        plaintext = self._unprotect_fn(ciphertext)
        try:
            return plaintext.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise CredentialProtectionError(
                "Decrypted Windows credential is not valid UTF-8."
            ) from exc
