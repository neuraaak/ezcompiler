from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from ezcompiler import CompilerConfig
from ezcompiler.interfaces.python_api import EzCompiler
from ezcompiler.shared import TufStatus
from ezcompiler.shared.exceptions import ConfigurationError, ReleaseError

_API = "ezcompiler.interfaces.python_api"


def _cfg(tmp_path: Path, **kwargs: Any) -> CompilerConfig:
    (tmp_path / "main.py").write_text("# m", encoding="utf-8")
    return CompilerConfig(
        version="1.0.0",
        project_name="App",
        main_file=str(tmp_path / "main.py"),
        include_files={"files": [], "folders": []},
        output_folder=tmp_path / "dist",
        tuf_repo_dir=tmp_path / "repo",
        **kwargs,
    )


def _release(
    cfg: CompilerConfig, status: TufStatus | Exception
) -> tuple[Path, MagicMock]:
    compiler = EzCompiler(cfg)
    printer = MagicMock()
    compiler._printer = printer
    with (
        patch(f"{_API}.ReleaseService.release_and_publish", return_value=Path("r")),
        patch(f"{_API}.TufService.status", side_effect=[status]),
    ):
        return compiler.release(bundle_dir=Path("bundle")), printer


def _status(**days: int) -> TufStatus:
    now = datetime.now(UTC)
    left = {"root": 300, "targets": 365, "snapshot": 365, "timestamp": 365, **days}
    return TufStatus(
        repo_dir=Path("repo"),
        versions=(),
        expirations={role: now + timedelta(days=d) for role, d in left.items()},
        withdrawn=(),
    )


def test_release_should_name_the_roles_expiring_before_the_horizon(
    tmp_path: Path,
) -> None:
    _, printer = _release(_cfg(tmp_path), _status(timestamp=1, snapshot=7))

    message = printer.warning.call_args.args[0]
    assert "snapshot (7 d), timestamp (1 d)" in message
    assert "`ezcompiler tuf refresh`" in message


def test_release_should_give_the_command_that_refreshes_root(tmp_path: Path) -> None:
    _, printer = _release(_cfg(tmp_path), _status(root=10))

    message = printer.warning.call_args.args[0]
    assert "`ezcompiler tuf refresh --role root`" in message


@pytest.mark.parametrize("horizon", [0, 7, 30])
def test_release_should_stay_quiet_beyond_the_horizon(
    tmp_path: Path, horizon: int
) -> None:
    cfg = _cfg(tmp_path, tuf_expiration_warn_days=horizon)

    _, printer = _release(cfg, _status(timestamp=max(horizon, 1)))

    printer.warning.assert_not_called()


def test_release_should_succeed_when_the_dates_cannot_be_read(tmp_path: Path) -> None:
    result, printer = _release(_cfg(tmp_path), ReleaseError("unreadable"))

    assert result == Path("r")
    printer.warning.assert_not_called()


@pytest.mark.parametrize("value", [-1, 1.5, "30", True])
def test_config_should_refuse_an_invalid_horizon(tmp_path: Path, value: Any) -> None:
    with pytest.raises(ConfigurationError, match="tuf_expiration_warn_days"):
        _cfg(tmp_path, tuf_expiration_warn_days=value)


def test_config_should_round_trip_the_horizon(tmp_path: Path) -> None:
    data = _cfg(tmp_path, tuf_expiration_warn_days=5).to_dict()

    assert data["release"]["tuf_expiration_warn_days"] == 5
    assert CompilerConfig.from_dict(data).tuf_expiration_warn_days == 5
