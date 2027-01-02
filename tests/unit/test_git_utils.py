# ///////////////////////////////////////////////////////////////
# TEST_GIT_UTILS - Unit tests for pure-Python Git remote parsing
# Project: ezcompiler
# ///////////////////////////////////////////////////////////////

"""Unit tests for parse_git_remote_url and infer_repo_from_git."""

from __future__ import annotations

from pathlib import Path

import pytest

from ezcompiler.utils import infer_repo_from_git, parse_git_remote_url

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    ("url", "host", "expected"),
    [
        (
            "https://github.com/neuraaak/ezcompiler.git",
            "github.com",
            "neuraaak/ezcompiler",
        ),
        ("https://github.com/neuraaak/ezcompiler", "github.com", "neuraaak/ezcompiler"),
        ("git@github.com:neuraaak/ezcompiler.git", "github.com", "neuraaak/ezcompiler"),
        (
            "ssh://git@github.com/neuraaak/ezcompiler.git",
            "github.com",
            "neuraaak/ezcompiler",
        ),
        ("https://gitgud.io/group/sub/project.git", "gitgud.io", "group/sub/project"),
        ("git@gitgud.io:group/sub/project.git", "gitgud.io", "group/sub/project"),
        ("https://gitlab.com/other/repo.git", "github.com", None),
        ("not-a-url", "github.com", None),
        ("", "github.com", None),
    ],
)
def test_parse_git_remote_url(url: str, host: str, expected: str | None) -> None:
    assert parse_git_remote_url(url, host) == expected


def test_infer_repo_from_git_reads_standard_git_config(tmp_path: Path) -> None:
    git_dir = tmp_path / ".git"
    git_dir.mkdir()
    (git_dir / "config").write_text(
        '[remote "origin"]\n\turl = git@github.com:neuraaak/Flash-Excel.git\n',
        encoding="utf-8",
    )
    nested = tmp_path / "src" / "pkg"
    nested.mkdir(parents=True)

    assert infer_repo_from_git("github.com", start_dir=nested) == "neuraaak/Flash-Excel"
    assert infer_repo_from_git("gitlab.com", start_dir=nested) is None


def test_infer_repo_from_git_supports_worktree_git_file(tmp_path: Path) -> None:
    common = tmp_path / "main-repo" / ".git"
    worktree_meta = common / "worktrees" / "wt1"
    worktree_meta.mkdir(parents=True)
    (common / "config").write_text(
        '[remote "origin"]\n\turl = https://github.com/neuraaak/ezcompiler.git\n',
        encoding="utf-8",
    )
    (worktree_meta / "commondir").write_text("../..\n", encoding="utf-8")

    wt_dir = tmp_path / "wt1"
    wt_dir.mkdir()
    (wt_dir / ".git").write_text(f"gitdir: {worktree_meta}\n", encoding="utf-8")

    assert infer_repo_from_git("github.com", start_dir=wt_dir) == "neuraaak/ezcompiler"


def test_infer_repo_from_git_returns_none_outside_git_repo(tmp_path: Path) -> None:
    assert infer_repo_from_git("github.com", start_dir=tmp_path) is None
