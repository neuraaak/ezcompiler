#!/usr/bin/env python3
# ///////////////////////////////////////////////////////////////
# RECORD_DOCS_DEMO - Real terminal session of the docs demo
# ///////////////////////////////////////////////////////////////

"""Record the terminal session replayed by the animated docs demo.

``ezcompiler init yaml`` and ``ezcompiler compile`` really run in a temporary
folder, on ``docs/examples/hello.py``, and the executable they produce is
started. What each command displayed over time, the generated configuration and
the size of the files are written to ``includes/compile-demo.json``.

The recording is committed because a compilation needs PyInstaller, which the
docs build does not install. A test records the session again and compares it.

Usage:
    uv run poe docs-demo
"""

from __future__ import annotations

# ///////////////////////////////////////////////////////////////
# IMPORTS
# ///////////////////////////////////////////////////////////////
# Standard library imports
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

# ///////////////////////////////////////////////////////////////
# CONSTANTS
# ///////////////////////////////////////////////////////////////

ROOT = Path(__file__).resolve().parents[2]
DEMO_SCRIPT = ROOT / "docs" / "examples" / "hello.py"
RECORDING = ROOT / "includes" / "compile-demo.json"

COLUMNS = 96
PROJECT = "MyApp"

# Sequences Rich writes to redraw its progress display, and line breaks.
_CONTROL = re.compile(r"\x1b\[([\d;?]*)([A-Za-z])|(\r?\n)|(\r)")
# What moves without carrying information: spinner glyph and bars.
_MOTION = re.compile(r"[\u2800-\u28ff━╸╺]+")

# ///////////////////////////////////////////////////////////////
# TERMINAL
# ///////////////////////////////////////////////////////////////


class Screen:
    """Minimal terminal: colours, line feeds and the redraws made by Rich."""

    def __init__(self) -> None:
        """Start with an empty screen."""
        self._rows: list[list[tuple[str, str]]] = [[]]
        self._row = 0
        self._col = 0
        self._style: dict[str, str] = {}

    def feed(self, text: str) -> None:
        """Apply what a program wrote to the terminal."""
        end = 0
        for match in _CONTROL.finditer(text):
            self._write(text[end : match.start()])
            end = match.end()
            args, command, newline, carriage_return = match.groups()
            if newline:
                self._row += 1
                self._col = 0
                if self._row == len(self._rows):
                    self._rows.append([])
            elif carriage_return:
                self._col = 0
            elif command == "m":
                self._set_style([int(n) for n in args.split(";") if n] or [0])
            elif command == "A":
                self._row -= int(args or 1)
            elif command == "K":
                self._rows[self._row] = []
            elif command not in "hl":
                raise ValueError(f"Unsupported terminal sequence: {match[0]!r}")
        self._write(text[end:])

    def lines(self) -> list[list[list[str]]]:
        """Return the visible lines, as runs of ``[style, text]``."""
        lines: list[list[list[str]]] = []
        for row in self._rows:
            runs: list[list[str]] = []
            for char, style in row:
                if runs and runs[-1][0] == style:
                    runs[-1][1] += char
                else:
                    runs.append([style, char])
            if runs:
                runs[-1][1] = runs[-1][1].rstrip()
            lines.append([run for run in runs if run[1]])
        while lines and not lines[-1]:
            lines.pop()
        return lines

    def _write(self, text: str) -> None:
        row = self._rows[self._row]
        style = " ".join(self._style.values())
        for char in text:
            row.extend([(" ", "")] * (self._col - len(row)))
            row[self._col : self._col + 1] = [(char, style)]
            self._col += 1

    def _set_style(self, codes: list[int]) -> None:
        while codes:
            code = codes.pop(0)
            if code == 0:
                self._style = {}
            elif code in (1, 2):
                self._style[f"weight{code}"] = {1: "bold", 2: "dim"}[code]
            elif code in (38, 48):
                layer = "fg" if code == 38 else "bg"
                if codes.pop(0) == 5:
                    # 237 is the only indexed colour used: the empty bar.
                    self._style[layer] = f"{layer}-{codes.pop(0)}"
                else:
                    red, green, blue = codes[:3]
                    del codes[:3]
                    self._style[layer] = f"{layer}#{red:02x}{green:02x}{blue:02x}"
            elif code in (39, 49):
                self._style.pop("fg" if code == 39 else "bg", None)
            elif 30 <= code <= 37 or 90 <= code <= 97:
                self._style["fg"] = f"fg-{code % 10}"
            elif 40 <= code <= 47:
                self._style["bg"] = f"bg-{code % 10}"


def screen_text(lines: list[list[list[str]]]) -> str:
    """Return the text of the lines of a screen."""
    return "\n".join("".join(text for _, text in line) for line in lines)


def to_frames(events: list[list[Any]]) -> list[dict[str, Any]]:
    """Keep the moments when the information on screen changed.

    Args:
        events: ``[seconds, text]`` for each write of the program.

    Returns:
        The time of each frame, and its lines from the first one that differs
        from the previous frame.
    """
    screen = Screen()
    frames: list[dict[str, Any]] = []
    shown: list[list[list[str]]] = []
    text = ""
    for index, (seconds, written) in enumerate(events):
        screen.feed(written)
        # A redraw is several writes in a row: wait until it is complete.
        if index + 1 < len(events) and events[index + 1][0] - seconds < 0.002:
            continue
        lines = screen.lines()
        last = index + 1 == len(events)
        new_text = _MOTION.sub("", screen_text(lines))
        if lines == shown or (new_text == text and not last):
            continue
        text = new_text
        same = 0
        while same < min(len(lines), len(shown)) and lines[same] == shown[same]:
            same += 1
        frames.append({"seconds": seconds, "from": same, "lines": lines[same:]})
        shown = lines
    return frames


# ///////////////////////////////////////////////////////////////
# RECORDING
# ///////////////////////////////////////////////////////////////


def _child(events_path: str, answers: str, *arguments: str) -> None:
    """Run the CLI in this process, with a recorded terminal."""
    import rich.console

    events: list[tuple[float, str]] = []
    start = time.perf_counter()

    class Terminal(io.TextIOBase):
        encoding = "utf-8"  # type: ignore[assignment]

        def isatty(self) -> bool:
            return True

        def write(self, text: str) -> int:
            if not isinstance(text, str):  # Click probes for binary streams.
                raise TypeError("text stream")
            events.append((round(time.perf_counter() - start, 3), text))
            return len(text)

    class Keyboard(io.TextIOBase):
        def __init__(self) -> None:
            self._answers = iter(json.loads(answers))

        def readline(self, _size: int | None = -1) -> str:  # type: ignore[override]
            answer = next(self._answers) + "\n"
            time.sleep(0.05)
            sys.stdout.write(answer)  # What the terminal echoes.
            return answer

    # Same rendering on Windows as in a modern terminal, which this is.
    rich.console.detect_legacy_windows = lambda: False  # type: ignore[assignment]
    sys.stdout, sys.stdin = Terminal(), Keyboard()  # type: ignore[assignment]
    sys.argv = ["ezcompiler", *arguments]
    from ezcompiler.interfaces.cli_interface import main

    try:
        main()
    except SystemExit as stop:
        if stop.code:
            sys.stderr.write("".join(text for _, text in events))
        raise
    finally:
        Path(events_path).write_text(json.dumps(events), encoding="utf-8")


def _run_cli(folder: Path, answers: list[str], *arguments: str) -> dict[str, Any]:
    """Run one ezcompiler command and return what it displayed."""
    events_path = folder.parent / "events.json"
    environment = os.environ | {
        "COLUMNS": str(COLUMNS),
        "LINES": "40",
        "TERM": "xterm-256color",
        "COLORTERM": "truecolor",
        "PYTHONUTF8": "1",
    }
    command = [sys.executable, __file__, str(events_path), json.dumps(answers)]
    result = subprocess.run(  # noqa: S603
        [*command, *arguments],
        cwd=folder,
        env=environment,
        capture_output=True,
        encoding="utf-8",
        check=False,
    )
    if result.returncode:
        raise RuntimeError(f"ezcompiler {arguments} failed:\n{result.stderr}")
    events = json.loads(events_path.read_text(encoding="utf-8"))
    return {
        "command": " ".join(["ezcompiler", *arguments]),
        "frames": to_frames(events),
    }


def _artifacts(folder: Path) -> list[dict[str, Any]]:
    """List what the build left for distribution, with the sizes in bytes."""
    dist = folder / "dist"
    artifacts = []
    for path in [*sorted(dist.iterdir()), folder / f"{PROJECT}.zip"]:
        files = [f for f in path.rglob("*") if f.is_file()] if path.is_dir() else [path]
        entry: dict[str, Any] = {
            "path": path.relative_to(folder).as_posix(),
            "bytes": sum(file.stat().st_size for file in files),
        }
        if path.is_dir():
            entry["files"] = len(files)
        artifacts.append(entry)
    return artifacts


def record() -> dict[str, Any]:
    """Run the whole session in a temporary folder.

    Returns:
        The commands with their frames, the generated ``ezcompiler.yaml`` and
        the artifacts of the build.

    Raises:
        RuntimeError: If a command fails.
    """
    with tempfile.TemporaryDirectory() as parent:
        folder = Path(parent).resolve() / PROJECT
        folder.mkdir()
        source = DEMO_SCRIPT.read_text(encoding="utf-8")
        (folder / "main.py").write_text(source, encoding="utf-8")

        # Only the project name is typed: Enter accepts the other defaults.
        init = _run_cli(folder, [PROJECT, *[""] * 5], "init", "yaml")
        config = (folder / "ezcompiler.yaml").read_text(encoding="utf-8")
        compiled = _run_cli(folder, [], "compile")

        executable = folder / "dist" / PROJECT
        if sys.platform == "win32":
            executable = executable.with_suffix(".exe")
        output = subprocess.run(  # noqa: S603
            [str(executable)], capture_output=True, encoding="utf-8", check=True
        ).stdout
        run = {
            "command": str(executable.relative_to(folder)),
            "frames": to_frames([[0.0, output]]),
        }
        return {
            "platform": {"win32": "Windows", "linux": "Linux"}.get(
                sys.platform, sys.platform
            ),
            "commands": [init, compiled, run],
            "config": config,
            "artifacts": _artifacts(folder),
        }


# ///////////////////////////////////////////////////////////////
# MAIN
# ///////////////////////////////////////////////////////////////


def main() -> None:
    """Record the session and write it to ``includes/``."""
    content = json.dumps(record(), ensure_ascii=False, separators=(",", ":"))
    RECORDING.write_text(content + "\n", encoding="utf-8", newline="\n")
    print(f"Wrote {RECORDING.relative_to(ROOT).as_posix()}")


if __name__ == "__main__":
    if len(sys.argv) > 1:
        _child(*sys.argv[1:])
    else:
        main()
