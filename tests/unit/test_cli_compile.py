from __future__ import annotations

from pathlib import Path

import pytest
from rich.text import Text
from typer.testing import CliRunner

from ezcompiler.interfaces.cli_interface import main
from ezcompiler.shared import CompilerConfig


def _cfg(tmp_path: Path) -> CompilerConfig:
    (tmp_path / "main.py").write_text("# m", encoding="utf-8")
    return CompilerConfig(
        version="1.0.0",
        project_name="MyApp",
        main_file=str(tmp_path / "main.py"),
        include_files={"files": [], "folders": []},
        output_folder=tmp_path / "dist",
    )


def _tuf_cfg(tmp_path: Path) -> CompilerConfig:
    (tmp_path / "main.py").write_text("# m", encoding="utf-8")
    return CompilerConfig(
        version="1.0.0",
        project_name="MyApp",
        main_file=str(tmp_path / "main.py"),
        include_files={"files": [], "folders": []},
        output_folder=tmp_path / "dist",
        tuf_enabled=True,
        repo_public_url="https://h/update/",
    )


def test_compile_delegates_to_run_pipeline(monkeypatch, tmp_path: Path) -> None:
    calls: list[dict] = []

    monkeypatch.setattr(
        "ezcompiler.interfaces.cli_interface.ConfigService.build_compiler_config",
        staticmethod(lambda **_kw: _cfg(tmp_path)),
    )
    monkeypatch.setattr(
        "ezcompiler.interfaces.python_api.EzCompiler.run_pipeline",
        lambda _self, **kw: calls.append(kw),
    )

    runner = CliRunner()
    result = runner.invoke(main, ["compile", "--skip-installer", "--skip-release"])

    assert result.exit_code == 0, result.output
    assert len(calls) == 1
    assert calls[0]["skip_installer"] is True
    assert calls[0]["skip_release"] is True
    assert calls[0]["skip_zip"] is False


def test_compile_error_exits_1(monkeypatch, tmp_path: Path) -> None:
    from ezcompiler.shared.exceptions import CompilationError

    monkeypatch.setattr(
        "ezcompiler.interfaces.cli_interface.ConfigService.build_compiler_config",
        staticmethod(lambda **_kw: _cfg(tmp_path)),
    )
    monkeypatch.setattr(
        "ezcompiler.interfaces.python_api.EzCompiler.run_pipeline",
        lambda _self, **_kw: (_ for _ in ()).throw(CompilationError("boom")),
    )

    runner = CliRunner()
    result = runner.invoke(main, ["compile"])

    assert result.exit_code == 1


def test_should_forward_skip_build_when_flag_given(monkeypatch, tmp_path: Path) -> None:
    calls: list[dict] = []

    monkeypatch.setattr(
        "ezcompiler.interfaces.cli_interface.ConfigService.build_compiler_config",
        staticmethod(lambda **_kw: _cfg(tmp_path)),
    )
    monkeypatch.setattr(
        "ezcompiler.interfaces.python_api.EzCompiler.run_pipeline",
        lambda _self, **kw: calls.append(kw),
    )

    runner = CliRunner()
    result = runner.invoke(main, ["compile", "--skip-build"])

    assert result.exit_code == 0, result.output
    assert calls[0]["skip_build"] is True


def test_should_default_skip_build_to_false(monkeypatch, tmp_path: Path) -> None:
    calls: list[dict] = []

    monkeypatch.setattr(
        "ezcompiler.interfaces.cli_interface.ConfigService.build_compiler_config",
        staticmethod(lambda **_kw: _cfg(tmp_path)),
    )
    monkeypatch.setattr(
        "ezcompiler.interfaces.python_api.EzCompiler.run_pipeline",
        lambda _self, **kw: calls.append(kw),
    )

    result = CliRunner().invoke(main, ["compile"])

    assert result.exit_code == 0, result.output
    assert calls[0]["skip_build"] is False


def test_compile_should_forward_required(monkeypatch, tmp_path: Path) -> None:
    calls: list[dict] = []
    monkeypatch.setattr(
        "ezcompiler.interfaces.cli_interface.ConfigService.build_compiler_config",
        staticmethod(lambda **_kw: _tuf_cfg(tmp_path)),
    )
    monkeypatch.setattr(
        "ezcompiler.interfaces.python_api.EzCompiler.run_pipeline",
        lambda _self, **kw: calls.append(kw),
    )

    result = CliRunner().invoke(main, ["compile", "--required"])

    assert result.exit_code == 0, result.output
    assert calls[0]["required"] is True


def test_compile_should_default_required_to_false(monkeypatch, tmp_path: Path) -> None:
    calls: list[dict] = []
    monkeypatch.setattr(
        "ezcompiler.interfaces.cli_interface.ConfigService.build_compiler_config",
        staticmethod(lambda **_kw: _tuf_cfg(tmp_path)),
    )
    monkeypatch.setattr(
        "ezcompiler.interfaces.python_api.EzCompiler.run_pipeline",
        lambda _self, **kw: calls.append(kw),
    )

    result = CliRunner().invoke(main, ["compile"])

    assert result.exit_code == 0, result.output
    assert calls[0]["required"] is False


@pytest.mark.parametrize(("args", "tuf"), [(["--skip-release"], True), ([], False)])
@pytest.mark.parametrize("color", [False, True])
def test_compile_should_refuse_required_without_release_stage(
    monkeypatch, tmp_path: Path, args: list[str], tuf: bool, color: bool
) -> None:
    monkeypatch.setattr("typer.rich_utils.FORCE_TERMINAL", color)
    monkeypatch.delenv("NO_COLOR", raising=False)
    monkeypatch.setenv("TERM", "xterm-256color")
    calls: list[dict] = []
    cfg = _tuf_cfg(tmp_path) if tuf else _cfg(tmp_path)
    monkeypatch.setattr(
        "ezcompiler.interfaces.cli_interface.ConfigService.build_compiler_config",
        staticmethod(lambda **_kw: cfg),
    )
    monkeypatch.setattr(
        "ezcompiler.interfaces.python_api.EzCompiler.run_pipeline",
        lambda _self, **kw: calls.append(kw),
    )

    result = CliRunner().invoke(main, ["compile", "--required", *args], color=color)

    assert result.exit_code == 2
    assert ("\x1b[" in result.output) == color
    assert "--required" in Text.from_ansi(result.output).plain
    assert calls == []
