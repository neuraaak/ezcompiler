"""Verify configuration precedence and interactive CLI generation."""

from pathlib import Path

import pytest
import yaml
from typer.testing import CliRunner

from ezcompiler.interfaces.cli_interface import main
from ezcompiler.services import TemplateService


@pytest.mark.parametrize("command", ["config", "build"])
def test_should_preserve_base_values_and_apply_explicit_generation_options(
    monkeypatch, tmp_path: Path, command: str
) -> None:
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text(
        '[project]\nname = "BaseApp"\nversion = "1.2.3"\n'
        '[tool.ezcompiler]\nauthor = "Base Author"\n'
        'packages = ["base_package"]\n'
        "[tool.ezcompiler.include_files]\n"
        'files = ["base.txt"]\nfolders = ["base_folder"]\n',
        encoding="utf-8",
    )
    captured = []

    def capture_config(_self, _format, config):
        captured.append(config)
        return yaml.safe_dump(config)

    def capture_build(_self, config, *, output_dir):
        captured.append(config)
        return output_dir / "build.py"

    monkeypatch.setattr(TemplateService, "process_config_template", capture_config)
    monkeypatch.setattr(TemplateService, "generate_setup_file", capture_build)
    result = CliRunner().invoke(
        main,
        [
            "generate",
            command,
            "--from-pyproject",
            str(pyproject),
            "--project-name",
            "OverrideApp",
            "--project-description",
            "",
            "--include-files",
            "override.txt",
            "--output",
            str(tmp_path),
        ],
    )
    assert result.exit_code == 0, result.output
    config = captured[0]
    assert config["project_name"] == "OverrideApp"
    assert config["version"] == "1.2.3"
    assert config["author"] == "Base Author"
    assert config["project_description"] == ""
    assert config["packages"] == ["base_package"]
    assert config["include_files"] == {"files": ["override.txt"]}


@pytest.mark.parametrize("command", ["config", "build"])
def test_should_prompt_only_for_missing_metadata_when_generating_interactively(
    tmp_path: Path, command: str
) -> None:
    result = CliRunner().invoke(
        main,
        [
            "generate",
            command,
            "--project-name",
            "MyApp",
            "--version",
            "2.0.0",
            "--interactive",
            "--output",
            str(tmp_path),
        ],
        input="Description\nCompany\nAuthor\n\n",
    )
    assert result.exit_code == 0, result.output
    assert "Project name:" not in result.output
    assert "Version [" not in result.output
    assert "Project description []:" in result.output
    filename = "ezcompiler.yaml" if command == "config" else "build.py"
    assert (tmp_path / filename).is_file()


@pytest.mark.parametrize("mockup", [False, True])
def test_should_generate_template_with_explicit_type_and_format(tmp_path, mockup):
    args = [
        "generate",
        "template",
        "--type",
        "config",
        "--format",
        "json",
        "--output",
        str(tmp_path),
    ]
    if mockup:
        args.append("--mockup")
    result = CliRunner().invoke(main, args)
    assert result.exit_code == 0, result.output
    assert (tmp_path / "ezcompiler.json").is_file()
