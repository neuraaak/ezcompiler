# ///////////////////////////////////////////////////////////////
# TEST PROCESS UTILS - Bounded compiler process execution
# Project: ezcompiler
# ///////////////////////////////////////////////////////////////

"""
Unit tests for the bounded process runner and its use by the compilers.

The runner is exercised with real Python child processes: the deadline,
the tree kill and the log file are behaviours of the operating system,
which a mock would only restate.
"""

from __future__ import annotations

# ///////////////////////////////////////////////////////////////
# IMPORTS
# ///////////////////////////////////////////////////////////////
# Standard library imports
import subprocess
import sys
import textwrap
import time
from pathlib import Path

# Third-party imports
import pytest

# Local imports
from ezcompiler.adapters._pyinstaller_compiler import PyInstallerCompiler
from ezcompiler.shared import CompilerConfig
from ezcompiler.shared.exceptions import CompilationError, ConfigurationError
from ezcompiler.utils import BoundedRunResult, ProcessUtils

# ///////////////////////////////////////////////////////////////
# HELPERS
# ///////////////////////////////////////////////////////////////


def _python(code: str) -> list[str]:
    return [sys.executable, "-c", textwrap.dedent(code)]


def _make_config(temp_dir: Path, **overrides) -> CompilerConfig:
    main_file = temp_dir / "main.py"
    main_file.write_text("# test")
    return CompilerConfig(
        version="1.0.0",
        project_name="TestProject",
        main_file=str(main_file),
        include_files={"files": [], "folders": []},
        output_folder=temp_dir / "dist",
        **overrides,
    )


# ///////////////////////////////////////////////////////////////
# TESTS - RUNNER
# ///////////////////////////////////////////////////////////////


class TestRunBounded:
    """ProcessUtils.run_bounded streams output to disk and enforces a deadline."""

    def test_should_write_full_output_to_log_and_return_tail(self) -> None:
        result = ProcessUtils.run_bounded(
            _python(
                """
                import sys
                for i in range(500):
                    print(f"line {i}")
                sys.stdout.flush()  # stdout is block-buffered into a file
                print("boom", file=sys.stderr)
                """
            ),
            timeout=60,
            tail_lines=3,
        )
        try:
            assert result.returncode == 0
            assert result.timed_out is False
            assert result.tail.splitlines() == ["line 498", "line 499", "boom"]
            full = result.log_path.read_text(encoding="utf-8").splitlines()
            assert len(full) == 501
        finally:
            result.log_path.unlink()

    def test_should_report_non_zero_exit_code(self) -> None:
        result = ProcessUtils.run_bounded(
            _python("import sys; print('failure detail'); sys.exit(3)"),
            timeout=60,
        )
        try:
            assert result.returncode == 3
            assert result.timed_out is False
            assert "failure detail" in result.tail
        finally:
            result.log_path.unlink()

    def test_should_stop_whole_process_tree_when_deadline_expires(
        self, temp_dir
    ) -> None:
        """The grandchild must stop too: its heartbeat file stops growing."""
        heartbeat = temp_dir / "heartbeat.txt"
        grandchild = textwrap.dedent(
            f"""
            import time
            while True:
                with open({str(heartbeat)!r}, "a") as f:
                    f.write("x")
                time.sleep(0.05)
            """
        )
        parent = f"""
            import subprocess, sys, time
            subprocess.Popen([sys.executable, "-c", {grandchild!r}])
            print("started", flush=True)
            time.sleep(600)
            """

        start = time.monotonic()
        result = ProcessUtils.run_bounded(_python(parent), timeout=2)
        elapsed = time.monotonic() - start
        try:
            assert result.timed_out is True
            assert elapsed < 60
            assert "started" in result.tail
        finally:
            result.log_path.unlink(missing_ok=True)

        assert heartbeat.exists(), "the grandchild never ran"
        # Leave the OS time to deliver the kill, then the file must be still.
        time.sleep(0.5)
        size = heartbeat.stat().st_size
        time.sleep(0.5)
        assert heartbeat.stat().st_size == size, "the grandchild survived"

    def test_should_wait_without_deadline_when_timeout_is_zero(self) -> None:
        result = ProcessUtils.run_bounded(_python("print('ok')"), timeout=0)
        try:
            assert result.returncode == 0
            assert result.timed_out is False
        finally:
            result.log_path.unlink()

    def test_should_kill_process_and_reraise_on_keyboard_interrupt(
        self, monkeypatch
    ) -> None:
        started: list[subprocess.Popen[bytes]] = []
        original_wait = subprocess.Popen.wait

        def interrupted_wait(self, timeout=None):
            if not started:
                started.append(self)
                raise KeyboardInterrupt
            return original_wait(self, timeout)

        monkeypatch.setattr(subprocess.Popen, "wait", interrupted_wait)
        cmd = _python("import time; time.sleep(600)")

        with pytest.raises(KeyboardInterrupt):
            ProcessUtils.run_bounded(cmd, timeout=60)

        assert started
        assert started[0].poll() is not None

    def test_should_read_only_end_of_large_log(self, temp_dir) -> None:
        log = temp_dir / "big.log"
        log.write_bytes(b"".join(b"%08d\n" % i for i in range(100_000)))

        tail = ProcessUtils.read_tail(log, tail_lines=2)

        assert tail.splitlines() == ["00099998", "00099999"]

    def test_should_return_empty_tail_when_log_is_missing(self, temp_dir) -> None:
        assert ProcessUtils.read_tail(temp_dir / "missing.log") == ""


# ///////////////////////////////////////////////////////////////
# TESTS - COMPILER INTEGRATION
# ///////////////////////////////////////////////////////////////


class TestCompilerProcess:
    """BaseCompiler._run_compiler_process maps run outcomes to errors."""

    def _stub(self, monkeypatch, result: BoundedRunResult, seen: dict) -> None:
        def fake_run_bounded(_cmd, **kwargs) -> BoundedRunResult:
            seen.update(kwargs)
            return result

        monkeypatch.setattr(ProcessUtils, "run_bounded", staticmethod(fake_run_bounded))

    def test_should_pass_configured_timeout_and_delete_log_on_success(
        self, temp_dir, monkeypatch
    ) -> None:
        log = temp_dir / "ok.log"
        log.write_text("fine")
        seen: dict = {}
        self._stub(monkeypatch, BoundedRunResult(0, False, "fine", log), seen)
        compiler = PyInstallerCompiler(_make_config(temp_dir, compile_timeout=42))

        compiler._run_compiler_process(["tool"], "PyInstaller")

        assert seen["timeout"] == 42
        assert not log.exists()

    def test_should_keep_log_and_name_it_when_compiler_fails(
        self, temp_dir, monkeypatch
    ) -> None:
        log = temp_dir / "fail.log"
        log.write_text("x")
        self._stub(
            monkeypatch,
            BoundedRunResult(1, False, "INFO noise\nERROR: missing module", log),
            {},
        )
        compiler = PyInstallerCompiler(_make_config(temp_dir))

        with pytest.raises(CompilationError) as exc:
            compiler._run_compiler_process(["tool"], "PyInstaller")

        message = str(exc.value)
        assert "PyInstaller compilation failed: ERROR: missing module" in message
        assert str(log) in message
        assert log.exists()

    def test_should_report_timeout_with_log_path_and_last_lines(
        self, temp_dir, monkeypatch
    ) -> None:
        log = temp_dir / "slow.log"
        log.write_text("x")
        tail = "\n".join(f"step {i}" for i in range(100))
        self._stub(monkeypatch, BoundedRunResult(-9, True, tail, log), {})
        compiler = PyInstallerCompiler(_make_config(temp_dir, compile_timeout=5))

        with pytest.raises(CompilationError) as exc:
            compiler._run_compiler_process(["tool"], "Nuitka")

        message = str(exc.value)
        assert "did not finish within 5 s" in message
        assert str(log) in message
        assert "step 99" in message
        assert "step 79" not in message
        assert log.exists()

    def test_should_raise_compilation_error_when_compiler_cannot_start(
        self, temp_dir
    ) -> None:
        compiler = PyInstallerCompiler(_make_config(temp_dir))

        with pytest.raises(CompilationError, match="could not be started"):
            compiler._run_compiler_process(
                [str(temp_dir / "no-such-binary")], "PyInstaller"
            )


# ///////////////////////////////////////////////////////////////
# TESTS - CONFIGURATION
# ///////////////////////////////////////////////////////////////


class TestCompileTimeoutConfig:
    """compile_timeout is validated and read from the compilation section."""

    def test_should_default_to_one_hour(self, temp_dir) -> None:
        assert _make_config(temp_dir).compile_timeout == 3600

    def test_should_accept_zero_to_disable(self, temp_dir) -> None:
        assert _make_config(temp_dir, compile_timeout=0).compile_timeout == 0

    @pytest.mark.parametrize("value", [-1, "60", True, float("nan")])
    def test_should_reject_invalid_values(self, temp_dir, value) -> None:
        with pytest.raises(ConfigurationError, match="compile_timeout"):
            _make_config(temp_dir, compile_timeout=value)

    def test_should_read_value_from_compilation_section(self, temp_dir) -> None:
        main_file = temp_dir / "main.py"
        main_file.write_text("# test")
        config = CompilerConfig.from_dict(
            {
                "version": "1.0.0",
                "project_name": "TestProject",
                "main_file": str(main_file),
                "include_files": {"files": [], "folders": []},
                "output_folder": str(temp_dir / "dist"),
                "compilation": {"compile_timeout": 900},
            }
        )

        assert config.compile_timeout == 900
        assert config.to_dict()["compilation"]["compile_timeout"] == 900
