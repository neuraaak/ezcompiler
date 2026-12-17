"""CLI compatibility checks for the Typer migration."""

import logging
import re
import webbrowser
from pathlib import Path

import pytest
import yaml
from rich.text import Text
from typer.testing import CliRunner

from ezcompiler import __version__
from ezcompiler.interfaces.cli_interface import main
from ezcompiler.shared.exceptions import ConfigurationError


def _plain(output: str) -> str:
    """CLI output without the Rich error box, whitespace collapsed.

    Rich wraps the box to the terminal width, so a long path can split a
    message across lines.
    """
    return " ".join(re.sub(r"[│╭╮╰╯─]", " ", output).split())


def test_should_preserve_traceback_when_command_logs_configuration_error(
    monkeypatch, caplog
) -> None:
    def fail_config(**_kwargs):
        raise ConfigurationError("Invalid configuration")

    monkeypatch.setattr("ezplog.Ezpl", lambda: None)
    monkeypatch.setattr(
        "ezcompiler.interfaces.cli_interface.ConfigService.build_compiler_config",
        fail_config,
    )
    with caplog.at_level(logging.ERROR, logger="ezcompiler.interfaces.cli_interface"):
        result = CliRunner().invoke(main, ["compile"])

    assert result.exit_code == 1
    record = next(
        r for r in caplog.records if r.getMessage() == "Invalid configuration"
    )
    assert record.exc_info is not None
    assert record.exc_info[0] is ConfigurationError
    assert record.exc_info[2] is not None


@pytest.mark.parametrize("opened", [True, False])
def test_should_open_documentation_when_docs_is_invoked(monkeypatch, opened) -> None:
    monkeypatch.setattr("ezplog.Ezpl", lambda: None)
    calls = []

    def open_browser(url, *, new):
        calls.append((url, new))
        return opened

    monkeypatch.setattr(
        "ezcompiler.interfaces.cli_interface.webbrowser.open", open_browser
    )
    result = CliRunner().invoke(main, ["docs"])
    url = f"https://neuraaak.github.io/ezcompiler/{__version__}/"
    assert result.exit_code == 0
    assert calls == [(url, 2)]
    assert result.output.strip() == (f"Opened documentation: {url}" if opened else url)


@pytest.mark.parametrize("error", [OSError, RuntimeError, webbrowser.Error])
def test_should_report_error_when_documentation_browser_fails(monkeypatch, error):
    monkeypatch.setattr("ezplog.Ezpl", lambda: None)

    def open_browser(*_args, **_kwargs):
        raise error("Browser unavailable")

    monkeypatch.setattr(
        "ezcompiler.interfaces.cli_interface.webbrowser.open", open_browser
    )
    result = CliRunner().invoke(main, ["docs"])
    assert result.exit_code == 1
    assert "Error: Browser unavailable" in result.output


def test_should_show_help_when_invoked_without_arguments(monkeypatch) -> None:
    def unexpected_init(*_args, **_kwargs):
        pytest.fail("Help must exit before initializing logging")

    monkeypatch.setattr("ezplog.Ezpl", unexpected_init)
    runner = CliRunner()
    result = runner.invoke(main, [])
    help_result = runner.invoke(main, ["-h"])
    assert result.exit_code == help_result.exit_code == 0
    assert result.output == help_result.output


@pytest.mark.parametrize("flag", ["--version", "-v"])
def test_should_report_version_without_initializing_logging(monkeypatch, flag) -> None:
    def unexpected_init(*_args, **_kwargs):
        pytest.fail(f"{flag} must exit before initializing logging")

    monkeypatch.setattr("ezplog.Ezpl", unexpected_init)
    result = CliRunner().invoke(main, [flag])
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
    assert "does not exist" in _plain(result.output)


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
    assert "does not exist" in _plain(result.output)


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


@pytest.mark.parametrize("color", [False, True])
def test_should_require_template_type_when_generating_template(
    monkeypatch, color
) -> None:
    monkeypatch.setattr("typer.rich_utils.FORCE_TERMINAL", color)
    monkeypatch.delenv("NO_COLOR", raising=False)
    monkeypatch.setenv("TERM", "xterm-256color")
    result = CliRunner().invoke(main, ["generate", "template"], color=color)
    assert result.exit_code == 2
    assert ("\x1b[" in result.output) == color
    assert "--type" in Text.from_ansi(result.output).plain


def test_should_accept_case_insensitive_format_when_initializing(tmp_path) -> None:
    result = CliRunner().invoke(
        main, ["init", "JSON", "-o", str(tmp_path)], input="MyApp\n\n\n\n\n\n"
    )
    assert result.exit_code == 0, result.output
    assert (tmp_path / "ezcompiler.json").is_file()
