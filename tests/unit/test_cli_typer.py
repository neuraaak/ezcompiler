"""CLI compatibility checks for the Typer migration."""

from pathlib import Path

import pytest
import yaml
from typer.testing import CliRunner

from ezcompiler import __version__
from ezcompiler.interfaces.cli_interface import main


def test_should_report_version_without_initializing_logging(monkeypatch) -> None:
    def unexpected_init(*_args, **_kwargs):
        pytest.fail("--version must exit before initializing logging")

    monkeypatch.setattr("ezplog.Ezpl", unexpected_init)
    result = CliRunner().invoke(main, ["--version"])
    assert result.exit_code == 0
    assert result.output.strip() == f"EzCompiler, version {__version__}"


@pytest.mark.parametrize(
    "command",
    [
        ["generate", "build"],
        ["compile"],
        ["upload"],
        ["publish", "release"],
        ["publish", "update"],
        ["tuf", "init"],
        ["tuf", "refresh"],
        ["tuf", "status"],
        ["tuf", "remove-latest"],
        ["release", "init"],
        ["release", "refresh"],
        ["updater", "generate"],
    ],
)
def test_should_reject_missing_config_before_running_command(command, tmp_path) -> None:
    result = CliRunner().invoke(
        main, [*command, "--config", str(tmp_path / "missing.yaml")]
    )
    assert result.exit_code == 2
    assert "does not exist" in result.output


@pytest.mark.parametrize(
    "command",
    [
        ["compile", "--pyproject"],
        ["generate", "config", "--from-pyproject"],
        ["generate", "build", "--from-pyproject"],
    ],
)
def test_should_reject_missing_pyproject_before_running_command(command, tmp_path):
    result = CliRunner().invoke(main, [*command, str(tmp_path / "pyproject.toml")])
    assert result.exit_code == 2
    assert "does not exist" in result.output


@pytest.mark.parametrize(
    "args",
    [
        ["compile", "--compiler", "unknown"],
        ["generate", "config", "--format", "unknown"],
        ["publish", "release", "--release-destination", "unknown"],
    ],
)
def test_should_reject_invalid_choice_before_running_command(args):
    result = CliRunner().invoke(main, args)
    assert result.exit_code == 2
    assert "unknown" in result.output


def test_should_keep_repeated_options_and_defaults_when_generating_config(
    tmp_path: Path,
) -> None:
    result = CliRunner().invoke(
        main,
        [
            "generate",
            "config",
            "-n",
            "MyApp",
            "-out",
            str(tmp_path),
            "-f",
            "one.txt",
            "-f",
            "two.txt",
            "-p",
            "json",
            "-p",
            "xml",
        ],
    )
    assert result.exit_code == 0, result.output
    config = yaml.safe_load((tmp_path / "ezcompiler.yaml").read_text(encoding="utf-8"))
    assert config["include_files"]["files"] == ["one.txt", "two.txt"]
    assert config["packages"] == ["json", "xml"]
    assert config["compilation"]["console"] is True


def test_should_require_template_type_when_generating_template() -> None:
    result = CliRunner().invoke(main, ["generate", "template"])
    assert result.exit_code == 2
    assert "--type" in result.output


def test_should_accept_case_insensitive_format_when_initializing(tmp_path) -> None:
    result = CliRunner().invoke(
        main, ["init", "JSON", "-o", str(tmp_path)], input="MyApp\n\n\n\n\n\n"
    )
    assert result.exit_code == 0, result.output
    assert (tmp_path / "ezcompiler.json").is_file()
