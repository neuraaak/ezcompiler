# ///////////////////////////////////////////////////////////////
# TEST_UPDATER_GUI - eztuf GUI installer option (tuf_updater_gui)
# Project: ezcompiler
# ///////////////////////////////////////////////////////////////

"""The GUI installer binary is embedded where eztuf looks for it at runtime."""

from __future__ import annotations

# ///////////////////////////////////////////////////////////////
# IMPORTS
# ///////////////////////////////////////////////////////////////
import inspect
import os
import sys
import types
from pathlib import Path
from typing import Any
from unittest.mock import create_autospec

import pytest

from ezcompiler.adapters._cx_freeze_compiler import CxFreezeCompiler
from ezcompiler.adapters._nuitka_compiler import NuitkaCompiler
from ezcompiler.adapters._pyinstaller_compiler import PyInstallerCompiler
from ezcompiler.services.updater_service import UpdaterService
from ezcompiler.shared import CompilerConfig
from ezcompiler.shared._compiler_config import UPDATER_GUI_CHOICES
from ezcompiler.shared.exceptions import ConfigurationError
from ezcompiler.shared.exceptions.utils import CompilerNotAvailableError
from ezcompiler.utils import BoundedRunResult, ProcessUtils
from ezcompiler.utils._compiler_utils import UPDATER_GUI_BUNDLE_DIR, CompilerUtils

pytestmark = pytest.mark.unit

_GUI_EXE = "eztuf-updater-gui.exe"

# ///////////////////////////////////////////////////////////////
# HELPERS
# ///////////////////////////////////////////////////////////////


def _config(tmp_path: Path, **kwargs: Any) -> CompilerConfig:
    main_file = tmp_path / "main.py"
    main_file.write_text("# m", encoding="utf-8")
    return CompilerConfig(
        version="1.0.0",
        project_name="App",
        main_file=str(main_file),
        include_files={"files": [], "folders": []},
        output_folder=tmp_path / "dist",
        **kwargs,
    )


def _icon(tmp_path: Path) -> Path:
    icon = tmp_path / "logo.png"
    icon.write_bytes(b"png")
    return icon


@pytest.fixture
def gui_binary(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    binary = tmp_path / "wheel" / _GUI_EXE
    binary.parent.mkdir()
    binary.write_bytes(b"MZ")
    monkeypatch.setattr(
        CompilerUtils, "updater_gui_binary", staticmethod(lambda _cfg: binary)
    )
    return binary


def _capture(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    captured: list[list[str]] = []

    def fake_run_bounded(cmd, **_kwargs) -> BoundedRunResult:
        captured.append(list(cmd))
        return BoundedRunResult(
            returncode=0, timed_out=False, tail="", log_path=Path("never.log")
        )

    monkeypatch.setattr(ProcessUtils, "run_bounded", staticmethod(fake_run_bounded))
    monkeypatch.setattr(sys, "argv", ["ezcompiler"])
    return captured


# ///////////////////////////////////////////////////////////////
# TESTS - BINARY LOOKUP
# ///////////////////////////////////////////////////////////////


def test_should_return_none_when_gui_is_not_requested(tmp_path: Path) -> None:
    assert CompilerUtils.updater_gui_binary(_config(tmp_path)) is None


def test_should_ask_eztuf_for_the_windows_gui_binary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[tuple[str | None, bool]] = []

    def fake_get_updater_path(target=None, *, gui=False) -> Path:
        calls.append((target, gui))
        return tmp_path / _GUI_EXE

    monkeypatch.setitem(
        sys.modules,
        "eztuf",
        types.SimpleNamespace(get_updater_path=fake_get_updater_path),
    )
    cfg = _config(tmp_path, tuf_updater_gui=True)
    assert CompilerUtils.updater_gui_binary(cfg) == tmp_path / _GUI_EXE
    assert calls == [("x86_64-pc-windows-msvc", True)]


def test_should_fail_clearly_when_the_binary_is_absent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def missing(target=None, *, gui=False) -> Path:  # noqa: ARG001
        raise FileNotFoundError("Updater binary is not included")

    monkeypatch.setitem(
        sys.modules, "eztuf", types.SimpleNamespace(get_updater_path=missing)
    )
    cfg = _config(tmp_path, tuf_updater_gui=True)
    with pytest.raises(CompilerNotAvailableError, match="GUI installer"):
        CompilerUtils.updater_gui_binary(cfg)


def test_should_fail_clearly_when_eztuf_is_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(sys.modules, "eztuf", None)  # type: ignore[arg-type]
    cfg = _config(tmp_path, tuf_updater_gui=True)
    with pytest.raises(CompilerNotAvailableError, match="ezcompiler\\[eztuf\\]"):
        CompilerUtils.updater_gui_binary(cfg)


# ///////////////////////////////////////////////////////////////
# TESTS - COMPILERS
# ///////////////////////////////////////////////////////////////


def test_pyinstaller_should_add_the_binary_next_to_eztuf(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, gui_binary: Path
) -> None:
    captured = _capture(monkeypatch)
    PyInstallerCompiler(_config(tmp_path, tuf_updater_gui=True)).compile()
    assert f"--add-data={gui_binary};{UPDATER_GUI_BUNDLE_DIR}" in captured[0]


def test_nuitka_should_add_the_binary_next_to_eztuf(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, gui_binary: Path
) -> None:
    captured = _capture(monkeypatch)
    NuitkaCompiler(_config(tmp_path, tuf_updater_gui=True)).compile()
    expected = f"--include-data-file={gui_binary}={UPDATER_GUI_BUNDLE_DIR}/{_GUI_EXE}"
    assert expected in captured[0]


def test_cx_freeze_should_add_the_binary_under_lib_eztuf(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, gui_binary: Path
) -> None:
    seen: list[dict[str, Any]] = []
    monkeypatch.setattr(
        CxFreezeCompiler, "_run_setup_subprocess", lambda _self, cfg: seen.append(cfg)
    )
    CxFreezeCompiler(_config(tmp_path, tuf_updater_gui=True)).compile()
    include_files = seen[0]["build_exe_options"]["include_files"]
    assert (str(gui_binary), f"lib/{UPDATER_GUI_BUNDLE_DIR}/{_GUI_EXE}") in (
        include_files
    )


@pytest.mark.usefixtures("gui_binary")
@pytest.mark.parametrize(
    "compiler", [PyInstallerCompiler, NuitkaCompiler, CxFreezeCompiler]
)
def test_compilers_should_embed_the_icon_beside_the_binary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, compiler: Any
) -> None:
    icon = _icon(tmp_path)
    captured = _capture(monkeypatch)
    seen: list[dict[str, Any]] = []
    monkeypatch.setattr(
        CxFreezeCompiler, "_run_setup_subprocess", lambda _self, cfg: seen.append(cfg)
    )

    compiler(
        _config(tmp_path, tuf_updater_gui=True, tuf_updater_gui_icon=str(icon))
    ).compile()

    files = seen[0]["build_exe_options"]["include_files"] if seen else captured[0]
    embedded = {
        PyInstallerCompiler: f"--add-data={icon};{UPDATER_GUI_BUNDLE_DIR}",
        NuitkaCompiler: f"--include-data-file={icon}={UPDATER_GUI_BUNDLE_DIR}/logo.png",
        CxFreezeCompiler: (str(icon), f"lib/{UPDATER_GUI_BUNDLE_DIR}/logo.png"),
    }
    assert embedded[compiler] in files


def test_should_not_embed_the_icon_without_the_gui(tmp_path: Path) -> None:
    cfg = _config(tmp_path, tuf_updater_gui_icon=str(_icon(tmp_path)))
    assert CompilerUtils.updater_gui_files(cfg) == []


# ///////////////////////////////////////////////////////////////
# TESTS - GENERATED CLIENT
# ///////////////////////////////////////////////////////////////


@pytest.mark.parametrize("enabled", [False, True])
def test_settings_should_carry_the_gui_flag(tmp_path: Path, enabled: bool) -> None:
    meta = tmp_path / "repo" / "metadata"
    meta.mkdir(parents=True)
    (meta / "root.json").write_text("{}", encoding="utf-8")
    cfg = _config(
        tmp_path,
        tuf_enabled=True,
        tuf_repo_dir=tmp_path / "repo",
        repo_destination="disk",
        repo_endpoint=str(tmp_path / "served"),
        tuf_updater_gui=enabled,
    )
    out = tmp_path / "updater"
    UpdaterService.generate(cfg, out)
    assert f"UPDATER_GUI = {enabled}" in (out / "settings.py").read_text("utf-8")
    assert "gui=True" in (out / "update.py").read_text("utf-8")


def test_should_accept_tuf_updater_gui_in_the_release_section(tmp_path: Path) -> None:
    cfg = _config(
        tmp_path,
        tuf_updater_gui=True,
        tuf_updater_gui_theme="dark",
        tuf_updater_gui_accent="#FF8800",
        tuf_updater_gui_language="fr",
        tuf_updater_gui_layout="split",
        tuf_updater_gui_buttons="pill",
        tuf_updater_gui_background="orbits",
        tuf_updater_gui_icon=str(_icon(tmp_path)),
    )
    restored = CompilerConfig.from_dict(cfg.to_dict())
    assert restored.tuf_updater_gui is True
    assert restored.tuf_updater_gui_theme == "dark"
    assert restored.tuf_updater_gui_accent == "#FF8800"
    assert restored.to_dict()["release"] == cfg.to_dict()["release"]
    assert restored.tuf_updater_gui_layout == "split"


def test_should_default_to_the_eztuf_appearance(tmp_path: Path) -> None:
    client = pytest.importorskip("eztuf.client").Client
    parameters = inspect.signature(client.download_and_apply_update).parameters
    cfg = _config(tmp_path)
    for option in (*UPDATER_GUI_CHOICES, "tuf_updater_gui_accent"):
        eztuf_name = option.removeprefix("tuf_updater_")
        assert getattr(cfg, option) == parameters[eztuf_name].default
    assert cfg.tuf_updater_gui_icon == ""


def test_should_accept_exactly_the_values_of_eztuf() -> None:
    types_ = pytest.importorskip("eztuf.types")
    names = {
        "tuf_updater_gui_theme": types_.Theme,
        "tuf_updater_gui_language": types_.GuiLanguage,
        "tuf_updater_gui_layout": types_.GuiLayout,
        "tuf_updater_gui_buttons": types_.GuiButtons,
        "tuf_updater_gui_background": types_.GuiBackground,
    }
    assert {name: set(values) for name, values in UPDATER_GUI_CHOICES.items()} == {
        name: set(alias.__value__.__args__) for name, alias in names.items()
    }


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("tuf_updater_gui_theme", "blue", "tuf_updater_gui_theme"),
        ("tuf_updater_gui_accent", "#FFF", "tuf_updater_gui_accent"),
        ("tuf_updater_gui_accent", "orange", "tuf_updater_gui_accent"),
        ("tuf_updater_gui_language", "de", "tuf_updater_gui_language"),
        ("tuf_updater_gui_layout", "wide", "tuf_updater_gui_layout"),
        ("tuf_updater_gui_buttons", "round", "tuf_updater_gui_buttons"),
        ("tuf_updater_gui_background", "stars", "tuf_updater_gui_background"),
        ("tuf_updater_gui_icon", "logo.svg", "tuf_updater_gui_icon"),
    ],
)
def test_should_reject_an_appearance_eztuf_would_refuse(
    tmp_path: Path, field: str, value: str, message: str
) -> None:
    with pytest.raises(ConfigurationError, match=message):
        _config(tmp_path, **{field: value})


def test_should_require_the_icon_only_for_the_gui(tmp_path: Path) -> None:
    missing = str(tmp_path / "missing.ico")
    _config(tmp_path, tuf_updater_gui_icon=missing)
    with pytest.raises(ConfigurationError, match="not found"):
        _config(tmp_path, tuf_updater_gui=True, tuf_updater_gui_icon=missing)


def test_settings_should_carry_the_configured_appearance(tmp_path: Path) -> None:
    meta = tmp_path / "repo" / "metadata"
    meta.mkdir(parents=True)
    (meta / "root.json").write_text("{}", encoding="utf-8")
    cfg = _config(
        tmp_path,
        tuf_enabled=True,
        tuf_repo_dir=tmp_path / "repo",
        repo_destination="disk",
        repo_endpoint=str(tmp_path / "served"),
        tuf_updater_gui=True,
        tuf_updater_gui_theme="light",
        tuf_updater_gui_accent="1E90FF",
    )
    out = tmp_path / "updater"
    UpdaterService.generate(cfg, out)
    text = (out / "settings.py").read_text("utf-8")
    assert 'GUI_THEME = "light"' in text
    assert 'GUI_ACCENT = "1E90FF"' in text


def _load_generated_update(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, **options: Any
):
    """Generate a GUI-enabled client and import its update.py."""
    import importlib.util

    # update.py imports eztuf at module level: skip without the extra, as
    # the other eztuf tests do (CI's EZCOMPILER_REQUIRE_EXTRAS still fails).
    pytest.importorskip("eztuf")

    meta = tmp_path / "repo" / "metadata"
    meta.mkdir(parents=True)
    (meta / "root.json").write_text("{}", encoding="utf-8")
    cfg = _config(
        tmp_path,
        tuf_enabled=True,
        tuf_repo_dir=tmp_path / "repo",
        repo_destination="disk",
        repo_endpoint=str(tmp_path / "served"),
        tuf_updater_gui=True,
        **options,
    )
    out = tmp_path / "updater"
    UpdaterService.generate(cfg, out)
    monkeypatch.syspath_prepend(str(out))
    monkeypatch.delitem(sys.modules, "settings", raising=False)
    spec = importlib.util.spec_from_file_location("generated_update", out / "update.py")
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.delitem(sys.modules, "settings", raising=False)
    return module


@pytest.mark.parametrize("frozen", [False, True])
def test_gui_install_should_disable_restart_only_in_source_mode(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, frozen: bool
) -> None:
    # settings.py reads sys.frozen when it is imported.
    monkeypatch.setattr(sys, "frozen", frozen, raising=False)
    update = _load_generated_update(tmp_path, monkeypatch)
    calls: list[dict[str, Any]] = []
    client = types.SimpleNamespace(
        download_and_apply_update=lambda **kwargs: calls.append(kwargs) or True
    )
    monkeypatch.setattr(update, "_make_client", lambda: client)
    monkeypatch.setattr(
        update,
        "_refresh_and_check",
        lambda _client, _pre: types.SimpleNamespace(version="2.0.0"),
    )

    assert update.check_and_apply(skip_confirmation=True) is True

    assert len(calls) == 1
    assert calls[0]["gui"] is True
    expected = [sys.executable, *sys.argv[1:]] if frozen else []
    assert calls[0]["restart_command"] == expected


@pytest.mark.parametrize("compiled", [False, True])
def test_settings_should_locate_a_nuitka_executable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, compiled: bool
) -> None:
    """Nuitka sets __compiled__, not sys.frozen, and argv[0] is the .exe."""
    _load_generated_update(tmp_path, monkeypatch)
    settings = tmp_path / "updater" / "settings.py"
    executable = tmp_path / "installed" / "App.exe"
    monkeypatch.setattr(sys, "argv", [str(executable), "--foo"])
    scope: dict[str, Any] = {"__file__": str(settings)}
    if compiled:
        scope["__compiled__"] = object()

    exec(compile(settings.read_text("utf-8"), settings, "exec"), scope)  # noqa: S102

    assert scope["EXECUTABLE"] == (executable if compiled else None)
    expected = executable if compiled else settings
    assert scope["INSTALL_DIR"] == expected.parent


@pytest.mark.parametrize("with_icon", [False, True])
def test_gui_install_should_pass_the_appearance_to_eztuf(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, with_icon: bool
) -> None:
    eztuf = pytest.importorskip("eztuf")
    icon = {"tuf_updater_gui_icon": str(_icon(tmp_path))} if with_icon else {}
    update = _load_generated_update(
        tmp_path,
        monkeypatch,
        tuf_updater_gui_language="fr",
        tuf_updater_gui_layout="compact",
        tuf_updater_gui_buttons="square",
        tuf_updater_gui_background="ripple",
        **icon,
    )
    client = create_autospec(eztuf.client.Client, instance=True)
    monkeypatch.setattr(update, "_make_client", lambda: client)

    update.check_and_apply(skip_confirmation=True)

    options = client.download_and_apply_update.call_args.kwargs
    assert options["gui_language"] == "fr"
    assert options["gui_layout"] == "compact"
    assert options["gui_buttons"] == "square"
    assert options["gui_background"] == "ripple"
    # The compilers embed the icon beside the binary eztuf looks for.
    package = Path(eztuf.__file__).parent
    expected = package / "bin" / "x86_64-pc-windows-msvc" / "logo.png"
    assert options["gui_icon"] == (expected if with_icon else None)


@pytest.mark.parametrize("gui", [False, True])
def test_cancelled_install_should_keep_running(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, gui: bool
) -> None:
    update = _load_generated_update(tmp_path, monkeypatch)
    monkeypatch.setattr(update, "UPDATER_GUI", gui)
    monkeypatch.setattr("builtins.input", lambda _: "n")

    def install(*, confirm, **kwargs):
        assert kwargs["skip_confirmation"] is False
        return confirm("Install?")

    client = types.SimpleNamespace(
        check_for_updates=lambda **_: types.SimpleNamespace(version="2.0.0"),
        download_and_apply_update=install,
    )
    monkeypatch.setattr(update, "_make_client", lambda: client)
    assert update.check_and_apply() is False


@pytest.mark.parametrize("pyinstaller", [False, True])
def test_restart_should_not_reuse_the_folder_of_a_pyinstaller_app(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, pyinstaller: bool
) -> None:
    variable = "PYINSTALLER_RESET_ENVIRONMENT"
    monkeypatch.delenv(variable, raising=False)
    update = _load_generated_update(tmp_path, monkeypatch)
    if pyinstaller:
        monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
    seen: list[str | None] = []
    client = types.SimpleNamespace(
        download_and_apply_update=lambda **_kwargs: seen.append(
            os.environ.get(variable)
        )
    )
    monkeypatch.setattr(update, "_make_client", lambda: client)
    monkeypatch.setattr(
        update,
        "_refresh_and_check",
        lambda _client, _pre: types.SimpleNamespace(version="2.0.0"),
    )

    update.check_and_apply(skip_confirmation=True)

    assert seen == ["1" if pyinstaller else None]
    assert variable not in os.environ
