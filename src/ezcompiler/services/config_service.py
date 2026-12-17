# ///////////////////////////////////////////////////////////////
# CONFIG_SERVICE - Configuration orchestration service
# Project: ezcompiler
# ///////////////////////////////////////////////////////////////

"""
Configuration service - Configuration loading and cascade orchestration.

This module provides the ConfigService class that orchestrates configuration
loading from multiple sources (pyproject.toml, YAML, JSON) with a cascade
merge system and CLI overrides.

Services layer can use WARNING and ERROR log levels.
"""

from __future__ import annotations

# ///////////////////////////////////////////////////////////////
# IMPORTS
# ///////////////////////////////////////////////////////////////
# Standard library imports
from pathlib import Path
from typing import Any

# Local imports
from ..shared import CompilerConfig
from ..shared.exceptions import ConfigurationError
from ..shared.exceptions.utils import (
    ConfigFileNotFoundError,
    ConfigFileParseError,
)
from ..utils._config_utils import ConfigUtils

# ///////////////////////////////////////////////////////////////
# CONSTANTS
# ///////////////////////////////////////////////////////////////

_TOML_SUFFIX = ".toml"

# ///////////////////////////////////////////////////////////////
# CLASSES
# ///////////////////////////////////////////////////////////////


class ConfigService:
    """
    Configuration orchestration service.

    Orchestrates configuration loading from multiple sources with a cascade
    merge system. Sources are merged in priority order (later wins):

    1. pyproject.toml [project] + [tool.ezcompiler] (base)
    2. ezcompiler.yaml or ezcompiler.json (override)
    3. CLI arguments (final override)

    Example:
        >>> config = ConfigService.build_compiler_config()
        >>> config = ConfigService.build_compiler_config(
        ...     config_path=Path("ezcompiler.yaml"),
        ...     cli_overrides={"compiler": "PyInstaller"},
        ... )
    """

    # ////////////////////////////////////////////////
    # CONFIG LOADING
    # ////////////////////////////////////////////////

    @staticmethod
    def load_config(
        config_path: Path | None = None,
        pyproject_path: Path | None = None,
        cli_overrides: dict[str, Any] | None = None,
        search_dir: Path | None = None,
    ) -> dict[str, Any]:
        """
        Load configuration with full cascade.

        Merges configuration from multiple sources in priority order:
        1. pyproject.toml [project] + [tool.ezcompiler] (base layer)
        2. ezcompiler.yaml or .json - explicit or auto-discovered (override)
        3. CLI overrides (final override)

        Args:
            config_path: Explicit config file path for YAML/JSON (skips auto-discovery)
            pyproject_path: Explicit pyproject.toml path (default: search_dir/pyproject.toml)
            cli_overrides: Dict of CLI-provided overrides (only non-default values)
            search_dir: Directory to search for config files (default: cwd)

        Returns:
            dict[str, Any]: Merged configuration dictionary

        Raises:
            ConfigurationError: If no configuration source found or loading fails
        """
        search_dir = search_dir or Path.cwd()
        merged: dict[str, Any] = {}

        try:
            # Step 1: pyproject.toml as base layer
            merged = ConfigService._load_pyproject_layer(
                pyproject_path, search_dir, merged
            )

            # Step 2: YAML/JSON overlay (explicit or auto-discovered)
            merged = ConfigService._load_config_file_layer(
                config_path, search_dir, merged
            )

            # Step 3: CLI overrides (final layer)
            if cli_overrides:
                merged = ConfigUtils.merge_config_dicts(merged, cli_overrides)

            if not merged:
                raise ConfigurationError(
                    "No configuration source found. Provide a config file, "
                    "add [tool.ezcompiler] to pyproject.toml, or use CLI options."
                )

            return merged

        except ConfigurationError:
            raise
        except (ConfigFileNotFoundError, ConfigFileParseError) as e:
            raise ConfigurationError(f"Configuration loading failed: {e}") from e
        except Exception as e:
            raise ConfigurationError(
                f"Unexpected error loading configuration: {e}"
            ) from e

    # ////////////////////////////////////////////////
    # CONFIG BUILDING
    # ////////////////////////////////////////////////

    @staticmethod
    def build_compiler_config(
        config_path: Path | None = None,
        pyproject_path: Path | None = None,
        cli_overrides: dict[str, Any] | None = None,
        search_dir: Path | None = None,
    ) -> CompilerConfig:
        """
        Load configuration and create a CompilerConfig instance.

        Convenience method that combines load_config() with
        CompilerConfig.from_dict().

        Args:
            config_path: Explicit config file path for YAML/JSON
            pyproject_path: Explicit pyproject.toml path
            cli_overrides: Dict of CLI-provided overrides
            search_dir: Directory to search for config files (default: cwd)

        Returns:
            CompilerConfig: Validated configuration instance

        Raises:
            ConfigurationError: If configuration is invalid or not found
        """
        config_dict = ConfigService.load_config(
            config_path=config_path,
            pyproject_path=pyproject_path,
            cli_overrides=cli_overrides,
            search_dir=search_dir,
        )

        try:
            return CompilerConfig.from_dict(config_dict)
        except Exception as e:
            raise ConfigurationError(f"Failed to build CompilerConfig: {e}") from e

    # ////////////////////////////////////////////////
    # UTILITIES (public, for use by interfaces layer)
    # ////////////////////////////////////////////////

    @staticmethod
    def load_pyproject_as_dict(pyproject_path: Path) -> dict[str, Any]:
        """
        Load and extract configuration from a pyproject.toml file.

        Args:
            pyproject_path: Path to the pyproject.toml file

        Returns:
            dict[str, Any]: Extracted configuration dictionary

        Raises:
            ConfigurationError: If the file cannot be loaded or parsed
        """
        try:
            toml_data = ConfigUtils.load_toml_config(pyproject_path)
            return ConfigUtils.extract_pyproject_config(toml_data)
        except (ConfigFileNotFoundError, ConfigFileParseError) as e:
            raise ConfigurationError(f"Failed to load pyproject.toml: {e}") from e

    @staticmethod
    def merge_configs(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
        """
        Deep-merge two configuration dictionaries (override wins on conflicts).

        Args:
            base: Base configuration dictionary
            override: Override dictionary (values win over base)

        Returns:
            dict[str, Any]: Merged configuration dictionary
        """
        return ConfigUtils.merge_config_dicts(base, override)

    # ////////////////////////////////////////////////
    # PRIVATE HELPERS
    # ////////////////////////////////////////////////

    @staticmethod
    def _load_pyproject_layer(
        pyproject_path: Path | None,
        search_dir: Path,
        merged: dict[str, Any],
    ) -> dict[str, Any]:
        """
        Load pyproject.toml as the base configuration layer.

        Args:
            pyproject_path: Explicit pyproject.toml path or None for auto-discovery
            search_dir: Directory to search in
            merged: Current merged config dict

        Returns:
            dict[str, Any]: Updated merged config

        Raises:
            ConfigFileNotFoundError: If an explicit pyproject_path does not exist
        """
        if pyproject_path is not None:
            # An explicitly requested file must exist: load_toml_config raises.
            toml_path = pyproject_path
        else:
            toml_path = search_dir / "pyproject.toml"
            if not toml_path.exists():
                return merged

        toml_data = ConfigUtils.load_toml_config(toml_path)
        pyproject_config = ConfigUtils.extract_pyproject_config(toml_data)
        pyproject_config = ConfigService._resolve_target_files(
            pyproject_config, toml_path.parent
        )
        if pyproject_config:
            merged = ConfigUtils.merge_config_dicts(merged, pyproject_config)
        return merged

    @staticmethod
    def _load_config_file_layer(
        config_path: Path | None,
        search_dir: Path,
        merged: dict[str, Any],
    ) -> dict[str, Any]:
        """
        Load YAML/JSON config file as overlay layer.

        Args:
            config_path: Explicit config path or None for auto-discovery
            search_dir: Directory to search in
            merged: Current merged config dict

        Returns:
            dict[str, Any]: Updated merged config
        """
        path = config_path
        if path is None:
            # Auto-discover (YAML/JSON only, pyproject already handled)
            discovered = ConfigUtils.discover_config_file(search_dir)
            if discovered and discovered.suffix.lower() != _TOML_SUFFIX:
                path = discovered
        if path is None:
            return merged

        overlay = ConfigService._load_file_by_extension(path)
        overlay = ConfigService._resolve_target_files(overlay, Path(path).parent)
        return ConfigUtils.merge_config_dicts(merged, overlay)

    @staticmethod
    def _resolve_target_files(layer: dict[str, Any], base_dir: Path) -> dict[str, Any]:
        """
        Replace each ``file = "..."`` target by the content of that file.

        A relative path is read from the directory of the file declaring the
        target. Keys written next to ``file`` win over the file's content,
        with the same merge rules as the config layers.

        Args:
            layer: One config layer (pyproject or YAML/JSON overlay)
            base_dir: Directory of the file the layer comes from

        Returns:
            dict[str, Any]: The layer, its target files loaded

        Raises:
            ConfigurationError: If ``file`` is not a string, the file cannot be
                read, or it declares a ``file`` of its own
        """
        targets = layer.get("targets")
        if not isinstance(targets, dict):
            return layer

        resolved: dict[str, Any] = {}
        for name, target in targets.items():
            if not isinstance(target, dict) or "file" not in target:
                resolved[name] = target
                continue
            inline = dict(target)
            file_value = inline.pop("file")
            if not isinstance(file_value, str) or not file_value.strip():
                raise ConfigurationError(
                    f"Target '{name}': 'file' must be a path to a YAML, JSON "
                    "or TOML file."
                )
            target_path = Path(file_value)
            if not target_path.is_absolute():
                target_path = base_dir / target_path
            content = ConfigService._load_target_file(name, target_path)
            resolved[name] = ConfigUtils.merge_config_dicts(content, inline)
        return {**layer, "targets": resolved}

    @staticmethod
    def _load_target_file(name: str, path: Path) -> dict[str, Any]:
        """Load one target file (YAML, JSON, or a TOML table)."""
        suffix = path.suffix.lower()
        try:
            if suffix in (".yaml", ".yml"):
                content = ConfigUtils.load_yaml_config(path)
            elif suffix == ".json":
                content = ConfigUtils.load_json_config(path)
            elif suffix == _TOML_SUFFIX:
                content = ConfigUtils.load_toml_config(path)
            else:
                raise ConfigurationError(
                    f"Target '{name}': unsupported file format '{suffix}' "
                    f"({path}). Use .yaml, .json or .toml."
                )
        except (ConfigFileNotFoundError, ConfigFileParseError) as e:
            raise ConfigurationError(f"Target '{name}': {e}") from e
        if "file" in content:
            raise ConfigurationError(
                f"Target '{name}': {path} declares 'file' itself; a target "
                "file cannot point to another one."
            )
        return content

    @staticmethod
    def _load_file_by_extension(path: Path) -> dict[str, Any]:
        """
        Load a config file based on its extension.

        Args:
            path: Path to the config file

        Returns:
            dict[str, Any]: Parsed configuration dictionary

        Raises:
            ConfigFileNotFoundError: If file not found
            ConfigFileParseError: If parsing fails
            ConfigurationError: If extension is unsupported
        """
        suffix = path.suffix.lower()
        if suffix in (".yaml", ".yml"):
            return ConfigUtils.load_yaml_config(path)
        if suffix == ".json":
            return ConfigUtils.load_json_config(path)
        if suffix == _TOML_SUFFIX:
            toml_data = ConfigUtils.load_toml_config(path)
            return ConfigUtils.extract_pyproject_config(toml_data)
        raise ConfigurationError(f"Unsupported config file format: {suffix}")
