# ///////////////////////////////////////////////////////////////
# test_docs_widgets - Interactive documentation tests
# Project: ezcompiler
# ///////////////////////////////////////////////////////////////

"""Unit tests for what the interactive docs widgets show.

They check that the committed fragments match the current library, load the
configurations the generator can write, compare the JavaScript renderer used in
the browser with the Python one, and record the demo session again.
"""

from __future__ import annotations

# ///////////////////////////////////////////////////////////////
# IMPORTS
# ///////////////////////////////////////////////////////////////
# Standard library imports
import importlib.util
import json
import re
import runpy
import shutil
import subprocess
import tomllib
from pathlib import Path
from typing import Any
from unittest.mock import patch

# Third-party imports
import pytest
from typer.testing import CliRunner

# Local imports
from ezcompiler import CompilerConfig, EzCompiler
from ezcompiler.interfaces.cli_interface import main
from ezcompiler.services.config_service import ConfigService

# ///////////////////////////////////////////////////////////////
# CONSTANTS
# ///////////////////////////////////////////////////////////////

ROOT = Path(__file__).resolve().parents[2]
WIDGETS = runpy.run_path(str(ROOT / ".scripts/dev/generate_docs_widgets.py"))
RECORDER = runpy.run_path(str(ROOT / ".scripts/dev/record_docs_demo.py"))

MODEL: dict[str, Any] = WIDGETS["build_model"]()
FIELDS: list[dict[str, Any]] = [f for g in MODEL["groups"] for f in g["fields"]]
FORMATS = ["yaml", "toml", "python"]
HOSTILE = "C:\\new\\\"</script><img src=x>${a}\n\u2028\u0085\x7f'é😀"

# ///////////////////////////////////////////////////////////////
# HELPERS
# ///////////////////////////////////////////////////////////////


def _every_answer() -> list[dict[str, Any]]:
    """Each use case, alone then with each option changed in turn."""
    cases = []
    for use_case in MODEL["useCases"]:
        cases.append(use_case["values"])
        for field in FIELDS:
            value = field["value"]
            if "choices" in field:
                changes = [choice["value"] for choice in field["choices"]]
            elif isinstance(value, bool):
                changes = [not value]
            elif isinstance(value, list):
                changes = [["one", "two"]]
            elif isinstance(value, int):
                changes = [0, 7200]
            else:
                changes = [""]
            cases += [use_case["values"] | {field["name"]: c} for c in changes]
    # Options that only appear once updates or the installer are enabled.
    revealed = {"tuf_enabled": True, "tuf_updater_gui": True, "installer_enabled": True}
    return cases + [case | revealed for case in cases]


ANSWERS = _every_answer()


def _load(answers: dict[str, Any], output_format: str) -> CompilerConfig:
    """Load a generated configuration the way a user would."""
    source = WIDGETS["render_config"](MODEL, answers, output_format)
    if output_format == "python":
        scope: dict[str, Any] = {}
        with patch.object(EzCompiler, "run_pipeline"), patch("ezplog.Ezpl"):
            exec(compile(source, "build.py", "exec"), scope)  # noqa: S102
        return scope["config"]
    filename = {"yaml": "ezcompiler.yaml", "toml": "pyproject.toml"}[output_format]
    path = Path(filename)
    path.write_text(source, encoding="utf-8")
    try:
        return ConfigService.build_compiler_config()
    finally:
        path.unlink()


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Work in a folder holding the entry point of the generated examples."""
    (tmp_path / "main.py").write_text("", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    return tmp_path


# ///////////////////////////////////////////////////////////////
# TESTS — generated fragments
# ///////////////////////////////////////////////////////////////


def test_should_match_the_committed_fragments_when_regenerated() -> None:
    """A changed default, option or recording must come with new fragments."""
    for path, expected in WIDGETS["render_all"]().items():
        assert path.read_text(encoding="utf-8") == expected, (
            f"{path.name} is out of date: run `uv run poe docs-widgets`"
        )


# ///////////////////////////////////////////////////////////////
# TESTS — configurations
# ///////////////////////////////////////////////////////////////


@pytest.mark.usefixtures("project")
def test_should_load_the_same_values_when_written_in_any_format() -> None:
    """Every option reaches its field, and the others keep their default."""
    for answers in ANSWERS:
        values = WIDGETS["resolve_values"](MODEL, answers, "yaml")
        configs = [_load(answers, output_format) for output_format in FORMATS]

        assert configs[0] == configs[1] == configs[2], answers
        loaded = configs[0].to_dict()
        flat = loaded | loaded["compilation"] | loaded["release"] | loaded["upload"]
        for field in FIELDS:
            if not WIDGETS["_applies"](field, values):
                continue
            section, key = field["section"], field["key"]
            if section == "compiler":
                actual = {"onefile": False, "optimize": configs[0].optimize}
                actual |= configs[0].compiler_options
            else:
                actual = loaded.get(section) if section in loaded else flat
            assert actual[key] == values[field["name"]], (field["name"], answers)


@pytest.mark.usefixtures("project")
@pytest.mark.parametrize("output_format", FORMATS)
def test_should_keep_the_exact_text_when_it_contains_special_characters(
    output_format: str,
) -> None:
    """What the reader types stays one value in every format."""
    answers = {"project_name": HOSTILE, "files": [HOSTILE, "b"]}

    config = _load(answers, output_format)

    assert config.project_name == HOSTILE
    assert config.include_files["files"] == [HOSTILE, "b"]


def test_should_exist_in_the_cli_when_a_command_is_shown() -> None:
    """The page must not name a removed command or extra."""
    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    extras = pyproject["project"]["optional-dependencies"]

    assert {extra["text"] for extra in MODEL["extras"]} <= set(extras)
    for command in MODEL["commands"]:
        program, *arguments = command["text"].split()
        if program == "ezcompiler":
            result = CliRunner().invoke(main, [*arguments, "--help"])
            assert result.exit_code == 0, command["text"]


# ///////////////////////////////////////////////////////////////
# TESTS — browser parity
# ///////////////////////////////////////////////////////////////


@pytest.mark.skipif(shutil.which("node") is None, reason="requires Node.js")
def test_should_render_the_same_text_when_using_the_browser_script() -> None:
    """The page must show the configurations tested above, not a variant."""
    answers = [*ANSWERS, {"project_name": HOSTILE, "packages": [HOSTILE]}]
    cases = [(answer, name) for answer in answers for name in FORMATS]
    model = MODEL | {"compilers": WIDGETS["COMPILER_SECTION_KEYS"]}
    script = ROOT / "docs/javascripts/config-generator.js"
    harness = """
        const { readFileSync } = require("node:fs");
        const { runInThisContext } = require("node:vm");
        globalThis.document$ = { subscribe() {} };
        runInThisContext(readFileSync(process.argv[1], "utf8"));
        const { model, cases } = JSON.parse(readFileSync(0, "utf8"));
        const rendered = cases.map(([answers, format]) => [
          renderConfig(model, answers, format),
          renderCommands(model, answers, format),
        ]);
        process.stdout.write(JSON.stringify(rendered));
    """

    result = subprocess.run(  # noqa: S603
        ["node", "-e", harness, str(script)],  # noqa: S607
        input=json.dumps({"model": model, "cases": cases}),
        capture_output=True,
        encoding="utf-8",
        check=True,
    )

    expected = [
        [
            WIDGETS["render_config"](MODEL, answer, name),
            WIDGETS["render_commands"](MODEL, answer, name),
        ]
        for answer, name in cases
    ]
    assert json.loads(result.stdout) == expected


# ///////////////////////////////////////////////////////////////
# TESTS — recorded demo
# ///////////////////////////////////////////////////////////////


def _session(recording: dict[str, Any]) -> list[tuple[str, str]]:
    """Return each command and its final output, without what varies."""
    session = []
    for command in recording["commands"]:
        lines: list[Any] = []
        for frame in command["frames"]:
            lines[frame["from"] :] = frame["lines"]
        text = RECORDER["screen_text"](lines)
        # The temporary folder can be long enough to wrap.
        text = re.sub(r"(project in)[\s\S]*?\.\.\.", r"\1 <folder>", text)
        text = re.sub(r"━+|\d:\d\d:\d\d", "", text)
        name = command["command"].replace("\\", "/").removesuffix(".exe")
        session.append((name, " ".join(text.split())))
    return session


def _artifact_names(recording: dict[str, Any]) -> list[str]:
    """Return the names of the build artifacts, common to every platform."""
    return sorted(a["path"].removesuffix(".exe") for a in recording["artifacts"])


@pytest.mark.slow
@pytest.mark.skipif(
    importlib.util.find_spec("PyInstaller") is None, reason="requires PyInstaller"
)
def test_should_show_the_current_output_when_the_demo_is_recorded_again() -> None:
    """The demo replays what the CLI displays today, on a real compilation."""
    committed = json.loads(RECORDER["RECORDING"].read_text(encoding="utf-8"))

    current = RECORDER["record"]()

    hint = "the demo is out of date: run `uv run poe docs-demo` then `docs-widgets`"
    assert _session(current) == _session(committed), hint
    assert current["config"] == committed["config"], hint
    assert _artifact_names(current) == _artifact_names(committed), hint


def test_should_refuse_the_recording_when_a_sequence_is_unknown() -> None:
    """An unsupported redraw must not end up as a wrong picture."""
    screen = RECORDER["Screen"]()

    with pytest.raises(ValueError, match="Unsupported terminal sequence"):
        screen.feed("\x1b[2J")
