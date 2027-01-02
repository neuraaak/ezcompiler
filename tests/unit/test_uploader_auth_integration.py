# ///////////////////////////////////////////////////////////////
# TEST_UPLOADER_AUTH_INTEGRATION - UploaderService + AuthService
# Project: ezcompiler
# ///////////////////////////////////////////////////////////////

"""Unit tests for UploaderService integration with AuthService (R2 & Server)."""

# ruff: noqa: S105  # synthetic test token fixtures only

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from ezcompiler.services import AuthService, UploaderService
from ezcompiler.shared import BackendHealth, ResolvedCredentials
from ezcompiler.shared.exceptions import UploadError

pytestmark = [pytest.mark.unit, pytest.mark.uploader]


class _MemStore:
    def __init__(self) -> None:
        self.secrets: dict[tuple[str, str], str] = {}

    def check_backend(self) -> BackendHealth:
        return BackendHealth("memory", trusted=True, available=True)

    def get_secret(self, service: str, account: str) -> str | None:
        return self.secrets.get((service, account))

    def set_secret(self, service: str, account: str, secret: str) -> None:
        self.secrets[(service, account)] = secret

    def delete_secret(self, service: str, account: str) -> bool:
        return self.secrets.pop((service, account), None) is not None

    def get_store_name(self) -> str:
        return "memory"


@pytest.fixture
def isolated_uploader_auth(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[_MemStore, Path]:
    store = _MemStore()
    idx = tmp_path / "auth-index.json"
    monkeypatch.setattr(
        "ezcompiler.services.auth_service.CredentialStoreFactory.create_store",
        lambda **_kw: store,
    )
    monkeypatch.setattr(
        "ezcompiler.services.auth_service._default_index_path",
        lambda: idx,
    )
    for var in (
        "R2_ENDPOINT",
        "R2_ACCOUNT_ID",
        "R2_ACCESS_KEY_ID",
        "R2_SECRET_ACCESS_KEY",
        "EZCOMPILER_SERVER_USERNAME",
        "EZCOMPILER_SERVER_PASSWORD",
        "EZCOMPILER_SERVER_API_KEY",
        "EZCOMPILER_NO_KEYRING",
    ):
        monkeypatch.delenv(var, raising=False)
    return store, idx


class TestR2UploaderAuthIntegration:
    """Tests for R2Uploader credential resolution via AuthService."""

    def test_should_upload_to_r2_using_keyring_when_env_is_unset(
        self, isolated_uploader_auth: tuple[_MemStore, Path], tmp_path: Path
    ) -> None:
        store, idx = isolated_uploader_auth
        AuthService.store_credentials(
            ResolvedCredentials(
                provider="r2",
                host="r2.cloudflarestorage.com",
                source="keyring",
                auth_method="s3_sigv4",
                access_key_id="kr_ak",
                secret="kr_sk",
                endpoint="https://kracct.r2.cloudflarestorage.com",
            ),
            store=store,
            index_path=idx,
        )
        artifact = tmp_path / "bundle.zip"
        artifact.write_bytes(b"zipdata")

        s3 = MagicMock()
        boto3_mod = MagicMock()
        boto3_mod.client.return_value = s3

        with patch.dict("sys.modules", {"boto3": boto3_mod}):
            UploaderService.upload(
                artifact, "r2", "myapp", upload_config={"bucket": "repository"}
            )

        boto3_mod.client.assert_called_once_with(
            "s3",
            endpoint_url="https://kracct.r2.cloudflarestorage.com",
            aws_access_key_id="kr_ak",
            aws_secret_access_key="kr_sk",
            region_name="auto",
        )
        s3.upload_file.assert_called_once()

    def test_should_prefer_env_over_keyring_and_reject_partial_r2_env(
        self,
        isolated_uploader_auth: tuple[_MemStore, Path],
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        store, idx = isolated_uploader_auth
        AuthService.store_credentials(
            ResolvedCredentials(
                provider="r2",
                host="r2.cloudflarestorage.com",
                source="keyring",
                auth_method="s3_sigv4",
                access_key_id="kr_ak",
                secret="kr_sk",
                endpoint="https://kracct.r2.cloudflarestorage.com",
            ),
            store=store,
            index_path=idx,
        )
        artifact = tmp_path / "bundle.zip"
        artifact.write_bytes(b"zipdata")

        # Partial env must NOT mix with keyring.
        monkeypatch.setenv("R2_ACCESS_KEY_ID", "env_ak_only")
        with pytest.raises(UploadError, match="R2_SECRET_ACCESS_KEY"):
            UploaderService.upload(
                artifact, "r2", "myapp", upload_config={"bucket": "repository"}
            )

        # Complete env wins over keyring.
        monkeypatch.setenv("R2_ACCOUNT_ID", "envacct123")
        monkeypatch.setenv("R2_SECRET_ACCESS_KEY", "env_sk")
        s3 = MagicMock()
        boto3_mod = MagicMock()
        boto3_mod.client.return_value = s3
        with patch.dict("sys.modules", {"boto3": boto3_mod}):
            UploaderService.download(
                "myapp", "r2", tmp_path / "out", upload_config={"bucket": "repository"}
            )

        assert (
            boto3_mod.client.call_args.kwargs["endpoint_url"]
            == "https://envacct123.r2.cloudflarestorage.com"
        )
        assert boto3_mod.client.call_args.kwargs["aws_access_key_id"] == "env_ak_only"

    def test_should_guide_to_auth_login_r2_when_no_credentials_exist(
        self, isolated_uploader_auth: tuple[_MemStore, Path], tmp_path: Path
    ) -> None:
        artifact = tmp_path / "bundle.zip"
        artifact.write_bytes(b"zipdata")
        with pytest.raises(UploadError, match="ezcompiler auth login r2"):
            UploaderService.upload(
                artifact, "r2", "myapp", upload_config={"bucket": "repository"}
            )


class TestServerUploaderAuthIntegration:
    """Tests for ServerUploader optional keyring credential injection."""

    def test_should_inject_server_keyring_credentials_when_present(
        self, isolated_uploader_auth: tuple[_MemStore, Path], tmp_path: Path
    ) -> None:
        store, idx = isolated_uploader_auth
        AuthService.store_credentials(
            ResolvedCredentials(
                provider="server",
                host="uploads.example.com",
                source="keyring",
                auth_method="bearer",
                secret="srv_keyring_key",
                endpoint="https://uploads.example.com",
            ),
            store=store,
            index_path=idx,
        )
        artifact = tmp_path / "bundle.zip"
        artifact.write_bytes(b"data")

        fake_uploader = MagicMock()
        with patch(
            "ezcompiler.services.uploader_service.UploaderFactory.create_uploader",
            return_value=fake_uploader,
        ) as mock_factory:
            UploaderService.upload(artifact, "server", "https://uploads.example.com")

        passed_cfg = mock_factory.call_args.args[1]
        assert passed_cfg["api_key"] == "srv_keyring_key"

    def test_should_still_allow_unauthenticated_server_uploads(
        self, isolated_uploader_auth: tuple[_MemStore, Path], tmp_path: Path
    ) -> None:
        artifact = tmp_path / "bundle.zip"
        artifact.write_bytes(b"data")
        fake_uploader = MagicMock()
        with patch(
            "ezcompiler.services.uploader_service.UploaderFactory.create_uploader",
            return_value=fake_uploader,
        ) as mock_factory:
            UploaderService.upload(artifact, "server", "https://public.example.com")

        passed_cfg = mock_factory.call_args.args[1]
        assert "api_key" not in passed_cfg
