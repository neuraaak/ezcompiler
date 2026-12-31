# ///////////////////////////////////////////////////////////////
# TEST COMPILERS - Unit tests for compiler modules
# Project: ezcompiler
# ///////////////////////////////////////////////////////////////

"""
Unit tests for compiler modules.

Tests the basic functionality of compiler implementations.
"""

from __future__ import annotations

# ///////////////////////////////////////////////////////////////
# IMPORTS
# ///////////////////////////////////////////////////////////////
import os
import sys
from pathlib import Path

import pytest

from ezcompiler.adapters import BaseCompiler
from ezcompiler.adapters._cx_freeze_compiler import CxFreezeCompiler
from ezcompiler.adapters._nuitka_compiler import NuitkaCompiler
from ezcompiler.adapters._pyinstaller_compiler import PyInstallerCompiler
from ezcompiler.shared import CompilerConfig
from ezcompiler.shared.exceptions import CompilationError
from ezcompiler.utils import BoundedRunResult, ProcessUtils

# ///////////////////////////////////////////////////////////////
# HELPERS
# ///////////////////////////////////////////////////////////////


def _capture_compiler_cmd(monkeypatch, captured: list[list[str]]) -> None:
    """Replace the bounded runner with a stub that records the command."""

    def fake_run_bounded(cmd, **_kwargs) -> BoundedRunResult:
        captured.append(list(cmd))
        return BoundedRunResult(
            returncode=0, timed_out=False, tail="", log_path=Path("never-created.log")
        )

    monkeypatch.setattr(ProcessUtils, "run_bounded", staticmethod(fake_run_bounded))


# ///////////////////////////////////////////////////////////////
# TESTS - COMPILER IMPORTS
# ///////////////////////////////////////////////////////////////


class TestCompilerImports:
    """Test compiler classes can be imported."""

    def test_should_be_importable_when_base_compiler_is_loaded(self) -> None:
        """Test that BaseCompiler can be imported."""
        assert BaseCompiler is not None

    def test_should_be_importable_when_cx_freeze_compiler_is_loaded(self) -> None:
        """Test that CxFreezeCompiler can be imported."""
        assert CxFreezeCompiler is not None

    def test_should_be_importable_when_pyinstaller_compiler_is_loaded(self) -> None:
        """Test that PyInstallerCompiler can be imported."""
        assert PyInstallerCompiler is not None

    def test_should_be_importable_when_nuitka_compiler_is_loaded(self) -> None:
        """Test that NuitkaCompiler can be imported."""
        assert NuitkaCompiler is not None


# ///////////////////////////////////////////////////////////////
# TESTS - COMPILER INSTANTIATION
# ///////////////////////////////////////////////////////////////


class TestCompilerInstantiation:
    """Test compiler classes can be instantiated."""

    def test_should_instantiate_when_cx_freeze_compiler_is_given_valid_config(
        self, temp_dir
    ) -> None:
        """Test that CxFreezeCompiler can be instantiated."""
        main_file = temp_dir / "main.py"
        main_file.write_text("# test")

        config = CompilerConfig(
            version="1.0.0",
            project_name="TestProject",
            main_file=str(main_file),
            include_files={"files": [], "folders": []},
            output_folder=temp_dir / "dist",
        )
        compiler = CxFreezeCompiler(config)
        assert compiler is not None
        assert isinstance(compiler, CxFreezeCompiler)

    def test_should_instantiate_when_pyinstaller_compiler_is_given_valid_config(
        self, temp_dir
    ) -> None:
        """Test that PyInstallerCompiler can be instantiated."""
        main_file = temp_dir / "main.py"
        main_file.write_text("# test")

        config = CompilerConfig(
            version="1.0.0",
            project_name="TestProject",
            main_file=str(main_file),
            include_files={"files": [], "folders": []},
            output_folder=temp_dir / "dist",
        )
        compiler = PyInstallerCompiler(config)
        assert compiler is not None
        assert isinstance(compiler, PyInstallerCompiler)

    def test_should_instantiate_when_nuitka_compiler_is_given_valid_config(
        self, temp_dir
    ) -> None:
        """Test that NuitkaCompiler can be instantiated."""
        main_file = temp_dir / "main.py"
        main_file.write_text("# test")

        config = CompilerConfig(
            version="1.0.0",
            project_name="TestProject",
            main_file=str(main_file),
            include_files={"files": [], "folders": []},
            output_folder=temp_dir / "dist",
        )
        compiler = NuitkaCompiler(config)
        assert compiler is not None
        assert isinstance(compiler, NuitkaCompiler)

    def test_should_store_config_when_cx_freeze_compiler_is_instantiated(
        self, temp_dir
    ) -> None:
        """Test that CxFreezeCompiler stores config."""
        main_file = temp_dir / "main.py"
        main_file.write_text("# test")

        config = CompilerConfig(
            version="1.0.0",
            project_name="TestProject",
            main_file=str(main_file),
            include_files={"files": [], "folders": []},
            output_folder=temp_dir / "dist",
        )
        compiler = CxFreezeCompiler(config)
        assert hasattr(compiler, "config")
        assert compiler.config == config

    def test_should_be_base_compiler_instance_when_any_compiler_is_created(
        self, temp_dir
    ) -> None:
        """Test that all compilers are instances of BaseCompiler."""
        main_file = temp_dir / "main.py"
        main_file.write_text("# test")

        config = CompilerConfig(
            version="1.0.0",
            project_name="TestProject",
            main_file=str(main_file),
            include_files={"files": [], "folders": []},
            output_folder=temp_dir / "dist",
        )
        assert isinstance(CxFreezeCompiler(config), BaseCompiler)
        assert isinstance(PyInstallerCompiler(config), BaseCompiler)
        assert isinstance(NuitkaCompiler(config), BaseCompiler)


# ///////////////////////////////////////////////////////////////
# TESTS - COMPILER NAMES
# ///////////////////////////////////////////////////////////////


class TestCompilerNames:
    """Test that compilers return correct names."""

    def test_should_return_cx_freeze_name_when_get_compiler_name_is_called(
        self, temp_dir
    ) -> None:
        """Test that CxFreezeCompiler returns correct name."""
        main_file = temp_dir / "main.py"
        main_file.write_text("# test")

        config = CompilerConfig(
            version="1.0.0",
            project_name="TestProject",
            main_file=str(main_file),
            include_files={"files": [], "folders": []},
            output_folder=temp_dir / "dist",
        )
        name = CxFreezeCompiler(config).get_compiler_name()
        assert isinstance(name, str)
        assert "freeze" in name.lower() or "cx" in name.lower()

    def test_should_return_pyinstaller_name_when_get_compiler_name_is_called(
        self, temp_dir
    ) -> None:
        """Test that PyInstallerCompiler returns correct name."""
        main_file = temp_dir / "main.py"
        main_file.write_text("# test")

        config = CompilerConfig(
            version="1.0.0",
            project_name="TestProject",
            main_file=str(main_file),
            include_files={"files": [], "folders": []},
            output_folder=temp_dir / "dist",
        )
        name = PyInstallerCompiler(config).get_compiler_name()
        assert isinstance(name, str)
        assert "pyinstaller" in name.lower()

    def test_should_return_nuitka_name_when_get_compiler_name_is_called(
        self, temp_dir
    ) -> None:
        """Test that NuitkaCompiler returns correct name."""
        main_file = temp_dir / "main.py"
        main_file.write_text("# test")

        config = CompilerConfig(
            version="1.0.0",
            project_name="TestProject",
            main_file=str(main_file),
            include_files={"files": [], "folders": []},
            output_folder=temp_dir / "dist",
        )
        name = NuitkaCompiler(config).get_compiler_name()
        assert isinstance(name, str)
        assert "nuitka" in name.lower()


# ///////////////////////////////////////////////////////////////
# TESTS - PYINSTALLER COMPILER OPTIONS
# ///////////////////////////////////////////////////////////////


class TestPyInstallerCompilerOptions:
    """Test compiler_options handling for PyInstallerCompiler."""

    def _make_compiler(self, temp_dir, compiler_options: dict) -> PyInstallerCompiler:
        main_file = temp_dir / "main.py"
        main_file.write_text("# test")
        config = CompilerConfig(
            version="1.0.0",
            project_name="TestProject",
            main_file=str(main_file),
            include_files={"files": [], "folders": []},
            output_folder=temp_dir / "dist",
            compiler_options=compiler_options,
        )
        return PyInstallerCompiler(config)

    def test_should_expand_list_option_to_multiple_flags_when_compiler_options_contains_list(
        self, temp_dir, monkeypatch
    ) -> None:
        """Each list item must produce a separate --key=item flag."""
        compiler = self._make_compiler(
            temp_dir,
            {"collect-all": ["webview", "fastexcel", "polars"]},
        )

        captured: list[list[str]] = []

        _capture_compiler_cmd(monkeypatch, captured)

        compiler.compile()

        assert captured, "the compiler was not run"
        cmd = captured[0]
        assert "--collect-all=webview" in cmd
        assert "--collect-all=fastexcel" in cmd
        assert "--collect-all=polars" in cmd

    def test_should_add_single_flag_when_compiler_options_value_is_bool_true(
        self, temp_dir, monkeypatch
    ) -> None:
        """Bool True must produce a bare --key flag (no value)."""
        compiler = self._make_compiler(temp_dir, {"strip": True})

        captured: list[list[str]] = []

        _capture_compiler_cmd(monkeypatch, captured)

        compiler.compile()

        cmd = captured[0]
        assert "--strip" in cmd
        assert not any(a.startswith("--strip=") for a in cmd)

    def test_should_omit_flag_when_compiler_options_value_is_bool_false(
        self, temp_dir, monkeypatch
    ) -> None:
        """Bool False must not add any flag to the command."""
        compiler = self._make_compiler(temp_dir, {"strip": False})

        captured: list[list[str]] = []

        _capture_compiler_cmd(monkeypatch, captured)

        compiler.compile()

        cmd = captured[0]
        assert "--strip" not in cmd

    def test_should_add_key_value_flag_when_compiler_options_value_is_string(
        self, temp_dir, monkeypatch
    ) -> None:
        """String value must produce a --key=value flag."""
        compiler = self._make_compiler(temp_dir, {"log-level": "WARN"})

        captured: list[list[str]] = []

        _capture_compiler_cmd(monkeypatch, captured)

        compiler.compile()

        cmd = captured[0]
        assert "--log-level=WARN" in cmd

    def test_should_collect_the_submodules_of_packages_only(self, temp_dir) -> None:
        compiler = self._make_compiler(temp_dir, {})
        compiler._config.packages = ["pkg"]
        compiler._config.includes = ["mod"]

        cmd = compiler._build_command(console=True, onefile=False)

        assert "--hidden-import=pkg" in cmd
        assert "--hidden-import=mod" in cmd
        assert [a for a in cmd if a.startswith("--collect")] == [
            "--collect-submodules=pkg"
        ]

    @pytest.mark.parametrize("inherited", [None, "elsewhere"])
    def test_should_let_pyinstaller_find_packages_beside_the_entry_point(
        self, temp_dir, monkeypatch, inherited
    ) -> None:
        if inherited is None:
            monkeypatch.delenv("PYTHONPATH", raising=False)
        else:
            monkeypatch.setenv("PYTHONPATH", inherited)
        seen: dict = {}

        def fake_run_bounded(_cmd, **kwargs) -> BoundedRunResult:
            seen.update(kwargs)
            return BoundedRunResult(0, False, "", Path("never-created.log"))

        monkeypatch.setattr(ProcessUtils, "run_bounded", staticmethod(fake_run_bounded))
        self._make_compiler(temp_dir, {}).compile()

        expected = [str(temp_dir.resolve())] + ([inherited] if inherited else [])
        assert seen["env"]["PYTHONPATH"].split(os.pathsep) == expected


class TestCxFreezeOptions:
    """Options split between the executable and the build_exe command."""

    @staticmethod
    def _setup_config(temp_dir, monkeypatch, **fields) -> dict:
        main_file = temp_dir / "main.py"
        main_file.write_text("# test")
        captured: list[dict] = []
        monkeypatch.setattr(
            CxFreezeCompiler,
            "_run_setup_subprocess",
            lambda _self, setup_config: captured.append(setup_config),
        )
        values = {
            "version": "1.0.0",
            "project_name": "TestProject",
            "main_file": str(main_file),
            "include_files": {"files": [], "folders": []},
            "output_folder": temp_dir / "dist",
        }
        CxFreezeCompiler(CompilerConfig(**(values | fields))).compile()
        return captured[0]

    def test_should_give_executable_options_to_the_executable(
        self, temp_dir, monkeypatch
    ) -> None:
        setup = self._setup_config(
            temp_dir,
            monkeypatch,
            compiler_options={"uac_admin": True, "include_msvcr": True},
        )

        assert setup["executables"][0]["options"]["uac_admin"] is True
        assert "uac_admin" not in setup["build_exe_options"]
        assert setup["build_exe_options"]["include_msvcr"] is True

    def test_should_fill_in_the_copyright_unless_it_is_set(
        self, temp_dir, monkeypatch
    ) -> None:
        default = self._setup_config(temp_dir, monkeypatch, company_name="Acme")
        custom = self._setup_config(
            temp_dir,
            monkeypatch,
            company_name="Acme",
            compiler_options={"copyright": "Mine"},
        )

        assert default["executables"][0]["options"]["copyright"].endswith(" Acme")
        assert custom["executables"][0]["options"]["copyright"] == "Mine"


# ///////////////////////////////////////////////////////////////
# TESTS - ONEFILE MODE RESOLUTION
# ///////////////////////////////////////////////////////////////


class TestOnefileModeResolution:
    """compiler_options.onefile drives arguments, layout and ZIP alike."""

    def _run(self, temp_dir, monkeypatch, compiler_cls, compiler_options: dict):
        import sys

        monkeypatch.setattr(sys, "argv", ["ezcompiler"])
        main_file = temp_dir / "main.py"
        main_file.write_text("# test")
        config = CompilerConfig(
            version="1.0.0",
            project_name="TestProject",
            main_file=str(main_file),
            include_files={"files": [], "folders": []},
            output_folder=temp_dir / "dist",
            compiler_options=compiler_options,
        )
        compiler = compiler_cls(config)
        captured: list[list[str]] = []
        _capture_compiler_cmd(monkeypatch, captured)
        compiler.compile()
        return captured[0], compiler

    def test_should_build_onefile_without_zip_when_pyinstaller_option_is_set(
        self, temp_dir, monkeypatch
    ) -> None:
        cmd, compiler = self._run(
            temp_dir, monkeypatch, PyInstallerCompiler, {"onefile": True}
        )

        assert cmd.count("--onefile") == 1
        assert "--onedir" not in cmd
        assert compiler.zip_needed is False

    def test_should_build_folder_with_zip_when_pyinstaller_onefile_is_false(
        self, temp_dir, monkeypatch
    ) -> None:
        cmd, compiler = self._run(
            temp_dir, monkeypatch, PyInstallerCompiler, {"onefile": False}
        )

        assert "--onedir" in cmd
        assert "--onefile" not in cmd
        assert compiler.zip_needed is True

    def test_should_build_onefile_without_zip_when_nuitka_option_is_set(
        self, temp_dir, monkeypatch
    ) -> None:
        cmd, compiler = self._run(
            temp_dir, monkeypatch, NuitkaCompiler, {"onefile": True}
        )

        assert cmd.count("--onefile") == 1
        assert "--standalone" not in cmd
        assert compiler.zip_needed is False

    def test_should_build_folder_when_nuitka_standalone_option_is_set(
        self, temp_dir, monkeypatch
    ) -> None:
        cmd, compiler = self._run(
            temp_dir, monkeypatch, NuitkaCompiler, {"standalone": True}
        )

        assert cmd.count("--standalone") == 1
        assert "--onefile" not in cmd
        assert compiler.zip_needed is True

    @pytest.mark.parametrize(
        ("mode", "flag"),
        [
            ("onefile", "--onefile"),
            ("app", "--onefile"),
            ("standalone", "--standalone"),
            ("app-dist", "--standalone"),
        ],
    )
    def test_should_translate_the_nuitka_mode_option(
        self, temp_dir, monkeypatch, mode, flag
    ) -> None:
        cmd, compiler = self._run(temp_dir, monkeypatch, NuitkaCompiler, {"mode": mode})

        assert flag in cmd
        assert not any(arg.startswith("--mode") for arg in cmd)
        assert compiler.zip_needed is (flag == "--standalone")

    def test_should_refuse_a_nuitka_mode_without_a_program(
        self, temp_dir, monkeypatch
    ) -> None:
        with pytest.raises(CompilationError, match="Unsupported Nuitka mode"):
            self._run(temp_dir, monkeypatch, NuitkaCompiler, {"mode": "module"})


class TestNuitkaCommand:
    """Arguments given to Nuitka."""

    @staticmethod
    def _command(
        temp_dir, monkeypatch, *, platform="win32", console=True, **fields
    ) -> list[str]:
        monkeypatch.setattr(sys, "argv", ["ezcompiler"])
        monkeypatch.setattr(sys, "platform", platform)
        main_file = temp_dir / "main.py"
        main_file.write_text("# test")
        values = {
            "version": "1.0.0",
            "project_name": "TestProject",
            "main_file": str(main_file),
            "include_files": {"files": [], "folders": []},
            "output_folder": temp_dir / "dist",
        }
        compiler = NuitkaCompiler(CompilerConfig(**(values | fields)))
        return compiler._build_command(console=console, onefile=False)

    def test_should_repeat_an_option_given_as_a_list(
        self, temp_dir, monkeypatch
    ) -> None:
        cmd = self._command(
            temp_dir,
            monkeypatch,
            compiler_options={"enable-plugin": ["tk-inter", "pyside6"]},
        )
        assert "--enable-plugin=tk-inter" in cmd
        assert "--enable-plugin=pyside6" in cmd

    def test_should_include_packages_with_their_submodules(
        self, temp_dir, monkeypatch
    ) -> None:
        cmd = self._command(
            temp_dir, monkeypatch, packages=["pkg", "sys"], includes=["pkg.sub"]
        )
        assert "--include-package=pkg" in cmd
        assert "--include-module=pkg.sub" in cmd
        # Nuitka crashes on --include-package with a built-in module.
        assert "--include-module=sys" in cmd

    @pytest.mark.parametrize(
        ("version", "expected"),
        [("1.2.0-rc.1", "1.2.0"), ("2.1", "2.1"), ("1.2.3.4.5", "1.2.3.4")],
    )
    def test_should_only_give_numbers_as_windows_versions(
        self, temp_dir, monkeypatch, version, expected
    ) -> None:
        cmd = self._command(temp_dir, monkeypatch, version=version, company_name="Acme")
        assert f"--product-version={expected}" in cmd
        assert f"--file-version={expected}" in cmd
        assert any(
            arg.startswith("--copyright=") and arg.endswith("Acme") for arg in cmd
        )

    @pytest.mark.parametrize(
        ("options", "expected"),
        [
            ({}, ["--msvc=latest"]),
            ({"zig": False}, ["--msvc=latest"]),
            ({"zig": True}, ["--zig"]),
            ({"msvc": "14.3"}, ["--msvc=14.3"]),
        ],
    )
    def test_should_select_a_single_c_compiler_on_windows(
        self, temp_dir, monkeypatch, options, expected
    ) -> None:
        cmd = self._command(temp_dir, monkeypatch, compiler_options=options)
        assert [arg for arg in cmd if arg.startswith(("--msvc", "--zig"))] == expected

    @pytest.mark.parametrize(
        ("console", "options", "expected"),
        [
            (True, {}, []),
            (False, {}, ["disable"]),
            (False, {"windows-console-mode": "attach"}, ["attach"]),
        ],
    )
    def test_should_set_the_console_mode_on_windows(
        self, temp_dir, monkeypatch, console, options, expected
    ) -> None:
        cmd = self._command(
            temp_dir, monkeypatch, console=console, compiler_options=options
        )
        prefix = "--windows-console-mode="
        modes = [arg.removeprefix(prefix) for arg in cmd if arg.startswith(prefix)]
        assert modes == expected

    def test_should_not_pass_windows_options_elsewhere(
        self, temp_dir, monkeypatch
    ) -> None:
        cmd = self._command(temp_dir, monkeypatch, platform="linux", console=False)
        assert not any(
            arg.startswith(("--msvc", "--windows", "--product")) for arg in cmd
        )
