from __future__ import annotations

import shutil
import stat
from pathlib import Path
from typing import Any

import pytest

from ezcompiler import CompilerConfig
from ezcompiler.adapters._disk_uploader import DiskUploader
from ezcompiler.services import UploaderService
from ezcompiler.shared.exceptions import ConfigurationError, UploadError


@pytest.fixture
def source(tmp_path: Path) -> Path:
    folder = tmp_path / "out" / "release"
    folder.mkdir(parents=True)
    (folder / "App.zip").write_bytes(b"zip")
    return folder


@pytest.mark.parametrize("overwrite", [True, False])
def test_upload_should_keep_a_folder_already_in_place(
    source: Path, monkeypatch: pytest.MonkeyPatch, overwrite: bool
) -> None:
    monkeypatch.chdir(source.parent)

    DiskUploader({"overwrite": overwrite}).upload(source, "release")

    assert (source / "App.zip").read_bytes() == b"zip"


def test_upload_should_refuse_a_destination_holding_the_source(source: Path) -> None:
    uploader = DiskUploader()

    with pytest.raises(UploadError, match="contains the folder to upload"):
        uploader.upload(source, str(source.parent))

    assert (source / "App.zip").read_bytes() == b"zip"


def test_upload_should_replace_another_destination(
    source: Path, tmp_path: Path
) -> None:
    dest = tmp_path / "share" / "release"
    dest.mkdir(parents=True)
    (dest / "old.zip").write_bytes(b"old")

    DiskUploader().upload(source, str(dest))

    assert [p.name for p in dest.iterdir()] == ["App.zip"]


# merge mode ----------------------------------------------------------


def test_merge_should_keep_the_files_the_source_does_not_hold(
    source: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dest = tmp_path / "share" / "release"
    (dest / "other").mkdir(parents=True)
    (dest / "other" / "notes.txt").write_bytes(b"notes")
    (dest / "App.zip").write_bytes(b"old")
    (source / "sub").mkdir()
    (source / "sub" / "a.txt").write_bytes(b"a")
    monkeypatch.setattr(shutil, "rmtree", lambda *_, **__: pytest.fail("deleted"))

    DiskUploader({"mode": "merge"}).upload(source, str(dest))

    assert (dest / "App.zip").read_bytes() == b"zip"
    assert (dest / "sub" / "a.txt").read_bytes() == b"a"
    assert (dest / "other" / "notes.txt").read_bytes() == b"notes"


@pytest.mark.parametrize("preserve", [True, False])
def test_merge_should_overwrite_a_read_only_file(
    source: Path, tmp_path: Path, preserve: bool
) -> None:
    """OneDrive and Teams set the attribute on files they synchronise."""
    dest = tmp_path / "share"
    dest.mkdir()
    target = dest / "App.zip"
    target.write_bytes(b"old")
    target.chmod(stat.S_IREAD)

    uploader = DiskUploader({"mode": "merge", "preserve_permissions": preserve})
    uploader.upload(source, str(dest))

    assert target.read_bytes() == b"zip"
    assert target.stat().st_mode & stat.S_IWRITE


def test_file_upload_should_overwrite_a_read_only_file(
    source: Path, tmp_path: Path
) -> None:
    dest = tmp_path / "share"
    dest.mkdir()
    (dest / "App.zip").write_bytes(b"old")
    (dest / "App.zip").chmod(stat.S_IREAD)

    DiskUploader().upload(source / "App.zip", str(dest))

    assert (dest / "App.zip").read_bytes() == b"zip"


def test_merge_should_copy_archives_before_the_metadata_announcing_them(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tree = tmp_path / "tree"
    for name in (
        "metadata/timestamp.json",
        "metadata/snapshot.json",
        "metadata/targets.json",
        "targets/App-1.0.0.tar.gz",
        "withdrawn.json",
    ):
        (tree / name).parent.mkdir(parents=True, exist_ok=True)
        (tree / name).write_bytes(b"x")
    copied: list[str] = []
    real_copy = shutil.copy2

    def _spy(src: Path, dst: Path) -> None:
        copied.append(src.name)
        real_copy(src, dst)

    monkeypatch.setattr(shutil, "copy2", _spy)

    DiskUploader({"mode": "merge"}).upload(tree, str(tmp_path / "share"))

    assert copied[:2] == ["App-1.0.0.tar.gz", "withdrawn.json"]
    assert copied[-1] == "timestamp.json"


def test_uploader_should_refuse_an_unknown_mode() -> None:
    with pytest.raises(UploadError, match="'merge' or 'replace'"):
        DiskUploader({"mode": "sync"})


# configuration -------------------------------------------------------


def _cfg(tmp_path: Path, **kwargs: Any) -> CompilerConfig:
    (tmp_path / "main.py").write_text("# m", encoding="utf-8")
    return CompilerConfig(
        version="1.0.0",
        project_name="App",
        main_file=str(tmp_path / "main.py"),
        include_files={"files": [], "folders": []},
        output_folder=tmp_path / "dist",
        **kwargs,
    )


@pytest.mark.parametrize(
    ("settings", "override", "kept"),
    [
        ({}, None, True),
        ({"disk_upload_mode": "replace"}, None, False),
        ({"disk_upload_mode": "replace"}, {"mode": "merge"}, True),
    ],
)
def test_publication_should_follow_disk_upload_mode(
    source: Path,
    tmp_path: Path,
    settings: dict[str, Any],
    override: dict[str, Any] | None,
    kept: bool,
) -> None:
    share = tmp_path / "share"
    metadata = tmp_path / "repo" / "metadata"
    metadata.mkdir(parents=True)
    (metadata / "root.json").write_bytes(b"{}")
    others = [share / "update" / "x.txt", share / "release" / "x.txt"]
    for other in others:
        other.parent.mkdir(parents=True)
        other.write_bytes(b"x")
    cfg = _cfg(tmp_path, tuf_repo_dir=tmp_path / "repo", **settings)

    UploaderService.upload_tuf_repo(
        cfg, tmp_path / "repo", "disk", str(share), override
    )
    UploaderService.upload_release_zip(cfg, source, "disk", str(share), override)

    assert (share / "update" / "metadata" / "root.json").is_file()
    assert (share / "release" / "App.zip").is_file()
    assert [other.exists() for other in others] == [kept, kept]


def test_config_should_refuse_an_unknown_disk_upload_mode(tmp_path: Path) -> None:
    with pytest.raises(ConfigurationError, match="disk_upload_mode"):
        _cfg(tmp_path, disk_upload_mode="sync")


def test_config_should_round_trip_disk_upload_mode(tmp_path: Path) -> None:
    data = _cfg(tmp_path, disk_upload_mode="replace").to_dict()

    assert data["upload"]["disk_upload_mode"] == "replace"
    assert CompilerConfig.from_dict(data).disk_upload_mode == "replace"
