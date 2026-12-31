# ///////////////////////////////////////////////////////////////
# TEMPLATE_UTILS - Template processing utilities
# Project: ezcompiler
# ///////////////////////////////////////////////////////////////

"""
Template processor - Variable substitution processor for EzCompiler templates.

This module provides utilities for processing templates with variable
substitution, including methods for config, version, and setup template
processing with placeholder replacement.

Utils layer can only use DEBUG and ERROR log levels.
"""

from __future__ import annotations

# ///////////////////////////////////////////////////////////////
# IMPORTS
# ///////////////////////////////////////////////////////////////
# Standard library imports
import json
from pathlib import Path
from typing import Any, NamedTuple

# Third-party imports
from packaging.version import Version

# Local imports
from ..shared import COMPILER_SECTION_KEYS
from ..shared.exceptions.utils import (
    TemplateFileWriteError,
    TemplateSubstitutionError,
    TemplateValidationError,
)

# ///////////////////////////////////////////////////////////////
# CONSTANTS
# ///////////////////////////////////////////////////////////////

_DEFAULT_MAIN_FILE = "main.py"
_DEFAULT_ICON = "icon.ico"
_DEFAULT_VERSION_FILE = "version_info.txt"
_COMPANY_NAME_PLACEHOLDER = "#COMPANY_NAME#"


# ///////////////////////////////////////////////////////////////
# CLASSES
# ///////////////////////////////////////////////////////////////


class _ProjectValues(NamedTuple):
    """Project fields shared by the config and setup templates."""

    version: Any
    project_name: Any
    project_description: Any
    company_name: Any
    author: Any
    icon: Any
    main_file: Any
    version_file: Any
    output_folder: Any


class TemplateProcessor:
    """
    Utility class for processing templates with variable substitution.

    Provides static methods to replace placeholders in templates with
    actual values from configuration dictionaries. Supports multiple
    template types and formats.

    Example:
        >>> processor = TemplateProcessor()
        >>> config = {"version": "1.0.0", "project_name": "MyApp"}
        >>> result = processor.process_config_template(template, config)
    """

    # ////////////////////////////////////////////////
    # MOCKUP GENERATION METHODS
    # ////////////////////////////////////////////////

    @staticmethod
    def create_mockup_config() -> dict[str, Any]:
        """
        Create a mockup configuration dictionary with default values.

        Provides realistic default values that can be used to generate
        valid JSON/YAML templates without placeholders.

        Returns:
            dict[str, Any]: Dictionary with mockup configuration values

        Example:
            >>> mockup = TemplateProcessor.create_mockup_config()
            >>> print(mockup["version"])
            '1.0.0'
        """
        return {
            "version": "1.0.0",
            "project_name": "MyProject",
            "project_description": "A sample project description",
            "company_name": "MyCompany",
            "author": "John Doe",
            "main_file": _DEFAULT_MAIN_FILE,
            "icon": _DEFAULT_ICON,
            "version_filename": _DEFAULT_VERSION_FILE,
            "output_folder": "dist",
            "include_files": {
                "files": ["config.yaml", "README.md", "requirements.txt"],
                "folders": ["assets", "data", "docs"],
            },
            "packages": ["requests", "pyyaml", "click"],
            "includes": ["utils", "helpers", "config"],
            "excludes": ["test", "debug", "temp"],
            "compilation": {
                "console": True,
                "compiler": "PyInstaller",
            },
            "upload": {
                "repo_destination": "disk",
                "repo_endpoint": "releases",
                "release_destination": "disk",
                "release_endpoint": "",
            },
            "pyinstaller": {"optimize": True, "strip": False},
            "advanced": {"debug": False},
        }

    @staticmethod
    def process_template_with_mockup(template: str) -> str:
        """
        Process a template using mockup values to create a valid file.

        Args:
            template: The template string with placeholders

        Returns:
            str: Processed template string with mockup values

        Raises:
            TemplateSubstitutionError: If substitution fails

        Example:
            >>> template = "version: #VERSION#\\nproject: #PROJECT_NAME#"
            >>> result = TemplateProcessor.process_template_with_mockup(template)
        """
        mockup_config = TemplateProcessor.create_mockup_config()
        return TemplateProcessor.process_config_template(template, mockup_config)

    # ////////////////////////////////////////////////
    # VERSION TEMPLATE PROCESSING
    # ////////////////////////////////////////////////

    @staticmethod
    def process_version_template(
        template: str,
        version: str,
        company_name: str,
        project_description: str,
        project_name: str,
        exe_name: str | None = None,
    ) -> str:
        """
        Process version info template with project-specific values.

        Args:
            template: The version template string
            version: Project version (e.g., "1.0.0")
            company_name: Company name
            project_description: Project description
            project_name: Project name

        Returns:
            str: Processed template string

        Raises:
            TemplateSubstitutionError: If version substitution fails

        Note:
            Converts version string to tuple format (e.g., "1.0.0" -> "(1, 0, 0, 0)"),
            without its pre-release suffix ("1.2.0-rc.1" -> "(1, 2, 0, 0)"),
            and automatically includes current year for copyright.
        """
        try:
            # Windows stores four numbers: a pre-release suffix is left out
            numbers = (*Version(version).release, 0, 0, 0)[:4]
            fixed_version = f"({', '.join(str(number) for number in numbers)})"

            # Get current year
            from datetime import datetime

            current_year = str(datetime.now().year)

            # Replace placeholders
            replacements = {
                "#FIXED_VERSION#": fixed_version,
                "#STRING_VERSION#": version,
                _COMPANY_NAME_PLACEHOLDER: company_name,
                "#FILE_DESCRIPTION#": project_description,
                "#PRODUCT_NAME#": project_name,
                "#INTERNAL_NAME#": exe_name or project_name,
                "#LEGAL_COPYRIGHT#": company_name,
                "#ORIGINAL_FILENAME#": exe_name or project_name,
                "#YEAR#": current_year,
            }

            result = template
            for placeholder, value in replacements.items():
                result = result.replace(placeholder, str(value))

            return result
        except Exception as e:
            raise TemplateSubstitutionError(
                f"Failed to process version template: {e}"
            ) from e

    # ////////////////////////////////////////////////
    # SHARED PROJECT VALUES
    # ////////////////////////////////////////////////

    @staticmethod
    def _project_values(config: dict[str, Any]) -> _ProjectValues:
        """Read the project fields shared by the config and setup templates."""
        return _ProjectValues(
            version=config.get("version", "1.0.0"),
            project_name=config.get("project_name", "MyProject"),
            project_description=config.get(
                "project_description", "Project Description"
            ),
            company_name=config.get("company_name", "Company Name"),
            author=config.get("author", "Author Name"),
            icon=config.get("icon", _DEFAULT_ICON),
            main_file=config.get("main_file", _DEFAULT_MAIN_FILE),
            version_file=config.get("version_filename", _DEFAULT_VERSION_FILE),
            output_folder=config.get("output_folder", "dist"),
        )

    # ////////////////////////////////////////////////
    # CONFIG TEMPLATE PROCESSING
    # ////////////////////////////////////////////////

    @staticmethod
    def process_config_template(template: str, config: dict[str, Any]) -> str:
        """
        Process configuration template with project configuration.

        Args:
            template: The configuration template string
            config: Project configuration dictionary

        Returns:
            str: Processed template string

        Raises:
            TemplateSubstitutionError: If config substitution fails

        Note:
            Handles nested dictionaries for include_files, compilation,
            upload, and advanced settings. Converts Python booleans to
            JSON-compatible lowercase strings.
        """
        try:
            # Extract values from config with defaults
            project = TemplateProcessor._project_values(config)

            # Create include_files lists
            include_files = config.get("include_files", {"files": [], "folders": []})
            include_files_list = include_files.get("files", [])
            include_folders_list = include_files.get("folders", [])

            # Create other lists
            packages = config.get("packages", [])
            includes = config.get("includes", [])
            excludes = config.get("excludes", ["debugpy", "test", "unittest"])

            # Compilation options
            compilation = config.get("compilation", {})
            console = compilation.get("console", True)
            compiler = compilation.get("compiler") or "PyInstaller"
            compiler_key = COMPILER_SECTION_KEYS.get(compiler, "pyinstaller")
            # Upload options
            upload = config.get("upload", {})
            repo_destination = upload.get("repo_destination", "disk")
            repo_endpoint = upload.get("repo_endpoint", "")
            release_destination = upload.get("release_destination", "disk")
            release_endpoint = upload.get("release_endpoint", "")
            repo_public_url = upload.get("repo_public_url", "")

            # Advanced options (generic)
            advanced = config.get("advanced", {})
            debug = advanced.get("debug", False)

            # Installer options. Only the four that replaced the pre-4.0.0
            # flat installer_* keys are templated; the remaining twenty are
            # documented in the Windows installer guide and added by hand.
            # Paths are emitted as JSON values so an unset one becomes null
            # rather than an empty string, which would coerce to Path(".").
            installer = config.get("installer", {})
            installer_enabled = installer.get("enabled", False)
            installer_per_user = installer.get("per_user", False)
            installer_output_dir = installer.get("output_dir") or None
            installer_iss_path = installer.get("iss_path") or None

            # Compiler-specific options: read from the compiler section, then
            # top-level, then defaults.
            section = config.get(compiler_key, {})
            optimize = section.get("optimize", config.get("optimize", True))
            strip = section.get("strip", config.get("strip", False))

            # Replace placeholders with JSON-valid values
            # String values are emitted as JSON literals, quotes included:
            # the templates no longer wrap them. A raw Windows path such as
            # C:\Users\dev\main.py would otherwise produce an invalid
            # escape and make the generated file unparseable.
            replacements = {
                "#VERSION#": json.dumps(str(project.version)),
                "#PROJECT_NAME#": json.dumps(str(project.project_name)),
                "#PROJECT_DESCRIPTION#": json.dumps(str(project.project_description)),
                _COMPANY_NAME_PLACEHOLDER: json.dumps(str(project.company_name)),
                "#AUTHOR#": json.dumps(str(project.author)),
                "#ICON#": json.dumps(str(project.icon)),
                "#MAIN_FILE#": json.dumps(str(project.main_file)),
                "#VERSION_FILE#": json.dumps(str(project.version_file)),
                "#OUTPUT_FOLDER#": json.dumps(str(project.output_folder)),
                "#INCLUDE_FILES#": json.dumps(include_files_list),
                "#INCLUDE_FOLDERS#": json.dumps(include_folders_list),
                "#PACKAGES#": json.dumps(packages),
                "#INCLUDES#": json.dumps(includes),
                "#EXCLUDES#": json.dumps(excludes),
                "#CONSOLE#": str(console).lower(),
                "#COMPILER#": json.dumps(str(compiler)),
                "#COMPILER_KEY#": compiler_key,
                "#REPO_DESTINATION#": json.dumps(str(repo_destination)),
                "#REPO_ENDPOINT#": json.dumps(str(repo_endpoint)),
                "#RELEASE_DESTINATION#": json.dumps(str(release_destination)),
                "#RELEASE_ENDPOINT#": json.dumps(str(release_endpoint)),
                "#REPO_PUBLIC_URL#": json.dumps(str(repo_public_url)),
                "#OPTIMIZE#": str(optimize).lower(),
                "#STRIP#": str(strip).lower(),
                "#DEBUG#": str(debug).lower(),
                "#INSTALLER_ENABLED#": str(installer_enabled).lower(),
                "#INSTALLER_PER_USER#": str(installer_per_user).lower(),
                "#INSTALLER_OUTPUT_DIR#": json.dumps(
                    str(installer_output_dir) if installer_output_dir else None
                ),
                "#INSTALLER_ISS_PATH#": json.dumps(
                    str(installer_iss_path) if installer_iss_path else None
                ),
            }

            result = template
            for placeholder, value in replacements.items():
                result = result.replace(placeholder, str(value))

            return result
        except Exception as e:
            raise TemplateSubstitutionError(
                f"Failed to process config template: {e}"
            ) from e

    # ////////////////////////////////////////////////
    # SETUP TEMPLATE PROCESSING
    # ////////////////////////////////////////////////

    @staticmethod
    def process_setup_template(template: str, config: dict[str, Any]) -> str:
        """
        Process setup template with project configuration.

        Args:
            template: The setup template string
            config: Project configuration dictionary

        Returns:
            str: Processed template string

        Raises:
            TemplateSubstitutionError: If setup substitution fails

        Note:
            Formats include_files as Python dict string representation
            for setup.py compatibility.
        """
        try:
            # Extract values from config with defaults
            project = TemplateProcessor._project_values(config)

            # Create include_files dict string representation
            include_files = config.get("include_files", {"files": [], "folders": []})
            include_files_str = (
                f'{{"files": {include_files.get("files", [])}, '
                f'"folders": {include_files.get("folders", [])}}}'
            )

            # Create other lists
            packages = config.get("packages", [])
            includes = config.get("includes", [])
            excludes = config.get("excludes", ["debugpy", "test", "unittest"])

            # Pipeline values. A config dict may arrive flat or
            # with its TOML/YAML sections still nested, depending on the
            # source, so read both shapes. Left unsubstituted, these
            # placeholders make the generated script invalid Python: a bare
            # ``#TOKEN#`` is a comment, so the assignment loses its value.
            compilation = config.get("compilation", {})
            console = config.get("console", compilation.get("console", True))
            compiler = config.get("compiler", compilation.get("compiler", ""))

            # Replace placeholders
            # Same rule as the config templates: string values arrive as
            # JSON literals, which are valid Python literals too, so a
            # Windows path cannot break the generated script.
            replacements = {
                "#CONSOLE#": bool(console),
                "#COMPILER#": json.dumps(str(compiler)),
                "#ZIP_NEEDED#": bool(config.get("zip_needed", True)),
                "#VERSION#": json.dumps(str(project.version)),
                "#PROJECT_NAME_RAW#": project.project_name,
                "#PROJECT_NAME#": json.dumps(str(project.project_name)),
                "#PROJECT_DESCRIPTION#": json.dumps(str(project.project_description)),
                _COMPANY_NAME_PLACEHOLDER: json.dumps(str(project.company_name)),
                "#AUTHOR#": json.dumps(str(project.author)),
                "#ICON#": json.dumps(str(project.icon)),
                "#MAIN_FILE#": json.dumps(str(project.main_file)),
                "#VERSION_FILE#": json.dumps(str(project.version_file)),
                "#OUTPUT_FOLDER#": json.dumps(str(project.output_folder)),
                "#INCLUDE_FILES#": include_files_str,
                "#PACKAGES#": str(packages),
                "#INCLUDES#": str(includes),
                "#EXCLUDES#": str(excludes),
            }

            result = template
            for placeholder, value in replacements.items():
                result = result.replace(placeholder, str(value))

            return result
        except Exception as e:
            raise TemplateSubstitutionError(
                f"Failed to process setup template: {e}"
            ) from e

    # ////////////////////////////////////////////////
    # FILE CREATION METHODS
    # ////////////////////////////////////////////////

    @staticmethod
    def _create_config_file(
        template: str, _config: dict[str, Any], output_path: Path
    ) -> None:
        """
        Create a configuration file from template.

        Args:
            template: The configuration template
            _config: Configuration values to substitute (currently unused)
            output_path: Path where to save the config file

        Raises:
            TemplateFileWriteError: If writing the file fails

        Note:
            Currently writes template as-is. Future versions may process
            the template with config values.
        """
        try:
            with open(output_path, "w", encoding="utf-8") as f:
                f.write(template)
        except Exception as e:
            raise TemplateFileWriteError(
                f"Failed to write config file to {output_path}: {e}"
            ) from e

    # ////////////////////////////////////////////////
    # VALIDATION METHODS
    # ////////////////////////////////////////////////

    @staticmethod
    def validate_template(template: str) -> bool:
        """
        Validate template syntax.

        Args:
            template: Template string to validate

        Returns:
            bool: True if template is valid

        Raises:
            TemplateValidationError: If template syntax is invalid

        Note:
            Performs basic validation: checks for balanced braces and quotes.
        """
        try:
            # Check for balanced braces
            brace_count = template.count("{") - template.count("}")
            if brace_count != 0:
                raise TemplateValidationError("Unbalanced braces in template")

            # Check for balanced quotes (excluding escaped quotes)
            quote_count = template.count('"') - template.count('\\"')
            if quote_count % 2 != 0:
                raise TemplateValidationError("Unbalanced quotes in template")

            return True
        except TemplateValidationError:
            raise
        except Exception as e:
            raise TemplateValidationError(f"Template validation failed: {e}") from e
