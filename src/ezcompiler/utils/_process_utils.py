# ///////////////////////////////////////////////////////////////
# PROCESS_UTILS - Bounded external process execution
# Project: ezcompiler
# ///////////////////////////////////////////////////////////////

"""
Process utilities - Run a long external tool with a deadline and bounded output.

The compilers (Nuitka, PyInstaller, cx_Freeze) can print a lot and run for a
long time. Instead of capturing their whole output in memory and waiting
without a deadline, the output is streamed to a log file on disk, only its
tail is read back for diagnostics, and the whole process tree is stopped
when the deadline expires.

Utils layer can only use DEBUG and ERROR log levels.
"""

from __future__ import annotations

# ///////////////////////////////////////////////////////////////
# IMPORTS
# ///////////////////////////////////////////////////////////////
# Standard library imports
import contextlib
import logging
import os
import subprocess  # nosec B404 - argument vectors built internally, never shell=True
import sys
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

# ///////////////////////////////////////////////////////////////
# CONSTANTS
# ///////////////////////////////////////////////////////////////

_logger = logging.getLogger(__name__)

# Number of trailing log lines kept for diagnostics.
DEFAULT_TAIL_LINES = 200

# Upper bound on the bytes read back from the end of the log file.
_TAIL_MAX_BYTES = 64 * 1024

# Deadline for the tree kill itself, so a stuck taskkill cannot hang us.
_KILL_TIMEOUT_SECONDS = 30

# ///////////////////////////////////////////////////////////////
# CLASSES
# ///////////////////////////////////////////////////////////////


@dataclass(frozen=True)
class BoundedRunResult:
    """
    Outcome of a bounded process run.

    Attributes:
        returncode: Exit code of the process (meaningless when timed out)
        timed_out: Whether the deadline expired and the tree was stopped
        tail: Last lines of the combined stdout/stderr
        log_path: File holding the full combined output
    """

    returncode: int
    timed_out: bool
    tail: str
    log_path: Path


class ProcessUtils:
    """
    Run an external process with a deadline and its output on disk.

    Example:
        >>> result = ProcessUtils.run_bounded(["tool", "--build"], timeout=60)
        >>> if result.returncode == 0:
        ...     result.log_path.unlink()
    """

    # ////////////////////////////////////////////////
    # PUBLIC METHODS
    # ////////////////////////////////////////////////

    @staticmethod
    def run_bounded(
        cmd: Sequence[str],
        *,
        timeout: float | None,
        cwd: str | Path | None = None,
        env: Mapping[str, str] | None = None,
        log_prefix: str = "ezcompiler-",
        tail_lines: int = DEFAULT_TAIL_LINES,
    ) -> BoundedRunResult:
        """
        Run ``cmd`` with stdout and stderr streamed to a temporary log file.

        Memory stays bounded whatever the tool prints: the full output lives
        in the log file and only its tail is read back. The log file is left
        in place; the caller decides whether to keep it.

        Args:
            cmd: Argument vector (never run through a shell)
            timeout: Deadline in seconds; ``None`` or ``0`` waits forever
            cwd: Working directory of the process
            env: Environment of the process; ``None`` inherits the current one
            log_prefix: Prefix of the log file name, in the temp directory
            tail_lines: Number of trailing lines returned in ``tail``

        Returns:
            BoundedRunResult: Exit status, timeout flag, tail and log path

        Raises:
            OSError: If the process cannot be started
            KeyboardInterrupt: Re-raised after the process tree is stopped
        """
        fd, log_name = tempfile.mkstemp(prefix=log_prefix, suffix=".log")
        log_path = Path(log_name)
        deadline = timeout if timeout else None
        timed_out = False

        with os.fdopen(fd, "wb") as log_file:
            # On POSIX the child gets its own session so the whole group can
            # be killed; on Windows taskkill /T walks the tree from the PID.
            process = subprocess.Popen(  # noqa: S603  # nosec B603 - argument vector, no shell
                list(cmd),
                stdout=log_file,
                stderr=subprocess.STDOUT,
                cwd=str(cwd) if cwd is not None else None,
                env=env,
                start_new_session=sys.platform != "win32",
            )
            try:
                process.wait(timeout=deadline)
            except subprocess.TimeoutExpired:
                timed_out = True
                _logger.debug(
                    "Process %s exceeded %s s, stopping its tree", process.pid, deadline
                )
                ProcessUtils.kill_tree(process)
            except BaseException:
                # Ctrl+C or any other interruption must not leave the
                # compiler running in the background.
                ProcessUtils.kill_tree(process)
                raise

        return BoundedRunResult(
            returncode=process.returncode,
            timed_out=timed_out,
            tail=ProcessUtils.read_tail(log_path, tail_lines),
            log_path=log_path,
        )

    @staticmethod
    def kill_tree(process: subprocess.Popen[bytes]) -> None:
        """
        Stop a process and every process it started, then reap it.

        Args:
            process: The root process of the tree
        """
        if process.poll() is None:
            if sys.platform == "win32":
                ProcessUtils._taskkill_tree(process.pid)
            else:
                with contextlib.suppress(ProcessLookupError, PermissionError):
                    os.killpg(process.pid, 9)  # SIGKILL, absent from signal on Windows
        # Safety net: the root itself, whatever the tree kill did.
        with contextlib.suppress(OSError):
            process.kill()
        process.wait()

    @staticmethod
    def read_tail(log_path: Path, tail_lines: int = DEFAULT_TAIL_LINES) -> str:
        """
        Read the last lines of a log file without loading all of it.

        Args:
            log_path: File to read
            tail_lines: Maximum number of lines returned

        Returns:
            str: The trailing lines, decoded leniently
        """
        try:
            with log_path.open("rb") as handle:
                handle.seek(0, os.SEEK_END)
                size = handle.tell()
                handle.seek(max(0, size - _TAIL_MAX_BYTES))
                data = handle.read()
        except OSError as e:
            _logger.debug("Cannot read log tail from %s: %s", log_path, e)
            return ""
        lines = data.decode("utf-8", errors="replace").splitlines()
        if size > _TAIL_MAX_BYTES and lines:
            lines = lines[1:]  # first line is probably cut
        return "\n".join(lines[-tail_lines:])

    # ////////////////////////////////////////////////
    # PRIVATE METHODS
    # ////////////////////////////////////////////////

    @staticmethod
    def _taskkill_tree(pid: int) -> None:
        """
        Kill a Windows process tree with the system's taskkill.

        Args:
            pid: Root process id
        """
        system_root = os.environ.get("SYSTEMROOT", r"C:\Windows")
        taskkill = Path(system_root) / "System32" / "taskkill.exe"
        try:
            subprocess.run(  # noqa: S603  # nosec B603 - absolute system binary, no shell
                [str(taskkill), "/T", "/F", "/PID", str(pid)],
                check=False,
                capture_output=True,
                timeout=_KILL_TIMEOUT_SECONDS,
            )
        except (OSError, subprocess.TimeoutExpired) as e:
            _logger.debug("taskkill failed for PID %s: %s", pid, e)
