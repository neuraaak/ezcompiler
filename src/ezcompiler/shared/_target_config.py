# ///////////////////////////////////////////////////////////////
# TARGET_CONFIG - Per-executable build target
# Project: ezcompiler
# ///////////////////////////////////////////////////////////////

"""
Target configuration - One executable of a multi-executable project.

A project may declare several build targets under
``[tool.ezcompiler.targets.<name>]``: each one produces its own executable,
and all of them land in the same bundle (one zip, one installer, one eztuf
update). Target names carry no meaning: ``gui`` and ``cli`` are as valid as
``admin`` or ``worker``. A target only holds what may differ from one
executable to the next; everything that describes the bundle itself stays a
project setting.
"""

from __future__ import annotations

import re

# ///////////////////////////////////////////////////////////////
# IMPORTS
# ///////////////////////////////////////////////////////////////
# Standard library imports
from dataclasses import dataclass, field
from typing import Any

# Local imports
from .exceptions import ConfigurationError

# ///////////////////////////////////////////////////////////////
# CONSTANTS
# ///////////////////////////////////////////////////////////////

# A target name becomes a folder name (staging) and part of a file name
# (default executable, version file): keep it portable.
_TARGET_NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")

# Per-compiler sections a target may refine (merged key by key over the
# project's section of the same name).
TARGET_COMPILER_SECTIONS = frozenset({"pyinstaller", "cx_freeze", "nuitka"})

# Keys a target accepts at its top level.
_TARGET_LIST_KEYS = ("packages", "includes", "excludes")
TARGET_KEYS = frozenset(
    {
        "main_file",
        "exe_name",
        "primary",
        "console",
        "icon",
        "compilation",
        *_TARGET_LIST_KEYS,
        *TARGET_COMPILER_SECTIONS,
    }
)

# ///////////////////////////////////////////////////////////////
# CLASSES
# ///////////////////////////////////////////////////////////////


@dataclass(frozen=True)
class TargetConfig:
    """
    One executable of a multi-executable project.

    ``None`` means "inherit the project value". ``exe_name``, ``primary``
    and ``console`` are filled in by ``CompilerConfig`` once every target is
    known, so a resolved target always carries concrete values for them.

    Attributes:
        name: Target name, free-form (``gui``, ``cli``, ``worker``...)
        main_file: Entry-point script of this executable
        exe_name: Executable name without extension ("" = default)
        primary: Main executable of the bundle (shortcut, installer MainExe)
        console: Show a console window (None = project value)
        icon: Executable icon (None = project value)
        packages: Packages to include (None = project list; a list replaces it)
        includes: Modules to include (None = project list; a list replaces it)
        excludes: Modules to exclude (None = project list; a list replaces it)
        compiler_sections: Per-compiler options, keyed by section name
            (``pyinstaller``, ``cx_freeze``, ``nuitka``), merged key by key
            over the project's section
    """

    name: str
    main_file: str
    exe_name: str = ""
    primary: bool = False
    console: bool | None = None
    icon: str | None = None
    packages: list[str] | None = None
    includes: list[str] | None = None
    excludes: list[str] | None = None
    compiler_sections: dict[str, dict[str, Any]] = field(default_factory=dict)

    # ////////////////////////////////////////////////
    # PARSING
    # ////////////////////////////////////////////////

    @classmethod
    def from_dict(cls, name: str, raw: Any) -> TargetConfig:
        """
        Build a target from its config table.

        Args:
            name: Target name (the key under ``targets``)
            raw: The target's table

        Returns:
            TargetConfig: The parsed target (not yet resolved)

        Raises:
            ConfigurationError: If the name is invalid, a key is unknown or
                belongs to the whole project, or a value has the wrong type
        """
        if not isinstance(name, str) or not _TARGET_NAME_RE.fullmatch(name):
            raise ConfigurationError(
                f"Invalid target name {name!r}: use letters, digits, '.', '_' "
                "or '-', starting with a letter or a digit."
            )
        if not isinstance(raw, dict):
            raise ConfigurationError(
                f"Target '{name}' must be a table, not a {type(raw).__name__}."
            )
        if "file" in raw:
            raise ConfigurationError(
                f"Target '{name}': 'file' is resolved when the configuration "
                "is loaded from disk (ConfigService). Pass the file's content "
                "directly when building the configuration in Python."
            )
        values = dict(raw)
        cls._flatten_compilation(name, values)
        cls._reject_unknown_keys(name, values)

        main_file = values.get("main_file")
        if not isinstance(main_file, str) or not main_file.strip():
            raise ConfigurationError(f"Target '{name}': 'main_file' is required.")

        sections: dict[str, dict[str, Any]] = {}
        for section in TARGET_COMPILER_SECTIONS:
            if section not in values:
                continue
            content = values[section]
            if not isinstance(content, dict):
                raise ConfigurationError(
                    f"Target '{name}': section '{section}' must be a table."
                )
            sections[section] = dict(content)

        return cls(
            name=name,
            main_file=main_file,
            exe_name=cls._optional_str(name, values, "exe_name") or "",
            primary=cls._optional_bool(name, values, "primary") or False,
            console=cls._optional_bool(name, values, "console"),
            icon=cls._optional_str(name, values, "icon"),
            packages=cls._optional_list(name, values, "packages"),
            includes=cls._optional_list(name, values, "includes"),
            excludes=cls._optional_list(name, values, "excludes"),
            compiler_sections=sections,
        )

    @staticmethod
    def _flatten_compilation(name: str, values: dict[str, Any]) -> None:
        """Promote ``compilation.console``; refuse the project-wide keys."""
        compilation = values.pop("compilation", None)
        if compilation is None:
            return
        if not isinstance(compilation, dict):
            raise ConfigurationError(
                f"Target '{name}': section 'compilation' must be a table."
            )
        for key, value in compilation.items():
            if key != "console":
                raise ConfigurationError(
                    f"Target '{name}': 'compilation.{key}' is a project "
                    "setting: it applies to the whole bundle and cannot be "
                    "set per target."
                )
            if "console" in values:
                raise ConfigurationError(
                    f"Target '{name}': 'console' defined twice (top level and "
                    "'compilation'). Declare it only once."
                )
            values["console"] = value

    @staticmethod
    def _reject_unknown_keys(name: str, values: dict[str, Any]) -> None:
        """Name the key, and say when it is a project setting."""
        # Imported here: _compiler_config imports this module.
        from ._compiler_config import project_setting_keys

        for key in values:
            if key in TARGET_KEYS:
                continue
            if key in project_setting_keys():
                raise ConfigurationError(
                    f"Target '{name}': '{key}' is a project setting: it "
                    "applies to the whole bundle and cannot be set per target."
                )
            raise ConfigurationError(f"Target '{name}': unknown key '{key}'.")

    @staticmethod
    def _optional_str(name: str, values: dict[str, Any], key: str) -> str | None:
        value = values.get(key)
        if value is not None and not isinstance(value, str):
            raise ConfigurationError(
                f"Target '{name}': '{key}' must be a string, not "
                f"{type(value).__name__}."
            )
        return value

    @staticmethod
    def _optional_bool(name: str, values: dict[str, Any], key: str) -> bool | None:
        value = values.get(key)
        if value is not None and not isinstance(value, bool):
            raise ConfigurationError(
                f"Target '{name}': '{key}' must be true or false, not "
                f"{type(value).__name__}."
            )
        return value

    @staticmethod
    def _optional_list(name: str, values: dict[str, Any], key: str) -> list[str] | None:
        value = values.get(key)
        if value is None:
            return None
        if not isinstance(value, list) or not all(
            isinstance(item, str) for item in value
        ):
            raise ConfigurationError(
                f"Target '{name}': '{key}' must be a list of strings."
            )
        return list(value)

    # ////////////////////////////////////////////////
    # SERIALIZATION
    # ////////////////////////////////////////////////

    def to_dict(self) -> dict[str, Any]:
        """Return the target as a config table (unset values left out)."""
        result: dict[str, Any] = {"main_file": self.main_file}
        if self.exe_name:
            result["exe_name"] = self.exe_name
        if self.primary:
            result["primary"] = True
        if self.console is not None:
            result["console"] = self.console
        if self.icon is not None:
            result["icon"] = self.icon
        for key in _TARGET_LIST_KEYS:
            value = getattr(self, key)
            if value is not None:
                result[key] = list(value)
        for section, content in self.compiler_sections.items():
            result[section] = dict(content)
        return result
