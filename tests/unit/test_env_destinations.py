"""Environment variables in disk destinations and in the client update URL."""

from __future__ import annotations

import os
import runpy
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from typer.testing import CliRunner

from ezcompiler import CompilerConfig
from ezcompiler.interfaces.cli_interface import main as cli
from ezcompiler.services import UploaderService
from ezcompiler.services.updater_service import UpdaterService
from ezcompiler.shared.exceptions import (
    ConfigurationError,
    UpdaterConfigError,
    UploadError,
)
from ezcompiler.utils import expand_env_vars


def _config(tmp_path: Path, **kwargs: Any) -> CompilerConfig:
    main = tmp_path / "main.py"
    main.write_text("# main", encoding="utf-8")
    repo = tmp_path / "repo"
    (repo / "metadata").mkdir(parents=True, exist_ok=True)
    (repo / "metadata" / "root.json").write_text("{}", encoding="utf-8")
    return CompilerConfig(
        version="1.0.0",
        project_name="App",
        main_file=str(main),
        include_files={"files": [], "folders": []},
        output_folder=tmp_path / "dist" / "App",
        tuf_enabled=True,
        tuf_repo_dir=repo,
        **kwargs,
    )


# expansion -----------------------------------------------------------


@pytest.mark.parametrize("reference", ["%EZ_ROOT%", "$EZ_ROOT", "${EZ_ROOT}"])
def test_should_expand_every_syntax_on_every_platform(
    reference: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("EZ_ROOT", "/shared $HOME")

    # The value is not expanded again; the apostrophe changes nothing.
    assert expand_env_vars(f"{reference}/L'app") == "/shared $HOME/L'app"


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("//server/c$/apps", "//server/c$/apps"),
        ("C:/50% off/apps", "C:/50% off/apps"),
        ("C:/$$cache/100%%", "C:/$cache/100%"),
        ("", ""),
    ],
)
def test_should_keep_literal_characters(path: str, expected: str) -> None:
    assert expand_env_vars(path) == expected


@pytest.mark.parametrize("value", [None, ""])
def test_should_refuse_a_variable_without_a_value(
    value: str | None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("EZ_ROOT", raising=False)
    if value is not None:
        monkeypatch.setenv("EZ_ROOT", value)

    with pytest.raises(ConfigurationError, match="'EZ_ROOT' is not set"):
        expand_env_vars("%EZ_ROOT%/apps")


# publication ---------------------------------------------------------


def test_should_publish_both_trees_to_the_expanded_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("EZ_ROOT", str(tmp_path / "share"))
    cfg = _config(
        tmp_path, repo_endpoint="%EZ_ROOT%/app", release_endpoint="$EZ_ROOT/app"
    )
    release = tmp_path / "out"
    release.mkdir()
    (release / "App.zip").write_bytes(b"zip")

    UploaderService.upload_release(cfg, tmp_path / "repo", release)

    published = tmp_path / "share" / "app"
    assert (published / "update" / "metadata" / "root.json").is_file()
    assert (published / "release" / "App.zip").is_file()


def test_should_not_publish_when_the_variable_is_undefined(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("EZ_ROOT", raising=False)
    monkeypatch.chdir(tmp_path)
    cfg = _config(tmp_path, repo_endpoint="%EZ_ROOT%/app")
    before = sorted(os.listdir(tmp_path))

    with pytest.raises(UploadError, match="'EZ_ROOT' is not set"):
        UploaderService.upload_tuf_repo(cfg, tmp_path / "repo", "disk", None, None)

    assert sorted(os.listdir(tmp_path)) == before


def test_should_not_expand_a_server_url(tmp_path: Path) -> None:
    with patch(
        "ezcompiler.services.uploader_service.UploaderFactory.create_uploader"
    ) as create:
        UploaderService.upload(tmp_path, "server", "https://host/a%20b/$x")

    create.return_value.upload.assert_called_once_with(
        source_path=tmp_path, destination="https://host/a%20b/$x"
    )


def test_recap_should_show_the_expanded_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("EZ_ROOT", "expanded-root")
    cfg = _config(tmp_path, repo_endpoint="%EZ_ROOT%/app")

    with (
        patch(
            "ezcompiler.interfaces.cli_interface.ConfigService.build_compiler_config",
            return_value=cfg,
        ),
        patch(
            "ezcompiler.interfaces.cli_interface.TufService.read_tree_version",
            return_value="1.0.0",
        ),
        patch("ezcompiler.interfaces.cli_interface.PublishService") as publish,
    ):
        result = CliRunner().invoke(
            cli, ["publish", "update", "--allow-stale"], input="n\n"
        )

    assert "expanded-root" in result.output
    publish.publish_update.assert_not_called()


# client update URL ---------------------------------------------------


def _update_url(cfg: CompilerConfig, tmp_path: Path) -> str:
    """UPDATE_URL as the generated settings.py computes it on this machine."""
    out = tmp_path / "updater"
    UpdaterService.generate(cfg, out)
    return runpy.run_path(str(out / "settings.py"))["UPDATE_URL"]


def test_client_should_resolve_its_url_at_runtime(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("EZ_ROOT", raising=False)
    cfg = _config(
        tmp_path,
        repo_endpoint="%EZ_ROOT%/Apps/my app",
        tuf_update_url_env="EZ_ROOT",
        tuf_update_url_path="Apps\\my app/",
    )
    # Generated on a machine without the variable, run on another one.
    UpdaterService.generate(cfg, tmp_path / "updater")
    monkeypatch.setenv("EZ_ROOT", str(tmp_path))

    expected = (tmp_path / "Apps" / "my app" / "update").as_uri()
    assert _update_url(cfg, tmp_path) == expected


@pytest.mark.parametrize("value", [None, "", "relative/folder"])
def test_client_url_should_be_empty_without_a_usable_root(
    value: str | None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("EZ_ROOT", raising=False)
    if value is not None:
        monkeypatch.setenv("EZ_ROOT", value)
    cfg = _config(tmp_path, tuf_update_url_env="EZ_ROOT")

    assert _update_url(cfg, tmp_path) == ""


def test_should_refuse_a_client_url_fixed_from_a_variable(tmp_path: Path) -> None:
    cfg = _config(tmp_path, repo_endpoint="%EZ_ROOT%/app")

    with pytest.raises(UpdaterConfigError, match="tuf_update_url_env"):
        UpdaterService.generate(cfg, tmp_path / "updater")


@pytest.mark.parametrize(
    ("settings", "message"),
    [
        ({"tuf_update_url_env": "%ROOT%"}, "without % or"),
        ({"tuf_update_url_path": "app"}, "requires tuf_update_url_env"),
        (
            {"tuf_update_url_env": "ROOT", "tuf_update_url_path": "/app"},
            "relative path",
        ),
        (
            {"tuf_update_url_env": "ROOT", "tuf_update_url_path": "C:\\app"},
            "relative path",
        ),
        (
            {
                "tuf_update_url_env": "ROOT",
                "repo_destination": "server",
                "repo_endpoint": "https://host",
                "repo_public_url": "https://host",
            },
            "requires repo_destination",
        ),
    ],
)
def test_should_refuse_an_invalid_client_setting(
    settings: dict[str, str], message: str, tmp_path: Path
) -> None:
    with pytest.raises(ConfigurationError, match=message):
        _config(tmp_path, **settings)


def test_client_settings_should_survive_a_round_trip(tmp_path: Path) -> None:
    cfg = _config(
        tmp_path, tuf_update_url_env="EZ_ROOT", tuf_update_url_path="Apps/app"
    )

    again = CompilerConfig.from_dict(cfg.to_dict())

    assert again.tuf_update_url_env == "EZ_ROOT"
    assert again.tuf_update_url_path == "Apps/app"
