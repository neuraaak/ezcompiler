# ///////////////////////////////////////////////////////////////
# TEST_TARGETS - Several executables built from one project
# Project: ezcompiler
# ///////////////////////////////////////////////////////////////

"""Build targets: configuration, compilation, merge, installer and CLI."""

from __future__ import annotations

# ///////////////////////////////////////////////////////////////
# IMPORTS
# ///////////////////////////////////////////////////////////////
import json
import zipfile
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
import yaml
from typer.testing import CliRunner

from ezcompiler.adapters._cx_freeze_compiler import CxFreezeCompiler
from ezcompiler.adapters._iss_renderer import render_iss
from ezcompiler.adapters._nuitka_compiler import NuitkaCompiler
from ezcompiler.adapters._pyinstaller_compiler import PyInstallerCompiler
from ezcompiler.adapters.compiler_factory import CompilerFactory
from ezcompiler.interfaces.cli_interface import main
from ezcompiler.interfaces.python_api import EzCompiler
from ezcompiler.services.compiler_service import CompilerService
from ezcompiler.services.config_service import ConfigService
from ezcompiler.services.installer_service import InstallerService
from ezcompiler.shared import CompilerConfig, InstallerConfig, TargetConfig
from ezcompiler.shared.exceptions import CompilationError, ConfigurationError
from ezcompiler.utils import CompilerUtils
from ezcompiler.utils._config_utils import ConfigUtils

pytestmark = pytest.mark.unit

# ///////////////////////////////////////////////////////////////
# HELPERS
# ///////////////////////////////////////////////////////////////


@pytest.fixture(autouse=True)
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A project folder with two entry points, used as the cwd."""
    monkeypatch.chdir(tmp_path)
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "gui.py").write_text("print('gui')", encoding="utf-8")
    (tmp_path / "app" / "cli.py").write_text("print('cli')", encoding="utf-8")
    return tmp_path


def _config_dict(**extra: Any) -> dict[str, Any]:
    config: dict[str, Any] = {
        "version": "1.2.0",
        "project_name": "MyApp",
        "include_files": {"files": [], "folders": []},
        "output_folder": "dist/MyApp",
        "compilation": {"compiler": "PyInstaller", "console": False},
        "targets": {
            "gui": {"main_file": "app/gui.py", "primary": True},
            "cli": {"main_file": "app/cli.py", "console": True},
        },
    }
    config.update(extra)
    return config


def _config(**extra: Any) -> CompilerConfig:
    return CompilerConfig.from_dict(_config_dict(**extra))


# ///////////////////////////////////////////////////////////////
# CONFIGURATION
# ///////////////////////////////////////////////////////////////


def test_should_keep_a_single_executable_project_unchanged() -> None:
    config = CompilerConfig.from_dict(
        {
            "version": "1.0.0",
            "project_name": "MyApp",
            "main_file": "app/gui.py",
            "include_files": {"files": [], "folders": []},
            "output_folder": "dist",
        }
    )

    assert config.targets == {}
    assert config.primary_target is None
    assert config.executable_name == "MyApp"
    assert "targets" not in config.to_dict()


def test_should_resolve_primary_exe_names_and_console() -> None:
    config = _config()

    gui, cli = config.targets["gui"], config.targets["cli"]
    assert list(config.targets) == ["gui", "cli"]
    assert gui.primary
    assert not cli.primary
    assert gui.exe_name == "MyApp"
    assert cli.exe_name == "MyApp-cli"
    # gui inherits the project's console=False, cli sets its own.
    assert gui.console is False
    assert cli.console is True
    assert config.main_file == "app/gui.py"
    assert config.primary_target is gui


def test_should_accept_any_target_name() -> None:
    config = _config(
        targets={
            "worker": {"main_file": "app/cli.py"},
        }
    )

    # A lone target is primary without saying so.
    assert config.targets["worker"].primary
    assert config.targets["worker"].exe_name == "MyApp"


@pytest.mark.parametrize(
    ("targets", "message"),
    [
        (
            {"a": {"main_file": "app/gui.py"}, "b": {"main_file": "app/cli.py"}},
            "none is primary",
        ),
        (
            {
                "a": {"main_file": "app/gui.py", "primary": True},
                "b": {"main_file": "app/cli.py", "primary": True},
            },
            "Only one target can be primary",
        ),
        (
            {
                "a": {"main_file": "app/gui.py", "primary": True},
                "b": {"main_file": "app/cli.py", "exe_name": "myapp"},
            },
            "both produce",
        ),
        ({"a": {"main_file": "app/missing.py"}}, "main file not found"),
        ({"a": {}}, "'main_file' is required"),
        ({"bad name": {"main_file": "app/gui.py"}}, "Invalid target name"),
        ({"a": {"main_file": "app/gui.py", "version": "2"}}, "project setting"),
        (
            {"a": {"main_file": "app/gui.py", "compilation": {"compiler": "Nuitka"}}},
            "project setting",
        ),
        (
            {"a": {"main_file": "app/gui.py", "upload": {"repo_endpoint": "x"}}},
            "project setting",
        ),
        ({"a": {"main_file": "app/gui.py", "typo": 1}}, "unknown key 'typo'"),
        (
            {
                "a": {
                    "main_file": "app/gui.py",
                    "console": True,
                    "compilation": {"console": False},
                }
            },
            "defined twice",
        ),
        ({"a": {"main_file": "app/gui.py", "excludes": "tkinter"}}, "list of strings"),
        ({"a": {"main_file": "app/gui.py", "file": "x.yaml"}}, "ConfigService"),
        ({}, "table of named targets"),
    ],
)
def test_should_reject_invalid_targets(targets: dict[str, Any], message: str) -> None:
    with pytest.raises(ConfigurationError, match=message):
        _config(targets=targets)


def test_should_refuse_main_file_next_to_targets() -> None:
    with pytest.raises(ConfigurationError, match="both set"):
        _config(main_file="app/gui.py")


def test_for_target_should_merge_the_compiler_section_key_by_key() -> None:
    config = _config(
        packages=["myapp"],
        excludes=["tkinter"],
        pyinstaller={"optimize": True, "uac-admin": True, "collect-all": ["a"]},
        targets={
            "gui": {"main_file": "app/gui.py", "primary": True},
            "cli": {
                "main_file": "app/cli.py",
                "excludes": ["PySide6"],
                "pyinstaller": {"optimize": False, "collect-all": ["b"]},
            },
        },
    )

    gui = config.for_target("gui")
    cli = config.for_target("cli")

    assert gui.excludes == ["tkinter"]
    # A list in the target replaces the project's.
    assert cli.excludes == ["PySide6"]
    assert cli.packages == ["myapp"]
    assert cli.compiler_options == {"uac-admin": True, "collect-all": ["b"]}
    assert cli.optimize is False
    assert gui.optimize is True
    assert cli.executable_name == "MyApp-cli"
    assert cli.main_file == "app/cli.py"
    assert cli.console is False  # the project's value
    assert cli.targets == {}
    assert cli.output_folder == Path("dist/.ezcompiler-staging/cli")
    assert cli.version_filename == "version_info.cli.txt"


def test_to_dict_should_round_trip_targets() -> None:
    config = _config(
        targets={
            "gui": {"main_file": "app/gui.py", "primary": True, "icon": "a.ico"},
            "cli": {"main_file": "app/cli.py", "nuitka": {"lto": "yes"}},
        }
    )

    data = config.to_dict()

    assert "main_file" not in data
    again = CompilerConfig.from_dict(data)
    assert again.targets == config.targets


def test_select_targets_should_keep_declaration_order() -> None:
    config = _config()

    assert config.select_targets(None) == ["gui", "cli"]
    assert config.select_targets(["cli", "gui"]) == ["gui", "cli"]
    with pytest.raises(ConfigurationError, match="Unknown target"):
        config.select_targets(["nope"])


def test_select_targets_should_refuse_a_project_without_targets() -> None:
    config = CompilerConfig(
        version="1.0.0",
        project_name="MyApp",
        main_file="app/gui.py",
        include_files={"files": [], "folders": []},
        output_folder=Path("dist"),
    )

    with pytest.raises(ConfigurationError, match="declares no targets"):
        config.select_targets(["gui"])


def test_target_config_to_dict_should_leave_unset_values_out() -> None:
    target = TargetConfig.from_dict("cli", {"main_file": "cli.py"})

    assert target.to_dict() == {"main_file": "cli.py"}


# ///////////////////////////////////////////////////////////////
# CONFIG LOADING
# ///////////////////////////////////////////////////////////////


def test_merge_should_merge_compiler_sections_and_targets() -> None:
    base = {
        "pyinstaller": {"optimize": True, "uac-admin": True},
        "targets": {"gui": {"main_file": "gui.py", "compilation": {"console": False}}},
    }
    override = {
        "pyinstaller": {"optimize": False},
        "targets": {
            "gui": {"compilation": {"console": True}},
            "cli": {"main_file": "cli.py"},
        },
    }

    merged = ConfigUtils.merge_config_dicts(base, override)

    assert merged["pyinstaller"] == {"optimize": False, "uac-admin": True}
    assert merged["targets"] == {
        "gui": {"main_file": "gui.py", "compilation": {"console": True}},
        "cli": {"main_file": "cli.py"},
    }


def test_should_load_target_files_relative_to_the_pyproject(project: Path) -> None:
    (project / "build").mkdir()
    (project / "build" / "cli.yaml").write_text(
        "main_file: app/cli.py\nexe_name: myapp-cli\ncompilation:\n  console: true\n",
        encoding="utf-8",
    )
    (project / "pyproject.toml").write_text(
        """
[project]
name = "MyApp"
version = "1.2.0"

[tool.ezcompiler]
output_folder = "dist/MyApp"
include_files = { files = [], folders = [] }

[tool.ezcompiler.compilation]
compiler = "PyInstaller"
console = false

[tool.ezcompiler.targets.gui]
main_file = "app/gui.py"
primary = true

[tool.ezcompiler.targets.cli]
file = "build/cli.yaml"
exe_name = "mytool"
""",
        encoding="utf-8",
    )

    config = ConfigService.build_compiler_config(search_dir=project)

    cli = config.targets["cli"]
    # Inline keys win over the file's content.
    assert cli.exe_name == "mytool"
    assert cli.console is True
    assert cli.main_file == "app/cli.py"


@pytest.mark.parametrize(
    ("filename", "content", "message"),
    [
        ("cli.yaml", "file: other.yaml\n", "cannot point to another"),
        ("cli.ini", "", "unsupported file format"),
        ("missing.yaml", None, "not found"),
    ],
)
def test_should_reject_bad_target_files(
    project: Path, filename: str, content: str | None, message: str
) -> None:
    if content is not None:
        (project / filename).write_text(content, encoding="utf-8")
    (project / "ezcompiler.yaml").write_text(
        yaml.safe_dump(
            {
                "version": "1.0.0",
                "project_name": "MyApp",
                "targets": {"cli": {"file": filename}},
            }
        ),
        encoding="utf-8",
    )

    with pytest.raises(ConfigurationError, match=message):
        ConfigService.load_config(search_dir=project)


def test_should_load_a_toml_target_file(project: Path) -> None:
    (project / "cli.toml").write_text('main_file = "app/cli.py"\n', encoding="utf-8")
    layer = ConfigService._resolve_target_files(
        {"targets": {"cli": {"file": "cli.toml"}}}, project
    )

    assert layer["targets"]["cli"] == {"main_file": "app/cli.py"}


# ///////////////////////////////////////////////////////////////
# COMPILATION
# ///////////////////////////////////////////////////////////////


class _FakeCompiler:
    """Writes a small bundle into its config's output folder."""

    built: list[CompilerConfig] = []
    shared_content = b"runtime"

    def __init__(self, config: CompilerConfig) -> None:
        self.config = config
        self.zip_needed = True

    def compile(self, console: bool = True) -> None:
        out = Path(self.config.output_folder)
        (out / f"{self.config.executable_name}.exe").write_text(
            f"console={console}", encoding="utf-8"
        )
        (out / "_internal").mkdir(exist_ok=True)
        (out / "_internal" / "python.dll").write_bytes(self.shared_content)
        _FakeCompiler.built.append(self.config)

    def get_compiler_name(self) -> str:
        return "Fake"


@pytest.fixture
def fake_compiler(monkeypatch: pytest.MonkeyPatch) -> type[_FakeCompiler]:
    _FakeCompiler.built = []
    _FakeCompiler.shared_content = b"runtime"
    monkeypatch.setattr(
        CompilerFactory,
        "create_compiler",
        staticmethod(lambda config, **_kw: _FakeCompiler(config)),
    )
    return _FakeCompiler


@pytest.mark.usefixtures("fake_compiler")
def test_should_build_each_target_and_merge_the_bundle(project: Path) -> None:
    config = _config()

    result = CompilerService(config).compile(compiler="PyInstaller")

    bundle = project / "dist" / "MyApp"
    assert sorted(p.name for p in bundle.iterdir()) == [
        "MyApp-cli.exe",
        "MyApp.exe",
        "_internal",
    ]
    assert (bundle / "MyApp.exe").read_text() == "console=False"
    assert (bundle / "MyApp-cli.exe").read_text() == "console=True"
    assert result.zip_needed is True
    assert not (project / "dist" / ".ezcompiler-staging").exists()


@pytest.fixture
def stale_bundle(project: Path) -> Path:
    """The output folder, with files an older build left there."""
    bundle = project / "dist" / "MyApp"
    (bundle / "_internal" / "dropped").mkdir(parents=True)
    (bundle / "_internal" / "dropped" / "old.pyd").write_bytes(b"old")
    (bundle / "old_data.json").write_text("{}", encoding="utf-8")
    return bundle


@pytest.mark.usefixtures("fake_compiler")
def test_should_drop_files_of_a_previous_build(stale_bundle: Path) -> None:
    CompilerService(_config()).compile(compiler="PyInstaller")

    assert sorted(p.name for p in stale_bundle.rglob("*")) == [
        "MyApp-cli.exe",
        "MyApp.exe",
        "_internal",
        "python.dll",
    ]


@pytest.mark.usefixtures("fake_compiler")
def test_should_keep_the_output_folder_when_reusing_a_build(
    stale_bundle: Path,
) -> None:
    CompilerService(_config()).use_existing_build(compiler="PyInstaller")

    assert (stale_bundle / "old_data.json").is_file()


@pytest.mark.usefixtures("fake_compiler")
def test_clearing_should_keep_the_tuf_tree_and_inputs(stale_bundle: Path) -> None:
    """The TUF tree and its private keys default to <output_folder>/repo."""
    kept = [
        stale_bundle / "repo" / "keystore" / "root",
        stale_bundle / "repo" / "metadata" / "root.json",
        stale_bundle / "published" / "MyApp-1.1.0.zip",
        stale_bundle / "assets" / "logo.png",
    ]
    for path in kept:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"keep")
    (stale_bundle / "assets" / "old.png").write_bytes(b"old")
    config = _config(
        include_files={"files": ["dist/MyApp/assets/logo.png"], "folders": []},
        upload={"release_endpoint": "dist/MyApp/published"},
    )

    CompilerService(config).compile(compiler="PyInstaller")

    assert all(path.read_bytes() == b"keep" for path in kept)
    assert not (stale_bundle / "assets" / "old.png").exists()
    assert not (stale_bundle / "old_data.json").exists()


@pytest.mark.usefixtures("fake_compiler")
def test_clearing_should_keep_a_publication_folder_set_by_a_variable(
    stale_bundle: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("EZ_ROOT", str(stale_bundle))
    monkeypatch.delenv("EZ_UNSET", raising=False)
    published = stale_bundle / "published" / "MyApp.zip"
    published.parent.mkdir()
    published.write_bytes(b"keep")
    config = _config(
        upload={
            "repo_endpoint": "%EZ_UNSET%/app",
            "release_endpoint": "%EZ_ROOT%/published",
        },
    )

    CompilerService(config).compile(compiler="PyInstaller")

    assert published.read_bytes() == b"keep"
    assert not (stale_bundle / "old_data.json").exists()


@pytest.mark.usefixtures("fake_compiler")
@pytest.mark.parametrize("output_folder", [".", "app"])
def test_should_not_clear_a_folder_holding_the_project(
    project: Path, output_folder: str, caplog: pytest.LogCaptureFixture
) -> None:
    CompilerService(_config(output_folder=output_folder)).compile(
        compiler="PyInstaller"
    )

    assert (project / "app" / "gui.py").is_file()
    assert (project / "app" / "cli.py").is_file()
    assert "it is not cleared" in caplog.text


@pytest.mark.usefixtures("fake_compiler")
def test_clearing_should_not_follow_links(stale_bundle: Path, project: Path) -> None:
    outside = project / "shared"
    outside.mkdir()
    (outside / "data.txt").write_text("x", encoding="utf-8")
    try:
        (stale_bundle / "link").symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("symlinks are not available")

    CompilerService(_config()).compile(compiler="PyInstaller")

    assert not (stale_bundle / "link").exists()
    assert (outside / "data.txt").is_file()


def test_should_build_only_the_selected_targets(
    fake_compiler: type[_FakeCompiler],
) -> None:
    CompilerService(_config()).compile(compiler="PyInstaller", targets=["cli"])

    assert [c.executable_name for c in fake_compiler.built] == ["MyApp-cli"]


@pytest.mark.usefixtures("fake_compiler")
def test_should_refuse_a_selection_without_targets() -> None:
    config = CompilerConfig(
        version="1.0.0",
        project_name="MyApp",
        main_file="app/gui.py",
        include_files={"files": [], "folders": []},
        output_folder=Path("dist"),
        compiler="PyInstaller",
    )

    service = CompilerService(config)

    with pytest.raises(ConfigurationError, match="declares no targets"):
        service.compile(targets=["gui"])


@pytest.mark.usefixtures("fake_compiler")
def test_should_stop_on_a_merge_conflict_and_keep_staging(
    project: Path, monkeypatch
) -> None:
    original = _FakeCompiler.compile

    def _compile(self: _FakeCompiler, console: bool = True) -> None:
        _FakeCompiler.shared_content = self.config.executable_name.encode()
        original(self, console)

    monkeypatch.setattr(_FakeCompiler, "compile", _compile)

    service = CompilerService(_config())

    with pytest.raises(CompilationError, match=r"_internal.python\.dll \(gui / cli\)"):
        service.compile(compiler="PyInstaller")

    assert (project / "dist" / ".ezcompiler-staging" / "cli").is_dir()
    assert not (project / "dist" / "MyApp" / "MyApp.exe").exists()


def test_merge_should_accept_rebuilt_but_equal_archives(tmp_path: Path) -> None:
    for name, level in (("a", 0), ("b", 9)):
        folder = tmp_path / name
        folder.mkdir()
        with zipfile.ZipFile(
            folder / "base_library.zip",
            "w",
            compression=zipfile.ZIP_DEFLATED,
            compresslevel=level,
        ) as archive:
            archive.writestr("os.pyc", b"x" * 1000)

    count = CompilerUtils.merge_target_outputs(
        {"a": tmp_path / "a", "b": tmp_path / "b"}, tmp_path / "bundle"
    )

    assert count == 1
    assert (tmp_path / "bundle" / "base_library.zip").is_file()


def test_merge_should_reject_archives_with_other_members(tmp_path: Path) -> None:
    for name in ("a", "b"):
        folder = tmp_path / name
        folder.mkdir()
        with zipfile.ZipFile(folder / "lib.zip", "w") as archive:
            archive.writestr(f"{name}.pyc", b"x")

    with pytest.raises(Exception, match="lib.zip"):
        CompilerUtils.merge_target_outputs(
            {"a": tmp_path / "a", "b": tmp_path / "b"}, tmp_path / "bundle"
        )


# ///////////////////////////////////////////////////////////////
# CX_FREEZE (ONE BUILD FOR ALL TARGETS)
# ///////////////////////////////////////////////////////////////


@pytest.fixture
def captured_setup(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    calls: list[dict[str, Any]] = []
    monkeypatch.setattr(
        CompilerFactory, "_check_compiler_available", staticmethod(lambda _n: None)
    )
    monkeypatch.setattr(
        CxFreezeCompiler,
        "_run_setup_subprocess",
        lambda _self, setup_config: calls.append(setup_config),
    )
    return calls


def test_cx_freeze_should_build_every_target_in_one_run(
    captured_setup: list[dict[str, Any]],
) -> None:
    config = _config(compilation={"compiler": "Cx_Freeze", "console": False})

    CompilerService(config).compile(compiler="Cx_Freeze")

    assert len(captured_setup) == 1
    entries = captured_setup[0]["executables"]
    assert [e["target_name"] for e in entries] == ["MyApp.exe", "MyApp-cli.exe"]
    assert [e["main_file"] for e in entries] == ["app/gui.py", "app/cli.py"]
    assert entries[1]["base"] is None  # console
    assert captured_setup[0]["build_exe_options"]["build_exe"] == str(
        Path("dist/MyApp")
    )


@pytest.mark.usefixtures("captured_setup")
def test_cx_freeze_should_drop_files_of_a_previous_build(stale_bundle: Path) -> None:
    CompilerService(_config()).compile(compiler="Cx_Freeze")

    assert not (stale_bundle / "old_data.json").exists()


def test_cx_freeze_should_merge_differing_module_lists(
    captured_setup: list[dict[str, Any]],
) -> None:
    config = _config(
        compilation={"compiler": "Cx_Freeze"},
        excludes=["tkinter", "unittest"],
        targets={
            "gui": {"main_file": "app/gui.py", "primary": True, "packages": ["qt"]},
            "cli": {"main_file": "app/cli.py", "excludes": ["unittest"]},
        },
    )

    CompilerService(config).compile(compiler="Cx_Freeze")

    options = captured_setup[0]["build_exe_options"]
    assert options["packages"] == ["qt"]
    # tkinter is needed by cli: only the shared exclude remains.
    assert options["excludes"] == ["unittest"]


def test_cx_freeze_should_refuse_per_target_build_options(
    captured_setup: list[dict[str, Any]],
) -> None:
    config = _config(
        compilation={"compiler": "Cx_Freeze"},
        targets={
            "gui": {"main_file": "app/gui.py", "primary": True},
            "cli": {
                "main_file": "app/cli.py",
                "cx_freeze": {"zip_include_packages": ["*"]},
            },
        },
    )

    service = CompilerService(config)

    with pytest.raises(CompilationError, match="same for all"):
        service.compile(compiler="Cx_Freeze")
    assert captured_setup == []


def test_cx_freeze_single_project_keeps_one_executable(
    captured_setup: list[dict[str, Any]],
) -> None:
    config = CompilerConfig(
        version="1.0.0",
        project_name="MyApp",
        main_file="app/gui.py",
        include_files={"files": [], "folders": []},
        output_folder=Path("dist"),
    )

    CxFreezeCompiler(config).compile(console=False)

    (entry,) = captured_setup[0]["executables"]
    assert entry["target_name"] == "MyApp.exe"


def test_compilers_should_name_the_executable_after_the_target() -> None:
    cli = _config().for_target("cli")

    pyinstaller_cmd = PyInstallerCompiler(cli)._build_command(True, False)
    nuitka_cmd = NuitkaCompiler(cli)._build_command(True, False)

    assert "--name=MyApp-cli" in pyinstaller_cmd
    assert "--output-filename=MyApp-cli" in nuitka_cmd


# ///////////////////////////////////////////////////////////////
# PIPELINE
# ///////////////////////////////////////////////////////////////


def _pipeline(config: CompilerConfig) -> tuple[EzCompiler, MagicMock]:
    service = MagicMock()
    service.compile.return_value = MagicMock(zip_needed=True)
    compiler = EzCompiler(config=config, compiler_service_factory=lambda _c: service)
    compiler._template_service = MagicMock()
    compiler._printer = MagicMock()
    compiler._pipeline_service.build_installer = MagicMock()
    compiler._pipeline_service.zip_artifact = MagicMock()
    return compiler, service


def test_partial_selection_should_skip_zip_and_installer() -> None:
    config = _config(installer={"enabled": True})
    compiler, service = _pipeline(config)

    compiler.run_pipeline(targets=["cli"])

    assert service.compile.call_args.kwargs["targets"] == ["cli"]
    compiler._pipeline_service.zip_artifact.assert_not_called()
    compiler._pipeline_service.build_installer.assert_not_called()
    compiler._printer.warning.assert_called_once()


def test_full_selection_should_run_every_stage() -> None:
    config = _config(installer={"enabled": True})
    compiler, _service = _pipeline(config)

    compiler.run_pipeline(targets=["gui", "cli"])

    compiler._pipeline_service.zip_artifact.assert_called_once()
    compiler._pipeline_service.build_installer.assert_called_once()


def test_partial_selection_should_refuse_required_and_skip_build() -> None:
    compiler, _service = _pipeline(_config())

    with pytest.raises(ConfigurationError, match="required"):
        compiler.run_pipeline(targets=["cli"], required=True)
    with pytest.raises(ConfigurationError, match="skip_build"):
        compiler.run_pipeline(targets=["cli"], skip_build=True)


def test_version_step_should_write_one_file_per_target(project: Path) -> None:
    compiler = EzCompiler(config=_config())
    compiler._version_step(MagicMock())

    gui = (project / "version_info.gui.txt").read_text(encoding="utf-8")
    cli = (project / "version_info.cli.txt").read_text(encoding="utf-8")
    assert "'MyApp.exe'" in gui
    assert "'MyApp-cli.exe'" in cli


# ///////////////////////////////////////////////////////////////
# INSTALLER
# ///////////////////////////////////////////////////////////////


def test_target_layout_should_describe_the_installer() -> None:
    config = _config(
        targets={
            "gui": {"main_file": "app/gui.py", "primary": True},
            "tray": {"main_file": "app/gui.py", "exe_name": "MyTray"},
            "cli": {"main_file": "app/cli.py", "console": True},
        }
    )

    layout = InstallerService.target_layout(config)

    assert layout == {
        "main_exe": "MyApp.exe",
        "shortcuts": (("MyTray", "MyTray.exe"),),
        "path_task": True,
    }


def test_target_layout_is_empty_without_targets() -> None:
    config = CompilerConfig(
        version="1.0.0",
        project_name="MyApp",
        main_file="app/gui.py",
        include_files={"files": [], "folders": []},
        output_folder=Path("dist"),
    )

    assert InstallerService.target_layout(config)["main_exe"] == ""


def test_render_iss_should_add_shortcuts_and_the_path_task() -> None:
    script = render_iss(
        InstallerConfig(enabled=True),
        project_name="MyApp",
        company_name="Acme",
        icon="",
        standalone=True,
        main_exe="MyApp.exe",
        shortcuts=[("MyTray", "MyTray.exe")],
        path_task=True,
    )

    assert '#define MainExe "MyApp.exe"' in script
    assert 'Name: "{group}\\MyTray"; Filename: "{app}\\MyTray.exe"' in script
    assert 'Name: "addtopath"' in script
    assert "Tasks: addtopath" in script
    assert "function EzNeedsAddPath" in script


def test_render_iss_add_to_path_should_win_over_the_task() -> None:
    script = render_iss(
        InstallerConfig(enabled=True, add_to_path=True),
        project_name="MyApp",
        company_name="Acme",
        icon="",
        standalone=False,
        path_task=True,
    )

    assert 'Name: "addtopath"' not in script
    assert "Tasks: addtopath" not in script
    assert 'ValueName: "Path"' in script


def test_render_iss_without_targets_is_unchanged() -> None:
    script = render_iss(
        InstallerConfig(enabled=True),
        project_name="MyApp",
        company_name="Acme",
        icon="",
        standalone=True,
    )

    assert '#define MainExe "MyApp.exe"' in script
    assert "addtopath" not in script
    assert "[Registry]" not in script


# ///////////////////////////////////////////////////////////////
# CLI
# ///////////////////////////////////////////////////////////////


def test_targets_command_should_list_the_targets(monkeypatch) -> None:
    messages: list[str] = []
    monkeypatch.setattr(
        "ezcompiler.interfaces.cli_interface.ConfigService.build_compiler_config",
        staticmethod(lambda **_kw: _config()),
    )
    monkeypatch.setattr(
        "ezcompiler.interfaces.cli_interface._get_printer",
        lambda: MagicMock(info=messages.append),
    )

    result = CliRunner().invoke(main, ["targets"])

    assert result.exit_code == 0, result.output
    assert any("* gui" in m and "MyApp.exe" in m for m in messages)
    assert any("cli" in m and "MyApp-cli.exe" in m and "console" in m for m in messages)


def test_compile_should_forward_the_target_selection(monkeypatch) -> None:
    calls: list[dict[str, Any]] = []
    monkeypatch.setattr(
        "ezcompiler.interfaces.cli_interface.ConfigService.build_compiler_config",
        staticmethod(lambda **_kw: _config()),
    )
    monkeypatch.setattr(
        "ezcompiler.interfaces.python_api.EzCompiler.run_pipeline",
        lambda _self, **kw: calls.append(kw),
    )

    result = CliRunner().invoke(main, ["compile", "--target", "cli", "--no-console"])

    assert result.exit_code == 0, result.output
    assert calls[0]["targets"] == ["cli"]


def test_compile_console_flag_should_need_one_target(monkeypatch) -> None:
    monkeypatch.setattr(
        "ezcompiler.interfaces.cli_interface.ConfigService.build_compiler_config",
        staticmethod(lambda **_kw: _config()),
    )
    monkeypatch.setattr(
        "ezcompiler.interfaces.python_api.EzCompiler.run_pipeline",
        lambda _self, **_kw: None,
    )

    result = CliRunner().invoke(main, ["compile", "--console"])

    assert result.exit_code == 1


def test_console_override_should_change_only_the_selected_target() -> None:
    from ezcompiler.interfaces.cli_interface import _apply_console_override

    config = _apply_console_override(_config(), False, ["cli"])

    assert config.targets["cli"].console is False
    assert config.targets["gui"].console is False


@pytest.mark.parametrize("fmt", ["yaml", "json", "pyproject"])
def test_generate_config_should_declare_targets(project: Path, fmt: str) -> None:
    result = CliRunner().invoke(
        main,
        [
            "generate",
            "config",
            "-n",
            "MyApp",
            "--format",
            fmt,
            "-t",
            "gui=app/gui.py",
            "-t",
            "cli=app/cli.py",
        ],
    )
    assert result.exit_code == 0, result.output

    if fmt == "pyproject":
        config = ConfigService.build_compiler_config(search_dir=project)
    else:
        name = f"ezcompiler.{fmt}"
        if fmt == "json":
            json.loads((project / name).read_text(encoding="utf-8"))
        config = ConfigService.build_compiler_config(config_path=project / name)
    assert list(config.targets) == ["gui", "cli"]
    assert config.targets["gui"].primary
    assert config.main_file == "app/gui.py"


def test_generate_config_should_reject_a_duplicate_target() -> None:
    result = CliRunner().invoke(
        main, ["generate", "config", "-n", "MyApp", "-t", "a", "-t", "a"]
    )

    assert result.exit_code != 0


def test_flatten_should_handle_an_executable_named_like_its_folder(
    project: Path,
) -> None:
    config = CompilerConfig(
        version="1.0.0",
        project_name="MyApp",
        main_file="app/gui.py",
        include_files={"files": [], "folders": []},
        output_folder=project / "dist",
    )
    nested = project / "dist" / "MyApp"
    (nested / "_internal").mkdir(parents=True)
    # Linux: no extension, the executable has the folder's name.
    (nested / "MyApp").write_text("elf", encoding="utf-8")

    PyInstallerCompiler(config)._flatten_output(nested)

    assert (project / "dist" / "MyApp").read_text(encoding="utf-8") == "elf"
    assert (project / "dist" / "_internal").is_dir()
