"""Fixed names and pruning of a release published to a folder."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from ezcompiler import CompilerConfig
from ezcompiler.services import PipelineService
from ezcompiler.services.publish_service import PublishService
from ezcompiler.shared._installer_config import InstallerConfig
from ezcompiler.shared.exceptions import ConfigurationError


def _config(tmp_path: Path, version: str = "1.10.0", **kwargs: Any) -> CompilerConfig:
    main = tmp_path / "main.py"
    main.write_text("# main", encoding="utf-8")
    return CompilerConfig(
        version=version,
        project_name="App",
        main_file=str(main),
        include_files={"files": [], "folders": []},
        output_folder=tmp_path / "dist" / "App",
        installer=InstallerConfig(enabled=True),
        **kwargs,
    )


def _publish(cfg: CompilerConfig, folder: Path) -> list[str]:
    """Build stand-ins for the artifacts, publish them, list the folder."""
    zip_path = cfg.zip_file_path
    zip_path.parent.mkdir(parents=True, exist_ok=True)
    zip_path.write_bytes(cfg.version.encode())
    PipelineService.record_zip_identity(cfg)
    installer = PipelineService._installer_exe_path(cfg)
    assert installer is not None
    installer.parent.mkdir(exist_ok=True)
    installer.write_bytes(cfg.version.encode())

    PublishService.publish_release(cfg, [], tag="", title="", destination=str(folder))
    return sorted(p.name for p in (folder / "release").iterdir())


def _fill(folder: Path, *names: str) -> None:
    (folder / "release").mkdir(parents=True, exist_ok=True)
    for name in names:
        (folder / "release" / name).write_bytes(b"old")


def test_should_publish_no_alias_and_delete_nothing_by_default(tmp_path: Path) -> None:
    share = tmp_path / "share"
    _fill(share, "App-1.0.0-setup.exe")

    assert _publish(_config(tmp_path), share) == [
        "App-1.0.0-setup.exe",
        "App-1.10.0-setup.exe",
        "App.zip",
    ]


def test_alias_should_follow_the_last_published_version(tmp_path: Path) -> None:
    share = tmp_path / "share"
    _publish(_config(tmp_path, "1.0.0", release_latest_alias=True), share)

    names = _publish(_config(tmp_path, "1.1.0", release_latest_alias=True), share)

    assert names == [
        "App-1.0.0-setup.exe",
        "App-1.1.0-setup.exe",
        "App-latest-setup.exe",
        "App-latest.zip",
        "App.zip",
    ]
    for alias in ("App-latest-setup.exe", "App-latest.zip"):
        assert (share / "release" / alias).read_bytes() == b"1.1.0"


def test_should_keep_the_highest_versions(tmp_path: Path) -> None:
    share = tmp_path / "share"
    # 1.9.0 is above 1.2.0 as a version, not as a string.
    _fill(
        share,
        "App-1.2.0-setup.exe",
        "App-1.2.0.zip",
        "App-1.9.0-setup.exe",
        "App-1.9.0.zip",
    )

    names = _publish(_config(tmp_path, release_keep=2), share)

    assert names == [
        "App-1.10.0-setup.exe",
        "App-1.9.0-setup.exe",
        "App-1.9.0.zip",
        "App.zip",
    ]


def test_should_keep_the_published_version_below_a_higher_one(tmp_path: Path) -> None:
    share = tmp_path / "share"
    _fill(share, "App-2.0.0-setup.exe", "App-3.0.0-setup.exe")

    names = _publish(_config(tmp_path, release_keep=2), share)

    assert names == ["App-1.10.0-setup.exe", "App-3.0.0-setup.exe", "App.zip"]


def test_should_only_delete_the_artifacts_of_the_project(tmp_path: Path) -> None:
    share = tmp_path / "share"
    foreign = [
        "App-1.0.0-notes.txt",
        "App-Tools-1.0.0-setup.exe",
        "App-latest-old.zip",
        "MyApp-1.0.0-setup.exe",
        "readme.zip",
    ]
    _fill(share, "App-1.0.0-setup.exe", *foreign)
    (share / "release" / "App-0.9.0.zip").mkdir()

    names = _publish(
        _config(tmp_path, release_keep=1, release_latest_alias=True), share
    )

    assert set(names) == {
        *foreign,
        "App-0.9.0.zip",
        "App-1.10.0-setup.exe",
        "App-latest-setup.exe",
        "App-latest.zip",
        "App.zip",
    }


def test_should_delete_a_read_only_installer(tmp_path: Path) -> None:
    share = tmp_path / "share"
    _fill(share, "App-1.0.0-setup.exe")
    (share / "release" / "App-1.0.0-setup.exe").chmod(0o444)

    names = _publish(_config(tmp_path, release_keep=1), share)

    assert names == ["App-1.10.0-setup.exe", "App.zip"]


def test_should_not_fail_on_an_installer_in_use(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    share = tmp_path / "share"
    _fill(share, "App-1.0.0-setup.exe")

    with (
        patch.object(Path, "unlink", side_effect=PermissionError("in use")),
        caplog.at_level(logging.WARNING),
    ):
        names = _publish(_config(tmp_path, release_keep=1), share)

    assert "App-1.0.0-setup.exe" in names
    assert "App-1.10.0-setup.exe" in names
    assert "not deleted" in caplog.text


@pytest.mark.parametrize(
    ("settings", "message"),
    [
        ({"release_keep": -1}, "whole number"),
        ({"release_keep": True}, "whole number"),
        ({"release_latest_alias": "yes"}, "true or false"),
        (
            {"release_keep": 1, "release_destination": "r2", "release_endpoint": "b/p"},
            "requires release_destination='disk'",
        ),
        (
            {"release_latest_alias": True, "release_destination": "github"},
            "does not apply",
        ),
    ],
)
def test_should_refuse_a_setting_that_cannot_apply(
    settings: dict[str, Any], message: str, tmp_path: Path
) -> None:
    with pytest.raises(ConfigurationError, match=message):
        _config(tmp_path, **settings)


def test_settings_should_survive_a_round_trip(tmp_path: Path) -> None:
    cfg = _config(tmp_path, release_latest_alias=True, release_keep=2)

    again = CompilerConfig.from_dict(cfg.to_dict())

    assert (again.release_latest_alias, again.release_keep) == (True, 2)
