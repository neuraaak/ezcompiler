from __future__ import annotations

import json
from pathlib import Path

import pytest

from ezcompiler.adapters._eztuf_releaser import EztufReleaser
from ezcompiler.shared.exceptions import ReleaseError, SigningKeyError


def _signed_targets(repo_dir: Path) -> dict:
    doc = json.loads((repo_dir / "metadata" / "targets.json").read_text("utf-8"))
    return doc["signed"]


def test_release_should_mark_the_archive_required(make_tuf_tree) -> None:
    repo_dir, _ = make_tuf_tree(["1.0.0", "1.0.1"], required=("1.0.1",))

    targets = _signed_targets(repo_dir)["targets"]

    assert targets["App-1.0.1.tar.gz"]["custom"]["tufup"]["required"] is True
    assert targets["App-1.0.0.tar.gz"]["custom"]["tufup"]["required"] is False


def test_release_should_skip_the_patch_when_asked(make_tuf_tree, tmp_path) -> None:
    repo_dir, keys_dir = make_tuf_tree(["1.0.0"])
    bundle = tmp_path / "nopatch-bundle"
    bundle.mkdir()
    (bundle / "app.exe").write_bytes(b"1.0.1" * 1000)

    EztufReleaser({"keys_dir": keys_dir}).release(
        bundle, "App", "1.0.1", repo_dir, patch=False
    )

    targets = _signed_targets(repo_dir)["targets"]
    assert "App-1.0.1.tar.gz" in targets
    assert "App-1.0.1.patch" not in targets
    assert not (repo_dir / "targets" / "App-1.0.1.patch").exists()


def test_remove_latest_should_drop_archive_and_patch_and_resign(
    make_tuf_tree,
) -> None:
    repo_dir, keys_dir = make_tuf_tree(["1.0.0", "1.0.1"])
    version_before = _signed_targets(repo_dir)["version"]

    removed = EztufReleaser({"keys_dir": keys_dir}).remove_latest(
        "App", repo_dir, keys_dir
    )

    signed = _signed_targets(repo_dir)
    assert removed == "1.0.1"
    assert sorted(signed["targets"]) == ["App-1.0.0.tar.gz"]
    assert signed["version"] == version_before + 1
    on_disk = sorted(p.name for p in (repo_dir / "targets").iterdir())
    assert on_disk == ["App-1.0.0.tar.gz"]


def test_remove_latest_should_return_the_raw_version_spelling(
    make_tuf_tree,
) -> None:
    repo_dir, keys_dir = make_tuf_tree(["1.0.0", "1.0.1-rc.1"])

    removed = EztufReleaser({"keys_dir": keys_dir}).remove_latest(
        "App", repo_dir, keys_dir
    )

    assert removed == "1.0.1-rc.1"


def test_remove_latest_should_allow_removing_the_only_version(
    make_tuf_tree,
) -> None:
    repo_dir, keys_dir = make_tuf_tree(["1.0.0"])

    removed = EztufReleaser({"keys_dir": keys_dir}).remove_latest(
        "App", repo_dir, keys_dir
    )

    assert removed == "1.0.0"
    assert _signed_targets(repo_dir)["targets"] == {}


def test_remove_latest_should_fail_when_nothing_to_remove(make_tuf_tree) -> None:
    repo_dir, keys_dir = make_tuf_tree([])

    releaser = EztufReleaser({"keys_dir": keys_dir})
    with pytest.raises(ReleaseError, match="No version to withdraw"):
        releaser.remove_latest("App", repo_dir, keys_dir)


def test_remove_latest_should_fail_without_keys(tmp_path: Path) -> None:
    with pytest.raises(SigningKeyError):
        EztufReleaser().remove_latest("App", tmp_path / "repo", tmp_path / "absent")


def test_remove_latest_should_fail_on_uninitialized_repo(tmp_path: Path) -> None:
    keys_dir = tmp_path / "keystore"
    keys_dir.mkdir()

    with pytest.raises(ReleaseError, match="not initialized"):
        EztufReleaser().remove_latest("App", tmp_path / "repo", keys_dir)


def _write_tufup_keystore(keys_dir: Path) -> None:
    """Write public key files in tufup's legacy layout (no ``keyid``)."""
    keys_dir.mkdir(parents=True)
    (keys_dir / "root").write_text("{}", encoding="utf-8")
    (keys_dir / "root.pub").write_text(
        '{"keytype": "ed25519", "scheme": "ed25519", '
        '"keyid_hash_algorithms": ["sha256", "sha512"], '
        '"keyval": {"public": "00"}}',
        encoding="utf-8",
    )


def test_should_ask_for_migration_when_keystore_uses_tufup_format(
    make_tuf_tree, tmp_path: Path
) -> None:
    repo_dir, _ = make_tuf_tree(["1.0.0"])
    legacy = tmp_path / "legacy_keys"
    _write_tufup_keystore(legacy)
    bundle = tmp_path / "bundle-2"
    bundle.mkdir()
    (bundle / "app.exe").write_bytes(b"2" * 100)
    releaser = EztufReleaser({"keys_dir": legacy})
    with pytest.raises(SigningKeyError, match="migrate-keys"):
        releaser.release(bundle, "App", "2.0.0", repo_dir)
    with pytest.raises(SigningKeyError, match="migrate-keys"):
        releaser.remove_latest("App", repo_dir, legacy)
    with pytest.raises(SigningKeyError, match="migrate-keys"):
        releaser.refresh_expiration("App", repo_dir, legacy)


def test_should_wrap_migration_errors_as_signing_key_error(tmp_path: Path) -> None:
    pytest.importorskip("eztuf")
    with pytest.raises(SigningKeyError, match="Key migration failed"):
        EztufReleaser().migrate_keys(tmp_path / "absent", tmp_path / "new")


def test_should_convert_tufup_keys_to_the_eztuf_format(tmp_path: Path) -> None:
    pytest.importorskip("eztuf")
    from cryptography.hazmat.primitives import serialization  # noqa: PLC0415
    from cryptography.hazmat.primitives.asymmetric.ed25519 import (  # noqa: PLC0415
        Ed25519PrivateKey,
    )

    raw = serialization.Encoding.Raw
    key = Ed25519PrivateKey.generate()
    seed = key.private_bytes(
        raw, serialization.PrivateFormat.Raw, serialization.NoEncryption()
    ).hex()
    public = key.public_key().public_bytes(raw, serialization.PublicFormat.Raw).hex()
    legacy = {
        "keytype": "ed25519",
        "scheme": "ed25519",
        "keyid_hash_algorithms": ["sha256", "sha512"],
    }
    source = tmp_path / "tufup_keys"
    source.mkdir()
    (source / "root").write_text(
        json.dumps({**legacy, "keyval": {"public": public, "private": seed}}),
        encoding="utf-8",
    )
    (source / "root.pub").write_text(
        json.dumps({**legacy, "keyval": {"public": public}}), encoding="utf-8"
    )

    converted = EztufReleaser().migrate_keys(source, tmp_path / "eztuf_keys")

    assert sorted(path.name for path in converted) == ["root", "root.pub"]
    target = tmp_path / "eztuf_keys"
    assert (target / "root").read_text(encoding="utf-8").startswith("-----BEGIN")
    assert "keyid" in json.loads((target / "root.pub").read_text(encoding="utf-8"))


# ///////////////////////////////////////////////////////////////
# REPOSITORY CONFIG MIGRATION
# ///////////////////////////////////////////////////////////////


@pytest.fixture
def tufup_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A .tufup-repo-config as tufup 0.10 wrote it, in the current directory."""
    pytest.importorskip("eztuf")
    monkeypatch.chdir(tmp_path)
    roles = ("root", "targets", "snapshot", "timestamp")
    config = {
        "app_name": "App",
        "app_version_attr": None,
        "binary_diff": None,
        "encrypted_keys": [],
        "expiration_days": dict.fromkeys(roles, 365),
        "key_map": {role: [role] for role in roles},
        "keys_dir": ".tufup/keystore",
        "repo_dir": "repo",
        "thresholds": dict.fromkeys(roles, 1),
    }
    path = tmp_path / ".tufup-repo-config"
    path.write_text(json.dumps(config, sort_keys=True, indent=4), encoding="utf-8")
    return path


def test_migrate_config_should_convert_the_tufup_settings(tufup_config: Path) -> None:
    from eztuf.repo import Repository  # noqa: PLC0415

    original = tufup_config.read_text(encoding="utf-8")
    with pytest.raises(ValueError, match="binary_diff"):
        Repository.load_config()

    backup = EztufReleaser().migrate_config(Path(".tufup/keystore-v5"))

    expected = json.loads(original)
    del expected["binary_diff"]
    expected["keys_dir"] = ".tufup/keystore-v5"
    assert Repository.load_config() == expected
    assert backup is not None
    assert backup.name == ".tufup-repo-config.bak"
    assert backup.read_text(encoding="utf-8") == original


def test_migrate_config_should_let_the_first_release_succeed(
    tufup_config: Path, make_tuf_tree, tmp_path: Path
) -> None:
    """Without the conversion, eztuf fails after it signed the new metadata."""
    legacy = tufup_config.read_text(encoding="utf-8")
    repo_dir, keys_dir = make_tuf_tree(["1.0.0"])
    tufup_config.write_text(legacy, encoding="utf-8")
    bundle = tmp_path / "next-bundle"
    bundle.mkdir()
    (bundle / "app.exe").write_bytes(b"2" * 1000)

    EztufReleaser().migrate_config(keys_dir)
    EztufReleaser({"keys_dir": keys_dir}).release(bundle, "App", "2.0.0", repo_dir)

    assert "App-2.0.0.tar.gz" in _signed_targets(repo_dir)["targets"]


def test_migrate_config_should_run_once(tufup_config: Path) -> None:
    keys_dir = Path(".tufup/keystore-v5")
    EztufReleaser().migrate_config(keys_dir)
    converted = tufup_config.read_text(encoding="utf-8")

    assert EztufReleaser().migrate_config(keys_dir) is None
    assert tufup_config.read_text(encoding="utf-8") == converted


def test_migrate_config_should_skip_a_missing_file(tmp_path: Path, monkeypatch) -> None:
    pytest.importorskip("eztuf")
    monkeypatch.chdir(tmp_path)

    assert EztufReleaser().migrate_config(tmp_path / "keys") is None
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("content", ["{not json", "[]", '{"app_name": ""}'])
def test_migrate_config_should_leave_an_invalid_file_untouched(
    tufup_config: Path, content: str
) -> None:
    tufup_config.write_text(content, encoding="utf-8")

    with pytest.raises(ReleaseError, match="Cannot convert"):
        EztufReleaser().migrate_config(Path("keys"))

    assert tufup_config.read_text(encoding="utf-8") == content
    assert not tufup_config.with_name(".tufup-repo-config.bak").exists()


def test_migrate_config_should_never_overwrite_a_backup(tufup_config: Path) -> None:
    backup = tufup_config.with_name(".tufup-repo-config.bak")
    backup.write_text("first", encoding="utf-8")
    original = tufup_config.read_text(encoding="utf-8")

    with pytest.raises(ReleaseError, match="backup already exists"):
        EztufReleaser().migrate_config(Path("keys"))

    assert backup.read_text(encoding="utf-8") == "first"
    assert tufup_config.read_text(encoding="utf-8") == original


def test_sign_with_encrypted_targets_key(tmp_path: Path, monkeypatch) -> None:
    repo = pytest.importorskip("eztuf.repo")
    monkeypatch.chdir(tmp_path)
    keys = tmp_path / "keys"
    keys.mkdir()
    path = repo.Keys(dir_path=keys).private_key_path("targets")
    repo.Keys.create_key_pair(path, encrypted=True, password="test")
    prompts = []
    monkeypatch.setattr(
        "getpass.getpass", lambda prompt: prompts.append(prompt) or "test"
    )
    releaser = EztufReleaser({"keys_dir": keys})
    repo_dir = tmp_path / "repo"
    releaser.init_keys("App", repo_dir, keys)
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    (bundle / "app.exe").write_bytes(b"test")
    releaser.release(bundle, "App", "1.0.0", repo_dir)
    assert "App-1.0.0.tar.gz" in _signed_targets(repo_dir)["targets"]
    assert prompts
    assert all(path.name in prompt for prompt in prompts)
