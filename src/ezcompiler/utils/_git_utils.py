# ///////////////////////////////////////////////////////////////
# GIT_UTILS - Pure-Python Git remote URL parsing & repo inference
# Project: ezcompiler
# ///////////////////////////////////////////////////////////////

"""Pure-Python helpers to infer a repository path from a local Git checkout.

Reads ``.git/config`` directly via :mod:`configparser` so no external ``git``
subprocess is required.
"""

from __future__ import annotations

# ///////////////////////////////////////////////////////////////
# IMPORTS
# ///////////////////////////////////////////////////////////////
# Standard library imports
import configparser
import re
from pathlib import Path
from urllib.parse import urlparse

# ///////////////////////////////////////////////////////////////
# CONSTANTS
# ///////////////////////////////////////////////////////////////

_SCP_REMOTE_RE = re.compile(r"^(?:[^@]+@)?([^:/]+):(.+)$")

# ///////////////////////////////////////////////////////////////
# FUNCTIONS
# ///////////////////////////////////////////////////////////////


def parse_git_remote_url(url: str, expected_host: str) -> str | None:
    """Extract the repository path from a Git remote URL matching ``expected_host``.

    Supports HTTPS, HTTP, ``ssh://``, and SCP-style (``git@host:owner/repo.git``)
    remotes. Strips any trailing ``.git`` suffix and leading/trailing slashes.

    Args:
        url: Raw Git remote URL.
        expected_host: Expected hostname (case-insensitive, e.g. ``github.com``).

    Returns:
        str | None: Normalized repository path (e.g. ``owner/repo`` or
            ``group/sub/project``) when the host matches, else ``None``.
    """
    cleaned = url.strip()
    if not cleaned:
        return None

    target_host = expected_host.strip().lower().rstrip(".")
    host = ""
    raw_path = ""

    if "://" in cleaned:
        parsed = urlparse(cleaned)
        host = (parsed.hostname or "").lower().rstrip(".")
        raw_path = parsed.path or ""
    else:
        match = _SCP_REMOTE_RE.match(cleaned)
        if not match:
            return None
        host = match.group(1).lower().rstrip(".")
        raw_path = match.group(2)

    if host != target_host:
        return None

    repo_path = raw_path.strip("/")
    if repo_path.endswith(".git"):
        repo_path = repo_path[:-4]
    repo_path = repo_path.strip("/")
    if "/" not in repo_path:
        return None
    return repo_path


def _find_git_config(start_dir: Path) -> Path | None:
    """Locate the ``.git/config`` file by walking upward from ``start_dir``."""
    current = start_dir.resolve()
    for directory in (current, *current.parents):
        dot_git = directory / ".git"
        if dot_git.is_dir():
            cfg = dot_git / "config"
            return cfg if cfg.is_file() else None
        if dot_git.is_file():
            # Worktree or submodule: `.git` contains `gitdir: <path>`
            try:
                content = dot_git.read_text(encoding="utf-8").strip()
            except OSError:
                return None
            if content.lower().startswith("gitdir:"):
                git_dir = Path(content.split(":", 1)[1].strip())
                if not git_dir.is_absolute():
                    git_dir = (directory / git_dir).resolve()
                # Worktree gitdir points into .git/worktrees/<name>; commondir
                # holds the shared config when present.
                commondir_file = git_dir / "commondir"
                if commondir_file.is_file():
                    try:
                        rel = commondir_file.read_text(encoding="utf-8").strip()
                        common_cfg = (git_dir / rel).resolve() / "config"
                        if common_cfg.is_file():
                            return common_cfg
                    except OSError:
                        pass
                cfg = git_dir / "config"
                return cfg if cfg.is_file() else None
    return None


def infer_repo_from_git(
    expected_host: str,
    *,
    start_dir: Path | None = None,
    remote_name: str = "origin",
) -> str | None:
    """Infer a repository path from the local Git remote matching ``expected_host``.

    Args:
        expected_host: Expected platform hostname (e.g. ``github.com``).
        start_dir: Directory to start searching upward for ``.git``
            (default: current working directory).
        remote_name: Git remote name to inspect first (default: ``origin``).

    Returns:
        str | None: Repository path if a matching remote was found, else ``None``.
    """
    git_config = _find_git_config(start_dir or Path.cwd())
    if git_config is None:
        return None

    parser = configparser.ConfigParser(interpolation=None)
    try:
        parser.read(git_config, encoding="utf-8")
    except (configparser.Error, OSError):
        return None

    section = f'remote "{remote_name}"'
    if parser.has_section(section) and parser.has_option(section, "url"):
        return parse_git_remote_url(parser.get(section, "url"), expected_host)
    return None
