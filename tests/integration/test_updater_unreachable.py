# ///////////////////////////////////////////////////////////////
# TEST_UPDATER_UNREACHABLE - Generated updater vs an unreachable repository
# Project: ezcompiler
# ///////////////////////////////////////////////////////////////

"""Run the generated update.py against a real repository, served from disk.

An unreachable repository must surface as a failed check, never as
"up to date" (eztuf's check_for_updates() returns None for both).
"""

from __future__ import annotations

# ///////////////////////////////////////////////////////////////
# IMPORTS
# ///////////////////////////////////////////////////////////////
import importlib
import shutil
import sys
from pathlib import Path
from types import ModuleType

import pytest

from ezcompiler.services.updater_service import UpdaterService
from ezcompiler.shared import CompilerConfig
from ezcompiler.shared._constants import UPDATE_SUBDIR

pytestmark = pytest.mark.integration


# ///////////////////////////////////////////////////////////////
# HELPERS
# ///////////////////////////////////////////////////////////////


@pytest.fixture(autouse=True)
def _forget_generated_modules():
    """Import the generated ``settings``/``update`` fresh, and drop them after."""
    names = ("settings", "update")
    for name in names:
        sys.modules.pop(name, None)
    yield
    for name in names:
        sys.modules.pop(name, None)


def _load_updater(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    repo_dir: Path,
    endpoint: Path | str,
    version: str,
    **client: str,
) -> ModuleType:
    """Generate update.py/settings.py for ``endpoint`` and import them."""
    main_file = tmp_path / "main.py"
    main_file.write_text("# m", encoding="utf-8")
    cfg = CompilerConfig(
        version=version,
        project_name="App",
        main_file=str(main_file),
        include_files={"files": [], "folders": []},
        output_folder=tmp_path / "dist",
        tuf_enabled=True,
        tuf_repo_dir=repo_dir,
        repo_destination="disk",
        repo_endpoint=str(endpoint),
        **client,  # type: ignore[arg-type]
    )
    out = tmp_path / "updater"
    UpdaterService.generate(cfg, out)

    # The client cache must not land in the real user profile.
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "cache"))
    monkeypatch.syspath_prepend(str(out))
    return importlib.import_module("update")


def _serve(repo_dir: Path, endpoint: Path) -> None:
    """Lay the TUF tree out where a disk upload puts it."""
    served = endpoint / UPDATE_SUBDIR
    for sub in ("metadata", "targets"):
        shutil.copytree(repo_dir / sub, served / sub)


# ///////////////////////////////////////////////////////////////
# TESTS
# ///////////////////////////////////////////////////////////////


def test_should_report_up_to_date_when_repository_is_reachable(
    make_tuf_tree, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    repo_dir, _keys = make_tuf_tree(["1.0.0"])
    endpoint = tmp_path / "served"
    _serve(repo_dir, endpoint)
    update = _load_updater(tmp_path, monkeypatch, repo_dir, endpoint, "1.0.0")

    assert update.get_latest_version() is None
    update.report_latest()
    assert "up to date" in capsys.readouterr().out


def test_should_report_check_failure_when_repository_is_unreachable(
    make_tuf_tree, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    repo_dir, _keys = make_tuf_tree(["1.0.0"])
    endpoint = tmp_path / "gone"  # nothing is served there
    update = _load_updater(tmp_path, monkeypatch, repo_dir, endpoint, "1.0.0")

    with pytest.raises(update.UpdateCheckError, match="unreachable"):
        update.get_latest_version()
    with pytest.raises(update.UpdateCheckError):
        update.check_and_apply()

    update.report_latest()
    update.main()
    out = capsys.readouterr().out
    assert "could not check for updates" in out
    assert "up to date" not in out


def test_should_report_the_newer_version_when_one_is_published(
    make_tuf_tree, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo_dir, _keys = make_tuf_tree(["1.0.0", "1.1.0"])
    endpoint = tmp_path / "served"
    _serve(repo_dir, endpoint)
    update = _load_updater(tmp_path, monkeypatch, repo_dir, endpoint, "1.0.0")

    assert update.get_latest_version() == "1.1.0"


def test_should_find_updates_through_an_environment_variable(
    make_tuf_tree, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo_dir, _keys = make_tuf_tree(["1.0.0", "1.1.0"])
    _serve(repo_dir, tmp_path / "my share" / "app")
    monkeypatch.setenv("EZ_ROOT", str(tmp_path / "my share"))
    update = _load_updater(
        tmp_path,
        monkeypatch,
        repo_dir,
        "%EZ_ROOT%/app",
        "1.0.0",
        tuf_update_url_env="EZ_ROOT",
        tuf_update_url_path="app",
    )

    assert update.get_latest_version() == "1.1.0"


def test_should_let_the_app_start_without_an_update_location(
    make_tuf_tree, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    repo_dir, _keys = make_tuf_tree(["1.0.0"])
    monkeypatch.delenv("EZ_ROOT", raising=False)
    update = _load_updater(
        tmp_path, monkeypatch, repo_dir, "", "1.0.0", tuf_update_url_env="EZ_ROOT"
    )
    monkeypatch.setattr(update, "Client", None)  # must not even be built

    with pytest.raises(update.UpdateCheckError, match="no update location"):
        update.get_latest_version()
    update.main()
    assert "could not check for updates" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("file:///C:/share/app/a%20b.json", "/C:/share/app/a%20b.json"),
        # Path.as_uri() puts the host of a network share in the authority.
        ("file://server/share/app/a.json", "//server/share/app/a.json"),
        ("file:////server/share/app/a.json", "//server/share/app/a.json"),
    ],
)
def test_file_fetcher_should_keep_the_host_of_a_network_share(
    make_tuf_tree,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    url: str,
    expected: str,
) -> None:
    repo_dir, _keys = make_tuf_tree(["1.0.0"])
    update = _load_updater(tmp_path, monkeypatch, repo_dir, tmp_path, "1.0.0")
    served = tmp_path / "a.json"
    served.write_bytes(b"{}")
    asked: list[str] = []

    def fake_url2pathname(path: str) -> str:
        asked.append(path)
        return str(served)

    monkeypatch.setattr(update, "url2pathname", fake_url2pathname)

    assert b"".join(update._FileFetcher()._fetch(url)) == b"{}"
    assert asked == [expected]
