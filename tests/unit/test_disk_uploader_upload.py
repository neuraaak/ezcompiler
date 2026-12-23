from __future__ import annotations

from pathlib import Path

import pytest

from ezcompiler.adapters._disk_uploader import DiskUploader
from ezcompiler.shared.exceptions import UploadError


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
