from __future__ import annotations

import sys
import types as _types
from pathlib import Path
from typing import Any

import pytest

from ezcompiler.adapters._eztuf_releaser import EztufReleaser
from ezcompiler.shared.exceptions import ReleaseError, SigningKeyError


def _make_bundle(tmp_path: Path) -> Path:
    bundle = tmp_path / "MyApp"
    bundle.mkdir()
    (bundle / "MyApp.exe").write_bytes(b"binary")
    return bundle


def _make_initialized_repo(repo_dir: Path) -> None:
    """Create the minimal TUF metadata marking the repo as initialized."""
    metadata = repo_dir / "metadata"
    metadata.mkdir(parents=True)
    (metadata / "root.json").write_bytes(b"{}")


def test_release_raises_when_eztuf_missing(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setitem(sys.modules, "eztuf.repo", None)  # type: ignore[arg-type]
    bundle = _make_bundle(tmp_path)
    keys = tmp_path / "keystore"
    keys.mkdir()
    releaser = EztufReleaser({"keys_dir": keys})
    with pytest.raises(ReleaseError, match="eztuf"):
        releaser.release(bundle, "MyApp", "1.0.0", tmp_path / "repo")


def test_release_raises_when_keys_dir_missing(tmp_path: Path) -> None:
    bundle = _make_bundle(tmp_path)
    releaser = EztufReleaser({"keys_dir": tmp_path / "absent"})
    with pytest.raises(SigningKeyError):
        releaser.release(bundle, "MyApp", "1.0.0", tmp_path / "repo")


def test_release_calls_eztuf_and_returns_repository(
    monkeypatch, tmp_path: Path
) -> None:
    calls: dict[str, Any] = {}

    class _FakeRepo:
        def __init__(self, **kwargs):
            calls["init"] = kwargs
            self.targets_dir = Path(kwargs["repo_dir"]) / "targets"

        def _load_keys_and_roles(self, create_keys=True):
            calls["load_keys_and_roles"] = create_keys

        def add_bundle(self, new_bundle_dir, new_version=None, **_):
            calls["add_bundle"] = (Path(new_bundle_dir), new_version)

        def publish_changes(self, private_key_dirs=None, **_):
            calls["publish"] = private_key_dirs

    class _FakeTargetMeta:
        @staticmethod
        def compose_filename(name, version, **_):
            return f"{name}-{version}.tar.gz"

    fake_repo_mod = _types.ModuleType("eztuf.repo")
    fake_repo_mod.Repository = _FakeRepo  # type: ignore[attr-defined]
    fake_common = _types.ModuleType("eztuf.common")
    monkeypatch.setitem(sys.modules, "eztuf.common", fake_common)
    fake_common.TargetMeta = _FakeTargetMeta  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "eztuf.repo", fake_repo_mod)

    bundle = _make_bundle(tmp_path)
    keys = tmp_path / "keystore"
    keys.mkdir()
    repo_dir = tmp_path / "repo"
    _make_initialized_repo(repo_dir)

    result = EztufReleaser({"keys_dir": keys}).release(
        bundle, "MyApp", "1.0.0", repo_dir
    )

    assert result == repo_dir
    assert calls["add_bundle"][1] == "1.0.0"
    assert calls["publish"] == [keys]
    # Roles loaded non-interactively (no key creation/overwrite prompt)
    assert calls["load_keys_and_roles"] is False


def test_release_fails_fast_when_version_already_released(
    monkeypatch, tmp_path: Path
) -> None:
    class _FakeRepo:
        def __init__(self, **kwargs):
            self.targets_dir = Path(kwargs["repo_dir"]) / "targets"

        def _load_keys_and_roles(self, create_keys=True):
            raise AssertionError("must fail before loading roles")

    class _FakeTargetMeta:
        @staticmethod
        def compose_filename(name, version, **_):
            return f"{name}-{version}.tar.gz"

    fake_repo_mod = _types.ModuleType("eztuf.repo")
    fake_repo_mod.Repository = _FakeRepo  # type: ignore[attr-defined]
    fake_common = _types.ModuleType("eztuf.common")
    monkeypatch.setitem(sys.modules, "eztuf.common", fake_common)
    fake_common.TargetMeta = _FakeTargetMeta  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "eztuf.repo", fake_repo_mod)

    bundle = _make_bundle(tmp_path)
    keys = tmp_path / "keystore"
    keys.mkdir()
    repo_dir = tmp_path / "repo"
    _make_initialized_repo(repo_dir)
    # Pre-existing archive for version 1.0.0
    targets = repo_dir / "targets"
    targets.mkdir(parents=True)
    (targets / "MyApp-1.0.0.tar.gz").write_bytes(b"old")

    releaser = EztufReleaser({"keys_dir": keys})
    with pytest.raises(ReleaseError, match="already released"):
        releaser.release(bundle, "MyApp", "1.0.0", repo_dir)


def test_release_fails_fast_when_repo_not_initialized(
    monkeypatch, tmp_path: Path
) -> None:
    """Keys exist but the TUF metadata tree is missing: fail fast, never prompt."""

    class _FakeRepo:
        def __init__(self, **kwargs):
            self.targets_dir = Path(kwargs["repo_dir"]) / "targets"

        def _load_keys_and_roles(self, create_keys=True):
            raise AssertionError("must fail before touching eztuf roles")

    class _FakeTargetMeta:
        @staticmethod
        def compose_filename(name, version, **_):
            return f"{name}-{version}.tar.gz"

    fake_repo_mod = _types.ModuleType("eztuf.repo")
    fake_repo_mod.Repository = _FakeRepo  # type: ignore[attr-defined]
    fake_common = _types.ModuleType("eztuf.common")
    monkeypatch.setitem(sys.modules, "eztuf.common", fake_common)
    fake_common.TargetMeta = _FakeTargetMeta  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "eztuf.repo", fake_repo_mod)

    bundle = _make_bundle(tmp_path)
    keys = tmp_path / "keystore"
    keys.mkdir()
    repo_dir = tmp_path / "repo"  # no metadata/root.json

    releaser = EztufReleaser({"keys_dir": keys})
    with pytest.raises(ReleaseError, match="not initialized"):
        releaser.release(bundle, "MyApp", "1.0.0", repo_dir)


def test_release_forwards_expiration_days(monkeypatch, tmp_path: Path) -> None:
    calls: dict[str, Any] = {}

    class _FakeRepo:
        def __init__(self, **kwargs):
            calls["init"] = kwargs
            self.targets_dir = Path(kwargs["repo_dir"]) / "targets"

        def _load_keys_and_roles(self, create_keys=True):
            pass

        def add_bundle(self, new_bundle_dir, new_version=None, **_):
            pass

        def publish_changes(self, private_key_dirs=None, **_):
            pass

    class _FakeTargetMeta:
        @staticmethod
        def compose_filename(name, version, **_):
            return f"{name}-{version}.tar.gz"

    fake_repo_mod = _types.ModuleType("eztuf.repo")
    defaults = {"root": 365, "targets": 7, "snapshot": 7, "timestamp": 1}
    fake_repo_mod.DEFAULT_EXPIRATION_DAYS = defaults.copy()  # type: ignore[attr-defined]
    fake_repo_mod.Repository = _FakeRepo  # type: ignore[attr-defined]
    fake_common = _types.ModuleType("eztuf.common")
    monkeypatch.setitem(sys.modules, "eztuf.common", fake_common)
    fake_common.TargetMeta = _FakeTargetMeta  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "eztuf.repo", fake_repo_mod)

    bundle = _make_bundle(tmp_path)
    keys = tmp_path / "keystore"
    keys.mkdir()
    repo_dir = tmp_path / "repo"
    _make_initialized_repo(repo_dir)

    EztufReleaser({"keys_dir": keys, "expiration_days": {"timestamp": 30}}).release(
        bundle, "MyApp", "1.0.0", repo_dir
    )

    assert calls["init"]["expiration_days"] == {**defaults, "timestamp": 30}


def test_refresh_expiration_refreshes_roles_and_publishes(
    monkeypatch, tmp_path: Path
) -> None:
    calls: dict[str, object] = {"refreshed": []}

    class _FakeRepo:
        def __init__(self, **kwargs):
            calls["init"] = kwargs

        def _load_keys_and_roles(self, create_keys=True):
            calls["load"] = create_keys

        def refresh_expiration_date(self, role_name, days=None):
            calls["refreshed"].append((role_name, days))  # type: ignore[union-attr]

        def publish_changes(self, private_key_dirs=None, **_):
            calls["publish"] = private_key_dirs

    fake_repo_mod = _types.ModuleType("eztuf.repo")
    fake_repo_mod.Repository = _FakeRepo  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "eztuf.repo", fake_repo_mod)

    keys = tmp_path / "keystore"
    keys.mkdir()
    repo_dir = tmp_path / "repo"
    _make_initialized_repo(repo_dir)

    result = EztufReleaser({"keys_dir": keys}).refresh_expiration(
        "MyApp", repo_dir, keys, roles=("timestamp", "snapshot"), days=45
    )

    assert result == repo_dir
    assert calls["refreshed"] == [("timestamp", 45), ("snapshot", 45)]
    assert calls["publish"] == [keys]
    assert calls["load"] is False


def test_refresh_expiration_raises_when_keys_dir_missing(tmp_path: Path) -> None:
    with pytest.raises(SigningKeyError):
        EztufReleaser().refresh_expiration(
            "MyApp", tmp_path / "repo", tmp_path / "absent"
        )


def test_refresh_expiration_raises_when_repo_not_initialized(tmp_path: Path) -> None:
    keys = tmp_path / "keystore"
    keys.mkdir()
    releaser = EztufReleaser({"keys_dir": keys})
    with pytest.raises(ReleaseError, match="not initialized"):
        releaser.refresh_expiration("MyApp", tmp_path / "repo", keys)


def test_get_releaser_name() -> None:
    assert EztufReleaser().get_releaser_name() == "Eztuf"


def test_init_keys_skips_when_repo_fully_initialized(tmp_path: Path) -> None:
    keys = tmp_path / "keystore"
    keys.mkdir()
    (keys / "root.pem").write_bytes(b"fake-key")
    repo_dir = tmp_path / "repo"
    _make_initialized_repo(repo_dir)

    result = EztufReleaser().init_keys("MyApp", repo_dir, keys)

    assert result is False


def test_init_keys_initializes_when_keys_present_but_metadata_missing(
    monkeypatch, tmp_path: Path
) -> None:
    """Keys exist but the repo metadata was never created (or was cleaned):
    init must (re)run initialize() instead of skipping."""
    calls: dict[str, Any] = {}

    class _FakeRepo:
        def __init__(self, **kwargs: object) -> None:
            calls["init"] = kwargs

        def save_config(self) -> None:
            calls["save_config"] = True

        def initialize(self, *, password_provider) -> None:
            calls["initialize"] = True

    fake_repo_mod = _types.ModuleType("eztuf.repo")
    fake_repo_mod.Repository = _FakeRepo  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "eztuf.repo", fake_repo_mod)

    keys = tmp_path / "keystore"
    keys.mkdir()
    (keys / "root.pem").write_bytes(b"fake-key")  # keys already present
    repo_dir = tmp_path / "repo"  # but no metadata/root.json

    result = EztufReleaser().init_keys("MyApp", repo_dir, keys)

    assert result is True
    assert calls.get("initialize") is True


def test_init_keys_raises_signing_key_error_when_keys_dir_not_creatable(
    monkeypatch, tmp_path: Path
) -> None:
    keys = tmp_path / "keystore"

    original_mkdir = Path.mkdir

    def _bad_mkdir(self: Path, **kwargs: Any) -> None:
        if self == keys:
            raise OSError("permission denied")
        original_mkdir(self, **kwargs)

    monkeypatch.setattr(Path, "mkdir", _bad_mkdir)
    with pytest.raises(SigningKeyError, match="keystore"):
        EztufReleaser().init_keys("MyApp", tmp_path / "repo", keys)


def test_init_keys_calls_eztuf_repository_and_returns_true(
    monkeypatch, tmp_path: Path
) -> None:
    calls: dict[str, Any] = {}

    class _FakeRepo:
        def __init__(self, **kwargs: object) -> None:
            calls["init"] = kwargs

        def save_config(self) -> None:
            calls["save_config"] = True

        def initialize(self, *, password_provider) -> None:
            calls["initialize"] = True

    fake_repo_mod = _types.ModuleType("eztuf.repo")
    fake_repo_mod.Repository = _FakeRepo  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "eztuf.repo", fake_repo_mod)

    keys = tmp_path / "keystore"
    repo_dir = tmp_path / "repo"

    result = EztufReleaser().init_keys("MyApp", repo_dir, keys)

    assert result is True
    assert calls.get("save_config") is True
    assert calls.get("initialize") is True


def test_init_keys_wraps_eztuf_exception_as_release_error(
    monkeypatch, tmp_path: Path
) -> None:
    class _BadRepo:
        def __init__(self, **_: object) -> None:
            pass

        def save_config(self) -> None:
            raise RuntimeError("disk full")

        def initialize(self, *, password_provider) -> None:
            pass

    fake_repo_mod = _types.ModuleType("eztuf.repo")
    fake_repo_mod.Repository = _BadRepo  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "eztuf.repo", fake_repo_mod)

    keys = tmp_path / "keystore"
    with pytest.raises(ReleaseError, match="disk full"):
        EztufReleaser().init_keys("MyApp", tmp_path / "repo", keys)
