# ///////////////////////////////////////////////////////////////
# CLI_INTERFACE - Command-line interface for EzCompiler
# Project: ezcompiler
# ///////////////////////////////////////////////////////////////

"""
CLI interface - Command-line interface for EzCompiler.

This module provides a Typer-based CLI for generating configuration files,
build.py scripts, version files, and initializing new EzCompiler projects.

Interfaces layer can use all log levels (DEBUG, INFO, WARNING, ERROR, CRITICAL).
"""

from __future__ import annotations

# ///////////////////////////////////////////////////////////////
# IMPORTS
# ///////////////////////////////////////////////////////////////
# Standard library imports
import dataclasses
import json
import sys
import tomllib
import webbrowser
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Any, Literal

if TYPE_CHECKING:
    import logging

    from ezplog.handlers.wizard.dynamic import StageConfig
    from ezplog.lib_mode import _LazyPrinter

    from ..shared import CompilerConfig, ReleasePreflight

# Third-party imports
import tomli_w
import typer
import yaml
from ezplog.lib_mode import get_logger, get_printer

# Local imports
from .._version import __version__
from ..services import (
    ConfigService,
    InstallerService,
    PublishService,
    ReleaseService,
    TemplateService,
    TufService,
    UpdaterService,
)
from ..shared import COMPILER_SECTION_KEYS
from ..shared.exceptions import (
    AuthError,
    CompilationError,
    ConfigError,
    ConfigurationError,
    InstallerError,
    PublishError,
    ReleaseError,
    SigningKeyError,
    TemplateError,
    UploadError,
    VersionError,
    ZipError,
)
from ..utils import expand_env_vars, is_prerelease
from ._auth_cli import auth_app

# ///////////////////////////////////////////////////////////////
# MODULE-LEVEL LOGGING (lib_mode — passive proxies)
# ///////////////////////////////////////////////////////////////

# Module-level printer and logger obtained once at import time.
# Both are passive proxies: silent until the host application initializes Ezpl.
_printer: _LazyPrinter = get_printer()
_logger: logging.Logger = get_logger(__name__)


def _get_printer() -> _LazyPrinter:
    """Return the module-level lazy printer proxy."""
    return _printer


def _get_logger() -> logging.Logger:
    """Return the module-level stdlib logger."""
    return _logger


_template_service: TemplateService | None = None


def _get_template_service() -> TemplateService:
    """Get the shared TemplateService instance (created once, reused across commands)."""
    global _template_service  # noqa: PLW0603
    if _template_service is None:
        _template_service = TemplateService()
    return _template_service


# ///////////////////////////////////////////////////////////////
# CLI COMMANDS AND GROUPS
# ///////////////////////////////////////////////////////////////


_PROJECT_NAME_LABEL = "Project name"
_PROJECT_DESCRIPTION_LABEL = "Project description"
_COMPANY_NAME_LABEL = "Company name"
_MAIN_FILE_LABEL = "Main file"
_DEFAULT_MAIN_FILE = "main.py"
_DEFAULT_VERSION_FILE = "version_info.txt"
_YAML_CONFIG_FILENAME = "ezcompiler.yaml"
_JSON_CONFIG_FILENAME = "ezcompiler.json"
_CANCELLED_MESSAGE = "Cancelled."

# Project options both generate commands forward to _generation_overrides.
_PROJECT_OPTION_KEYS = (
    "version",
    "project_name",
    "project_description",
    "company_name",
    "author",
    "main_file",
    "icon",
    "version_filename",
    "output_folder",
    "include_files",
    "include_folders",
    "packages",
    "includes",
    "excludes",
)

# Options shared by `generate config` and `generate build`.
_FromPyprojectOption = Annotated[
    Path | None,
    typer.Option(
        "--from-pyproject",
        "-fp",
        exists=True,
        help="Extract base values from a pyproject.toml file",
    ),
]
_InteractiveOption = Annotated[
    bool,
    typer.Option("--interactive", "-I", help="Prompt interactively for missing values"),
]
_VersionOption = Annotated[
    str | None, typer.Option("--version", "-v", help="Project version")
]
_ProjectNameOption = Annotated[
    str | None, typer.Option("--project-name", "-n", help=_PROJECT_NAME_LABEL)
]
_ProjectDescriptionOption = Annotated[
    str | None,
    typer.Option("--project-description", "-d", help=_PROJECT_DESCRIPTION_LABEL),
]
_AuthorOption = Annotated[
    str | None, typer.Option("--author", "-a", help="Project author")
]
_MainFileOption = Annotated[
    str | None, typer.Option("--main-file", "-m", help=_MAIN_FILE_LABEL)
]
_IconOption = Annotated[
    str | None, typer.Option("--icon", "-i", help="Path to icon file")
]
_VersionFileOption = Annotated[
    str | None, typer.Option("--version-file", "-vf", help="Version file name")
]
_OutputFolderOption = Annotated[
    str | None,
    typer.Option("--output-folder", "-o", help="Output folder for compilation"),
]
_IncludeFilesOption = Annotated[
    list[str] | None,
    typer.Option(
        "--include-files",
        "-f",
        help="Files to include (can be specified multiple times)",
    ),
]
_IncludeFoldersOption = Annotated[
    list[str] | None,
    typer.Option(
        "--include-folders",
        "-fd",
        help="Folders to include (can be specified multiple times)",
    ),
]
_PackagesOption = Annotated[
    list[str] | None,
    typer.Option(
        "--packages", "-p", help="Packages to include (can be specified multiple times)"
    ),
]
_IncludesOption = Annotated[
    list[str] | None,
    typer.Option(
        "--includes",
        "-inc",
        help="Modules to include (can be specified multiple times)",
    ),
]
_ExcludesOption = Annotated[
    list[str] | None,
    typer.Option(
        "--excludes",
        "-exc",
        help="Modules to exclude (can be specified multiple times)",
    ),
]
_GeneratedOutputOption = Annotated[
    str,
    typer.Option(
        "--output", "-out", help="Output directory for generated files (default: .)"
    ),
]


def _generation_overrides(values: dict[str, Any]) -> dict[str, Any]:
    """Keep provided scalar options and nonempty repeated options."""
    repeated = {"include_files", "include_folders", "packages", "includes", "excludes"}
    overrides = {
        key: value
        for key, value in values.items()
        if key not in repeated and value is not None
    }
    for key in ("packages", "includes", "excludes"):
        if values[key]:
            overrides[key] = list(values[key])
    include_files = {
        target: list(values[key])
        for key, target in (("include_files", "files"), ("include_folders", "folders"))
        if values[key]
    }
    if include_files:
        overrides["include_files"] = include_files
    return overrides


def _apply_project_defaults(config_dict: dict[str, Any]) -> None:
    """Fill the project fields still missing after every source is merged."""
    config_dict.setdefault("version", "1.0.0")
    config_dict.setdefault("project_description", "")
    config_dict.setdefault("company_name", "")
    config_dict.setdefault("author", "")
    config_dict.setdefault("main_file", _DEFAULT_MAIN_FILE)
    config_dict.setdefault("icon", "")
    config_dict.setdefault("version_filename", _DEFAULT_VERSION_FILE)
    config_dict.setdefault("output_folder", "dist")
    config_dict.setdefault("include_files", {"files": [], "folders": []})
    config_dict.setdefault("packages", [])
    config_dict.setdefault("includes", [])
    config_dict.setdefault("excludes", ["debugpy", "test", "unittest"])


def _prompt_project_metadata(config_dict: dict[str, Any]) -> None:
    """Prompt only for project metadata that has no value yet."""
    for key, label, default in (
        ("project_name", _PROJECT_NAME_LABEL, None),
        ("version", "Version", "1.0.0"),
        ("project_description", _PROJECT_DESCRIPTION_LABEL, ""),
        ("company_name", _COMPANY_NAME_LABEL, ""),
        ("author", "Author", ""),
        ("main_file", _MAIN_FILE_LABEL, _DEFAULT_MAIN_FILE),
    ):
        if not config_dict.get(key):
            config_dict[key] = typer.prompt(label, default=default)


def _targets_from_option(values: list[str] | None) -> dict[str, dict[str, Any]]:
    """Turn ``--target NAME[=MAIN_FILE]`` values into a targets table.

    The first target is the primary one when there are several.

    Raises:
        typer.BadParameter: If a name is empty or given twice
    """
    targets: dict[str, dict[str, Any]] = {}
    for value in values or []:
        name, _, main_file = value.partition("=")
        name = name.strip()
        if not name:
            raise typer.BadParameter(f"Invalid --target {value!r}: missing name")
        if name in targets:
            raise typer.BadParameter(f"Target '{name}' given twice")
        targets[name] = {"main_file": main_file.strip() or f"{name}.py"}
    if len(targets) > 1:
        first = next(iter(targets.values()))
        first["primary"] = True
    return targets


def _without_main_file_line(content: str) -> str:
    """Drop a generated template's root main_file line: targets replace it."""
    kept = (
        line
        for line in content.splitlines()
        if not line.lstrip().startswith(("main_file:", '"main_file":'))
    )
    return "\n".join(kept) + "\n"


def _generated_pyproject(
    config_dict: dict[str, Any],
    target: Path,
    targets: dict[str, dict[str, Any]] | None,
) -> str:
    """Write the [tool.ezcompiler] tables into ``target``; return its content."""
    generated = dict(config_dict)
    generated.pop("installer")
    if targets:
        generated.pop("main_file", None)
        generated["targets"] = targets
    compiler_name = generated["compilation"].get("compiler") or "PyInstaller"
    generated["compilation"]["compiler"] = compiler_name
    compiler_key = COMPILER_SECTION_KEYS[compiler_name]
    compiler_options = dict(generated.get(compiler_key, {}))
    for option in ("optimize", "strip"):
        compiler_options.setdefault(option, generated.pop(option))
    generated[compiler_key] = compiler_options
    _create_or_update_pyproject(target, generated)
    installer_block = tomli_w.dumps(
        {"tool": {"ezcompiler": {"installer": config_dict["installer"]}}}
    )
    content = target.read_text(encoding="utf-8") + "\n" + installer_block
    content += (
        "# per_user = true                    # installs into %LOCALAPPDATA% "
        "(required for eztuf auto-update)\n"
        '# iss_path = "installer/MyApp.iss"   # script produced by '
        "`ezcompiler generate iss`\n"
        "# Full option set: `ezcompiler generate iss --help` and "
        "docs/guides/windows-installer.md\n"
    )
    return content


def _generated_config_file(
    config_dict: dict[str, Any],
    output_format: str,
    targets: dict[str, dict[str, Any]] | None,
) -> str:
    """Render the YAML or JSON configuration, installer and targets included."""
    content = _get_template_service().process_config_template(
        output_format, config_dict
    )
    extra = {"installer": config_dict["installer"]}
    if targets:
        content = _without_main_file_line(content)
        extra["targets"] = targets
    if output_format == "json":
        # Extend the existing template without changing its other fields.
        content = content.rstrip().removesuffix("}").rstrip()
        for key, value in extra.items():
            content += f',\n  "{key}": ' + json.dumps(value)
        return content + "\n}\n"
    return content + "\n" + yaml.safe_dump(extra, sort_keys=False)


def _write_generated_config(
    config_dict: dict[str, Any],
    output_path: Path,
    output_format: str,
    targets: dict[str, dict[str, Any]] | None = None,
) -> Path:
    """Write configuration in the requested format, including installer options.

    With ``targets``, the root ``main_file`` gives way to a ``targets``
    table: a configuration cannot declare both.
    """
    if output_format == "pyproject":
        target = output_path / "pyproject.toml"
        content = _generated_pyproject(config_dict, target, targets)
    else:
        filename = (
            _YAML_CONFIG_FILENAME if output_format == "yaml" else _JSON_CONFIG_FILENAME
        )
        target = output_path / filename
        content = _generated_config_file(config_dict, output_format, targets)
    target.write_text(content, encoding="utf-8")
    return target


def _show_release_recap(
    preflight: ReleasePreflight,
    resolved_tag: str,
    resolved_title: str,
    is_pre: bool,
    draft: bool,
    body: str | None,
    *,
    resume: bool = False,
) -> None:
    """Display the checked release before asking for publication confirmation."""
    printer = _get_printer()
    assets = preflight.assets
    printer.info("─" * 60)
    printer.info(f"Release to publish via {preflight.publisher_name}")
    printer.info(
        f"   Repository : {preflight.repo or '(inferred from the current git remote)'}"
    )
    if preflight.host:
        printer.info(f"   Host       : {preflight.host}")
    if preflight.will_create_tag:
        target = preflight.target_commit or "default branch HEAD"
        tag_desc = f"{resolved_tag} (WILL BE CREATED REMOTELY at {target})"
    elif preflight.tag_commit:
        tag_desc = f"{resolved_tag} (commit {preflight.tag_commit[:12]})"
    else:
        tag_desc = resolved_tag
    printer.info(f"   Tag        : {tag_desc}")
    printer.info(f"   Title      : {resolved_title}")
    printer.info(f"   Pre-release: {'yes' if is_pre else 'no'}")
    printer.info(f"   Draft      : {'yes' if draft else 'no'}")
    if resume:
        printer.info("   Mode       : resume incomplete draft")
    printer.info(f"   Notes      : {'provided' if body else 'generated automatically'}")
    printer.info("   Artifacts  :")
    for asset in assets:
        digest = preflight.asset_digests.get(asset.name)
        digest_info = f"  sha256={digest[:16]}..." if digest else ""
        printer.info(
            f"     - {asset.name}   ({_format_size(asset.stat().st_size)}){digest_info}"
        )
    printer.info("─" * 60)
    if preflight.will_create_tag:
        repo_label = preflight.repo or preflight.destination
        if preflight.target_commit:
            printer.warning(
                f"Remote tag '{resolved_tag}' does not exist on {repo_label}. "
                f"--create-tag will create it remotely at commit "
                f"{preflight.target_commit} instead of using a locally pushed tag."
            )
        else:
            printer.warning(
                f"Remote tag '{resolved_tag}' does not exist on {repo_label}. "
                "--create-tag will create it remotely on the repository default "
                "branch HEAD (pass --expected-commit <sha> to pin a specific commit)."
            )


main = typer.Typer(
    name="ezcompiler",
    invoke_without_command=True,
    context_settings={"help_option_names": ["-h", "--help"]},
    add_completion=False,
    pretty_exceptions_enable=False,
)


def _version_callback(value: bool) -> None:
    if value:
        typer.echo(f"EzCompiler, version {__version__}")
        raise typer.Exit()


@main.callback()
def _main(
    ctx: typer.Context,
    _version: Annotated[
        bool,
        typer.Option(
            "--version",
            "-v",
            callback=_version_callback,
            is_eager=True,
            help="Show the version and exit.",
        ),
    ] = False,
) -> None:
    """EzCompiler - CLI for Python project compilation and distribution."""
    if ctx.invoked_subcommand is None:
        typer.echo(ctx.get_help())
        return

    from ezplog import Ezpl

    Ezpl()


@main.command("docs")
def docs_command() -> None:
    """Open documentation for the installed version in the default browser."""
    url = f"https://neuraaak.github.io/ezcompiler/{__version__}/"
    try:
        opened = webbrowser.open(url, new=2)
    except (OSError, RuntimeError, webbrowser.Error) as e:
        typer.echo(f"Error: {e}", err=True)
        raise typer.Exit(1) from e

    typer.echo(f"Opened documentation: {url}" if opened else url)


main.add_typer(auth_app, name="auth")

generate = typer.Typer(help="Generate files from templates.")
main.add_typer(generate, name="generate")


@generate.command()
def config(
    from_pyproject: _FromPyprojectOption = None,  # NOSONAR(S107) Typer requires one parameter per CLI option.
    interactive: _InteractiveOption = False,
    format: Annotated[
        Literal["yaml", "json", "pyproject"],
        typer.Option("--format", "-fmt", help="Output format (default: yaml)"),
    ] = "yaml",
    version: _VersionOption = None,
    project_name: _ProjectNameOption = None,
    project_description: _ProjectDescriptionOption = None,
    company_name: Annotated[
        str | None, typer.Option("--company-name", "-c", help=_COMPANY_NAME_LABEL)
    ] = None,
    author: _AuthorOption = None,
    main_file: _MainFileOption = None,
    icon: _IconOption = None,
    version_filename: _VersionFileOption = None,
    output_folder: _OutputFolderOption = None,
    include_files: _IncludeFilesOption = None,
    include_folders: _IncludeFoldersOption = None,
    packages: _PackagesOption = None,
    includes: _IncludesOption = None,
    excludes: _ExcludesOption = None,
    console: Annotated[
        bool,
        typer.Option("--console", "-con", help="Show console window (default: True)"),
    ] = True,
    compiler: Annotated[
        Literal["Cx_Freeze", "PyInstaller", "Nuitka"] | None,
        typer.Option("--compiler", "-comp", help="Compiler to use"),
    ] = None,
    tuf_enabled: Annotated[
        bool,
        typer.Option(
            "--tuf-enabled", "-te", help="Enable TUF secure release (default: False)"
        ),
    ] = False,
    installer_enabled: Annotated[
        bool,
        typer.Option(
            "--installer-enabled",
            "-ie",
            help="Enable Inno Setup installer build stage (default: False)",
        ),
    ] = False,
    repo_destination: Annotated[
        Literal["disk", "server", "r2"] | None,
        typer.Option("--repo-destination", "-rd", help="TUF repo upload backend"),
    ] = None,
    release_destination: Annotated[
        Literal["disk", "server", "r2", "github", "gitlab", "bitbucket"] | None,
        typer.Option(
            "--release-destination",
            "-rld",
            help="Release publication backend (disk, server, r2, github, gitlab, bitbucket)",
        ),
    ] = None,
    repo_endpoint: Annotated[
        str | None,
        typer.Option(
            "--repo-endpoint",
            "-re",
            help="Upload endpoint for TUF repo (path, URL, or bucket/prefix)",
        ),
    ] = None,
    release_endpoint: Annotated[
        str | None,
        typer.Option(
            "--release-endpoint",
            "-rle",
            help="Upload endpoint for release zip (path or URL)",
        ),
    ] = None,
    repo_public_url: Annotated[
        str | None,
        typer.Option(
            "--repo-public-url",
            "-rpu",
            help="Public base URL for the TUF repo (required for r2/tuf)",
        ),
    ] = None,
    optimize: Annotated[
        bool,
        typer.Option("--optimize", "-opt", help="Optimize compilation (default: True)"),
    ] = True,
    strip: Annotated[
        bool, typer.Option("--strip", "-s", help="Strip symbols (default: False)")
    ] = False,
    debug: Annotated[
        bool, typer.Option("--debug", "-dbg", help="Debug mode (default: False)")
    ] = False,
    target: Annotated[
        list[str] | None,
        typer.Option(
            "--target",
            "-t",
            help="Declare a build target, NAME or NAME=MAIN_FILE (repeatable; "
            "the first one is primary). Default main file: NAME.py",
        ),
    ] = None,
    output: _GeneratedOutputOption = ".",
) -> None:
    """
    Generate a configuration file.

    Builds configuration from pyproject.toml, CLI options, and/or interactive
    prompts.  Sources are merged with the following priority (highest first):
    CLI options > pyproject.toml > interactive prompts > defaults.

    \b
    Examples:
        ezcompiler generate config -n myproject
        ezcompiler generate config --from-pyproject pyproject.toml --format json
        ezcompiler generate config --from-pyproject pyproject.toml -I
        ezcompiler generate config -n myproject -t gui=app/gui.py -t cli=app/cli.py
    """

    # Snapshot of the CLI options, taken before any other local exists.
    options = dict(locals())
    printer = _get_printer()
    logger = _get_logger()

    try:
        # 1. Load base from pyproject.toml if requested
        config_dict: dict[str, Any] = {}
        if from_pyproject:
            config_dict = ConfigService.load_pyproject_as_dict(from_pyproject)
            printer.info(f"Loaded base configuration from {from_pyproject}")
            logger.info(f"Loaded base configuration from {from_pyproject}")

        # 2. Override with explicitly provided CLI options
        cli_overrides = _generation_overrides(
            {key: options[key] for key in _PROJECT_OPTION_KEYS}
        )
        if compiler is not None:
            cli_overrides.setdefault("compilation", {})["compiler"] = compiler
        upload_overrides = {
            key: value
            for key, value in (
                ("repo_destination", repo_destination),
                ("release_destination", release_destination),
                ("repo_endpoint", repo_endpoint),
                ("release_endpoint", release_endpoint),
                ("repo_public_url", repo_public_url),
            )
            if value is not None
        }
        if upload_overrides:
            cli_overrides["upload"] = upload_overrides

        # Flags always have a value — include them
        cli_overrides.setdefault("compilation", {}).update({"console": console})
        if tuf_enabled:
            cli_overrides.setdefault("release", {})["tuf_enabled"] = True
        if installer_enabled:
            cli_overrides.setdefault("installer", {})["enabled"] = True
        # optimize/strip are compiler-specific: the template emits them under
        # the compiler section. debug stays generic (advanced).
        cli_overrides["optimize"] = optimize
        cli_overrides["strip"] = strip
        cli_overrides.setdefault("advanced", {})["debug"] = debug

        if cli_overrides:
            config_dict = ConfigService.merge_configs(config_dict, cli_overrides)

        # 3. Interactive prompts for missing required values
        if interactive:
            _prompt_project_metadata(config_dict)

        # 4. Apply defaults for anything still missing
        _apply_project_defaults(config_dict)
        config_dict.setdefault(
            "compilation",
            {
                "console": True,
                "compiler": "PyInstaller",
            },
        )
        config_dict.setdefault(
            "upload",
            {
                "repo_destination": "disk",
                "release_destination": "disk",
                "repo_endpoint": "",
                "release_endpoint": "",
                "repo_public_url": "",
            },
        )
        config_dict.setdefault("optimize", True)
        config_dict.setdefault("strip", False)
        config_dict.setdefault("advanced", {"debug": False})
        config_dict.setdefault("installer", {}).setdefault("enabled", False)

        # Validate: project_name is required
        if not config_dict.get("project_name"):
            raise typer.BadParameter(
                "Project name is required. Provide it via --project-name, "
                "--from-pyproject, or --interactive"
            )

        # Ensure output directory exists
        output_path = Path(output)
        output_path.mkdir(parents=True, exist_ok=True)

        targets = _targets_from_option(target)
        generated_file = _write_generated_config(
            config_dict, output_path, format, targets
        )
        printer.success(f"Configuration file generated: {generated_file}")
        logger.info(f"Configuration file generated: {generated_file}")

    except (TemplateError, ConfigError) as e:
        printer.error(str(e))
        logger.exception("%s", e)
        sys.exit(1)


@generate.command()
def build(
    config: Annotated[  # NOSONAR(S107) Typer requires one parameter per CLI option.
        Path | None,
        typer.Option(
            "--config", "-c", exists=True, help="Configuration file (YAML or JSON)"
        ),
    ] = None,
    from_pyproject: _FromPyprojectOption = None,
    interactive: _InteractiveOption = False,
    version: _VersionOption = None,
    project_name: _ProjectNameOption = None,
    project_description: _ProjectDescriptionOption = None,
    company_name: Annotated[
        str | None, typer.Option("--company-name", "-cn", help=_COMPANY_NAME_LABEL)
    ] = None,
    author: _AuthorOption = None,
    main_file: _MainFileOption = None,
    icon: _IconOption = None,
    version_filename: _VersionFileOption = None,
    output_folder: _OutputFolderOption = None,
    include_files: _IncludeFilesOption = None,
    include_folders: _IncludeFoldersOption = None,
    packages: _PackagesOption = None,
    includes: _IncludesOption = None,
    excludes: _ExcludesOption = None,
    output: _GeneratedOutputOption = ".",
) -> None:
    """
    Generate a build.py script.

    Builds configuration from a config file, pyproject.toml, CLI options,
    and/or interactive prompts.  Sources are merged with the following
    priority (highest first):
    CLI options > config file > pyproject.toml > interactive prompts > defaults.

    \b
    Examples:
        ezcompiler generate build -c ezcompiler.yaml
        ezcompiler generate build --from-pyproject pyproject.toml
        ezcompiler generate build --from-pyproject pyproject.toml -I
        ezcompiler generate build -n myproject -v 2.0.0
    """

    # Snapshot of the CLI options, taken before any other local exists.
    options = dict(locals())
    printer = _get_printer()
    logger = _get_logger()

    try:
        # 1. Load base from pyproject.toml if requested
        config_dict: dict[str, Any] = {}
        if from_pyproject:
            config_dict = ConfigService.load_pyproject_as_dict(from_pyproject)
            printer.info(f"Loaded base configuration from {from_pyproject}")
            logger.info(f"Loaded base configuration from {from_pyproject}")

        # 2. Load from config file (YAML/JSON) and merge
        if config:
            config_path = Path(config)
            if config_path.suffix.lower() == ".yaml":
                with open(config_path, encoding="utf-8") as f:
                    file_config = yaml.safe_load(f)
            elif config_path.suffix.lower() == ".json":
                with open(config_path, encoding="utf-8") as f:
                    file_config = json.load(f)
            else:
                raise typer.BadParameter("Configuration file must be YAML or JSON")
            config_dict = ConfigService.merge_configs(config_dict, file_config)

        # 3. Override with explicitly provided CLI options
        cli_overrides = _generation_overrides(
            {key: options[key] for key in _PROJECT_OPTION_KEYS}
        )

        if cli_overrides:
            config_dict = ConfigService.merge_configs(config_dict, cli_overrides)

        # 4. Interactive prompts for missing required values
        if interactive:
            _prompt_project_metadata(config_dict)

        # 5. Apply defaults for anything still missing
        _apply_project_defaults(config_dict)

        # Validate: project_name is required
        if not config_dict.get("project_name"):
            raise typer.BadParameter(
                "Project name is required. Provide it via --project-name, "
                "--config, --from-pyproject, or --interactive"
            )

        # Ensure output directory exists
        output_path = Path(output)
        output_path.mkdir(parents=True, exist_ok=True)

        # Generate build.py using TemplateService
        template_service = _get_template_service()
        build_file_path = template_service.generate_setup_file(
            config_dict, output_dir=output_path
        )
        printer.success(f"build.py file generated: {build_file_path}")
        logger.info(f"build.py file generated: {build_file_path}")

    except (TemplateError, ConfigError) as e:
        printer.error(str(e))
        logger.exception("%s", e)
        sys.exit(1)


@generate.command(name="iss")
def generate_iss(
    output: Annotated[
        Path | None,
        typer.Option(
            "--output",
            "-o",
            dir_okay=False,
            help="Script path (default: installer/<project_name>.iss).",
        ),
    ] = None,
    force: Annotated[
        bool, typer.Option("--force", "-f", help="Overwrite an existing script.")
    ] = False,
) -> None:
    """Generate an editable Inno Setup script from the project configuration.

    Auto-discovers pyproject.toml, ezcompiler.yaml, or ezcompiler.json.
    Once installer.iss_path is set, script-generation options are ignored;
    edit the script itself to customize the installer.
    """
    printer = _get_printer()
    logger = _get_logger()
    try:
        config_obj = ConfigService.build_compiler_config()
        output_path = output or Path("installer") / f"{config_obj.project_name}.iss"
        target = InstallerService.generate_iss_script(
            config_obj, output_path, force=force
        )
        printer.success(f"Inno Setup script generated: {target}")
        printer.info("Add to [tool.ezcompiler.installer]:")
        printer.info(tomli_w.dumps({"iss_path": target.as_posix()}).strip())
        printer.warning(
            "With iss_path set, installer script-generation options are ignored; "
            "edit the .iss file to change them."
        )
        logger.info("Inno Setup script generated: %s", target)
    except (InstallerError, ConfigError, ConfigurationError) as e:
        printer.error(str(e))
        logger.exception("%s", e)
        sys.exit(1)


@generate.command(name="template")
def template_raw(
    template_type: Annotated[
        Literal["config", "build", "version"],
        typer.Option("--type", "-t", help="Template type to generate"),
    ],
    output_format: Annotated[
        str | None,
        typer.Option(
            "--format",
            "-f",
            help="Template format (yaml/json for config, py for build, txt for version)",
        ),
    ] = None,
    output: Annotated[
        str, typer.Option("--output", "-o", help="Output directory (default: .)")
    ] = ".",
    filename: Annotated[
        str,
        typer.Option(
            "--filename",
            "-N",
            help="Filename to write (default derived from type/format)",
        ),
    ] = "",
    mockup: Annotated[
        bool,
        typer.Option(
            "--mockup", "-m", help="Generate with mockup values instead of placeholders"
        ),
    ] = False,
) -> None:
    """
    Generate a raw template file.

    Generates templates with either placeholders or mockup values.
    Useful for creating baseline configuration or template files.
    """
    printer = _get_printer()
    logger = _get_logger()

    try:
        # Define allowed formats and default filenames
        allowed_formats = {
            "config": ["yaml", "json"],
            "build": ["py"],
            "version": ["txt"],
        }
        default_filenames = {
            ("config", "yaml"): _YAML_CONFIG_FILENAME,
            ("config", "json"): _JSON_CONFIG_FILENAME,
            ("build", "py"): "build.py",
            ("version", "txt"): _DEFAULT_VERSION_FILE,
        }

        # Determine default format when missing
        if not output_format:
            output_format = {
                "config": "yaml",
                "build": "py",
                "version": "txt",
            }[template_type]

        # Validate format value
        if output_format not in allowed_formats[template_type]:
            raise typer.BadParameter(
                f"Invalid format '{output_format}' for type '{template_type}'. "
                f"Valid formats: {allowed_formats[template_type]}"
            )

        # Determine default filename when missing
        if not filename:
            filename = default_filenames[(template_type, output_format)]

        # Initialize template service
        template_service = _get_template_service()

        # Write file to disk
        output_path = Path(output)
        output_path.mkdir(parents=True, exist_ok=True)
        target = output_path / filename

        if mockup:
            template_service.generate_mockup_template(
                template_type, output_format, target
            )
            printer.success(f"Template with mockup values generated: {target}")
            logger.info(f"Template with mockup values generated: {target}")
        else:
            template_service.generate_raw_template(template_type, output_format, target)
            printer.success(f"Raw template generated: {target}")
            logger.info(f"Raw template generated: {target}")

    except TemplateError as e:
        printer.error(str(e))
        logger.exception("%s", e)
        sys.exit(1)


@main.command(name="compile")
def compile_project(
    config: Annotated[
        Path | None,
        typer.Option(
            "--config", "-c", exists=True, help="Config file path (YAML, JSON)"
        ),
    ] = None,
    pyproject: Annotated[
        Path | None,
        typer.Option(
            "--pyproject", "-p", exists=True, help="Explicit pyproject.toml path"
        ),
    ] = None,
    compiler: Annotated[
        Literal["Cx_Freeze", "PyInstaller", "Nuitka"] | None,
        typer.Option("--compiler", help="Compiler to use (overrides config)"),
    ] = None,
    console: Annotated[
        bool | None,
        typer.Option(
            "--console/--no-console", help="Show console window (overrides config)"
        ),
    ] = None,
    output_folder: Annotated[
        str | None,
        typer.Option("--output-folder", "-o", help="Output folder (overrides config)"),
    ] = None,
    debug: Annotated[
        bool, typer.Option("--debug", "-dbg", help="Enable debug mode")
    ] = False,
    no_zip: Annotated[
        bool, typer.Option("--no-zip", help="Skip ZIP archive creation")
    ] = False,
    skip_installer: Annotated[
        bool,
        typer.Option(
            "--skip-installer",
            help="Skip the Inno Setup installer stage even if installer_enabled=True",
        ),
    ] = False,
    skip_release: Annotated[
        bool,
        typer.Option(
            "--skip-release", help="Skip the TUF release stage even if tuf_enabled=True"
        ),
    ] = False,
    skip_build: Annotated[
        bool,
        typer.Option(
            "--skip-build",
            help="Skip version generation and compilation; resume from the existing build in output_folder (zip, installer, release)",
        ),
    ] = False,
    required: Annotated[
        bool,
        typer.Option(
            "--required", help="Mark the produced version as mandatory for TUF clients"
        ),
    ] = False,
    target: Annotated[
        list[str] | None,
        typer.Option(
            "--target",
            "-t",
            help="Build only this target (repeatable). A partial selection skips "
            "the zip, installer and release stages",
        ),
    ] = None,
) -> None:
    """
    Compile the project (full build pipeline).

    Auto-discovers configuration from pyproject.toml, ezcompiler.yaml,
    or ezcompiler.json. CLI options override config file values.

    Runs version -> compile -> zip, plus the installer and TUF release
    stages when enabled in the config (installer_enabled / tuf_enabled).
    Publication is a separate step: run `ezcompiler publish` afterwards.
    Use --skip-build to resume after a previous compile (zip, installer and
    release run against the existing output_folder).

    A project declaring targets (one tool.ezcompiler.targets table per
    executable) builds them all into one bundle; --target builds only some.

    Examples:

        ezcompiler compile

        ezcompiler compile --config ezcompiler.yaml

        ezcompiler compile --pyproject ../myproject/pyproject.toml

        ezcompiler compile --compiler PyInstaller --no-console

        ezcompiler compile --skip-installer --skip-release

        ezcompiler compile --skip-build

        ezcompiler compile --required
        ezcompiler compile --target cli
    """
    printer = _get_printer()
    logger = _get_logger()

    # Config loading
    try:
        # Build CLI overrides (only explicitly provided values)
        cli_overrides: dict[str, Any] = {}
        if compiler is not None:
            cli_overrides["compilation"] = {"compiler": compiler}
        if output_folder is not None:
            cli_overrides["output_folder"] = output_folder
        if debug:
            cli_overrides["advanced"] = {"debug": True}

        # Load config with cascade
        config_obj = ConfigService.build_compiler_config(
            config_path=Path(config) if config else None,
            pyproject_path=Path(pyproject) if pyproject else None,
            cli_overrides=cli_overrides or None,
        )
        if console is not None:
            config_obj = _apply_console_override(config_obj, console, target)
    except ConfigurationError as e:
        printer.error(str(e))
        logger.exception("%s", e)
        sys.exit(1)

    # Validate --required flag
    if required and (skip_release or not config_obj.tuf_enabled):
        raise typer.BadParameter(
            "--required only has an effect when the TUF release step runs "
            "(tuf_enabled, without --skip-release)."
        )

    # Delegate to the shared pipeline so installer and TUF release stages run
    # when enabled in the config — identical behaviour to EzCompiler.run_pipeline.
    from .python_api import EzCompiler  # noqa: PLC0415

    try:
        EzCompiler(config=config_obj).run_pipeline(
            console=config_obj.console,
            compiler=config_obj.compiler,
            skip_zip=no_zip,
            skip_installer=skip_installer,
            skip_release=skip_release,
            skip_build=skip_build,
            required=required,
            targets=list(target) if target else None,
        )
    except (
        ConfigurationError,
        CompilationError,
        TemplateError,
        VersionError,
        UploadError,
        ZipError,
        ReleaseError,
        SigningKeyError,
        InstallerError,
    ) as e:
        printer.error(str(e))
        logger.exception("%s", e)
        sys.exit(1)


def _apply_console_override(
    config_obj: CompilerConfig, console: bool, target: list[str] | None
) -> CompilerConfig:
    """Apply --console/--no-console to the project or to one target.

    Each target has its own console mode, so with targets the flag only
    makes sense for a single selected target.

    Raises:
        ConfigurationError: If several targets would be affected
    """
    if not config_obj.targets:
        return dataclasses.replace(config_obj, console=console)
    selected = config_obj.select_targets(target)
    if len(selected) != 1:
        raise ConfigurationError(
            "--console/--no-console applies to one target: select it with "
            "--target, or set 'console' in each target."
        )
    name = selected[0]
    targets = dict(config_obj.targets)
    targets[name] = dataclasses.replace(targets[name], console=console)
    config_obj.targets = targets
    return config_obj


@main.command(name="targets")
def targets_command(
    config: Annotated[
        Path | None,
        typer.Option(
            "--config", "-c", exists=True, help="Config file path (YAML, JSON)"
        ),
    ] = None,
    pyproject: Annotated[
        Path | None,
        typer.Option(
            "--pyproject", "-p", exists=True, help="Explicit pyproject.toml path"
        ),
    ] = None,
) -> None:
    """List the build targets as resolved from the configuration (read-only).

    Shows each target's executable, entry point and console mode, the
    primary target first marked with '*'.

    Example:

        ezcompiler targets
    """
    printer = _get_printer()
    logger = _get_logger()
    try:
        cfg = ConfigService.build_compiler_config(
            config_path=Path(config) if config else None,
            pyproject_path=Path(pyproject) if pyproject else None,
        )
    except ConfigurationError as e:
        printer.error(str(e))
        logger.exception("%s", e)
        sys.exit(1)

    if not cfg.targets:
        printer.info(
            f"No targets: single executable {cfg.executable_name}.exe "
            f"from {cfg.main_file}."
        )
        return
    printer.info(f"Targets of {cfg.project_name} (* = primary)")
    for target in cfg.targets.values():
        marker = "*" if target.primary else " "
        mode = "console" if target.console else "windowed"
        printer.info(
            f" {marker} {target.name:<12} {target.exe_name + '.exe':<24} "
            f"{mode:<9} {target.main_file}"
        )


@main.command(name="upload")
def upload_command(
    config: Annotated[
        Path | None,
        typer.Option(
            "--config", "-c", exists=True, help="Config file path (YAML, JSON)"
        ),
    ] = None,
    pyproject: Annotated[
        Path | None,
        typer.Option(
            "--pyproject", "-p", exists=True, help="Explicit pyproject.toml path"
        ),
    ] = None,
    repo_destination: Annotated[
        Literal["disk", "server", "r2"] | None,
        typer.Option(
            "--repo-destination",
            "-rd",
            help="Backend for the TUF tree (overrides config)",
        ),
    ] = None,
    release_destination: Annotated[
        Literal["disk", "server", "r2"] | None,
        typer.Option(
            "--release-destination",
            "-rld",
            help="Backend for the installer zip (overrides config)",
        ),
    ] = None,
    destination: Annotated[
        str | None,
        typer.Option(
            "--destination",
            "-d",
            help="Shared destination (override for repo and release)",
        ),
    ] = None,
) -> None:
    """[Deprecated] Use `ezcompiler publish update` / `publish release`.

    Shortcut chaining `publish update` (when tuf_enabled) then
    `publish release`, without confirmation. Platform publications
    (github) are refused: use `publish release`, which confirms them.

    Examples:

        ezcompiler upload --config ezcompiler.yaml

        ezcompiler upload --repo-destination r2 --destination uploads/
    """
    printer = _get_printer()
    logger = _get_logger()
    printer.warning(
        "`ezcompiler upload` is deprecated and will be removed in v5. "
        "Use `ezcompiler publish update` then "
        "`ezcompiler publish release`."
    )
    try:
        cfg = ConfigService.build_compiler_config(
            config_path=Path(config) if config else None,
            pyproject_path=Path(pyproject) if pyproject else None,
        )
    except ConfigurationError as e:
        printer.error(str(e))
        logger.exception("%s", e)
        sys.exit(1)

    rel_dest = release_destination or cfg.release_destination
    if rel_dest not in ("disk", "server", "r2"):
        printer.error(
            f"`ezcompiler upload` does not publish to {rel_dest}: a platform "
            "release requires confirmation. Use "
            "`ezcompiler publish update` then `ezcompiler publish release`."
        )
        sys.exit(1)

    # Delegates to the publish commands with an implicit --yes (spec §8):
    # upload stays non-interactive. A TUF tree failure exits before the
    # release.
    if cfg.tuf_enabled:
        publish_update_command(
            repo_destination=repo_destination,
            yes=True,
            config=config,
            pyproject=pyproject,
            destination=destination,
        )
    publish_release_command(
        release_destination=release_destination,
        yes=True,
        config=config,
        pyproject=pyproject,
        destination=destination,
    )


# ///////////////////////////////////////////////////////////////
# PUBLISH COMMANDS
# ///////////////////////////////////////////////////////////////


def _force_utf8_stdout() -> None:
    """Avoid UnicodeEncodeError on a Windows cp1252 console."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8", errors="replace")


def _read_notes_file(path: Path) -> str:
    """Read a release-notes file as UTF-8, or fail as a usage error."""
    try:
        return path.read_text(encoding="utf-8")
    except UnicodeDecodeError as e:
        raise typer.BadParameter(
            f"{path} is not UTF-8 encoded ({e.reason}).",
            param_hint="--notes-file",
        ) from None


def _format_size(num_bytes: int) -> str:
    """Format a byte size in a readable form."""
    size = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} GB"


def _describe_update_target(
    cfg: CompilerConfig, repo_dest: str, destination: str | None
) -> str:
    """Where ``publish update`` will land, mirroring UploaderService."""
    if repo_dest == "r2":
        return f"r2://{cfg.repo_endpoint} (bucket/prefix)"
    base = destination or cfg.resolved_repo_destination or ""
    if repo_dest == "server":
        return base.rstrip("/") + "/update/"
    return str(Path(expand_env_vars(base) or ".") / "update")


publish = typer.Typer(
    help="Publish the TUF update tree or a release.\n\n    Kept apart from the build pipeline: publication is a deliberate,\n    irreversible act, and asks for confirmation (unless --yes).\n    "
)
main.add_typer(publish, name="publish")


@publish.command("release")
def publish_release_command(
    config: Annotated[
        Path | None,
        typer.Option(
            "--config", "-c", exists=True, help="Config file path (YAML, JSON)"
        ),
    ] = None,
    pyproject: Annotated[
        Path | None,
        typer.Option(
            "--pyproject", "-p", exists=True, help="Explicit pyproject.toml path"
        ),
    ] = None,
    release_destination: Annotated[
        Literal["disk", "server", "r2", "github", "gitlab", "bitbucket"] | None,
        typer.Option(
            "--release-destination",
            "-rld",
            help="Publication backend (overrides config)",
        ),
    ] = None,
    destination: Annotated[
        str | None,
        typer.Option("--destination", "-d", help="Destination (override config)"),
    ] = None,
    tag: Annotated[
        str | None, typer.Option("--tag", help="Release tag (default: v<version>)")
    ] = None,
    title: Annotated[
        str | None,
        typer.Option("--title", help="Title (default: <project> v<version>)"),
    ] = None,
    notes: Annotated[
        str | None, typer.Option("--notes", help="Release body (literal)")
    ] = None,
    notes_file: Annotated[
        Path | None,
        typer.Option(
            "--notes-file",
            exists=True,
            dir_okay=False,
            help="File holding the release body",
        ),
    ] = None,
    prerelease: Annotated[
        bool | None,
        typer.Option(
            "--prerelease/--no-prerelease",
            help="Force the pre-release label (default: inferred from the version)",
        ),
    ] = None,
    draft: Annotated[
        bool, typer.Option("--draft", help="Create the release unpublished")
    ] = False,
    create_tag: Annotated[
        bool,
        typer.Option(
            "--create-tag",
            help="Create the remote Git tag if absent (prints a warning and requires confirmation)",
        ),
    ] = False,
    expected_commit: Annotated[
        str | None,
        typer.Option(
            "--expected-commit",
            help="Expected Git commit SHA (must match existing remote tag, or pushed commit for --create-tag)",
        ),
    ] = None,
    resume: Annotated[
        bool,
        typer.Option(
            "--resume",
            help="Resume an incomplete draft release upload instead of failing",
        ),
    ] = False,
    hostname: Annotated[
        str | None,
        typer.Option(
            "--hostname",
            "-H",
            help="Self-hosted GitLab hostname override (e.g. gitgud.io)",
        ),
    ] = None,
    account: Annotated[
        str | None,
        typer.Option("--account", help="Keyring account profile label"),
    ] = None,
    no_keyring: Annotated[
        bool,
        typer.Option(
            "--no-keyring",
            help="Ignore OS keyring and read credentials from environment variables only",
        ),
    ] = False,
    yes: Annotated[
        bool, typer.Option("--yes", "-y", help="Do not ask for confirmation")
    ] = False,
) -> None:
    """Publish the installer and the zip as a release.

    On github or gitlab, creates a Release attaching the artifacts. On disk,
    server or r2, copies the files to the configured destination.

    Examples:

        ezcompiler publish release

        ezcompiler publish release --yes --notes-file CHANGELOG.md
    """
    _force_utf8_stdout()
    printer = _get_printer()
    logger = _get_logger()

    if notes and notes_file:
        raise typer.BadParameter("--notes and --notes-file are mutually exclusive.")

    try:
        cfg = ConfigService.build_compiler_config(
            config_path=Path(config) if config else None,
            pyproject_path=Path(pyproject) if pyproject else None,
        )

        resolved_tag = tag or f"v{cfg.version}"
        resolved_title = title or f"{cfg.project_name} v{cfg.version}"
        is_pre = is_prerelease(cfg.version) if prerelease is None else prerelease

        # Routing and the port lifecycle live in PublishService: the CLI
        # only shows the recap and asks for confirmation.
        preflight = PublishService.preflight_release(
            cfg,
            tag=resolved_tag,
            release_destination=release_destination,
            create_tag=create_tag,
            expected_commit=expected_commit,
            hostname=hostname,
            account=account,
            no_keyring=no_keyring,
        )

        # File path (disk/server/r2): historical behavior, without
        # confirmation — nothing is irreversible on the client side. The
        # assets are reassembled into release/ by the service, as before.
        if not preflight.is_platform:
            ignored = [
                flag
                for flag, given in (
                    ("--tag", tag),
                    ("--title", title),
                    ("--notes", notes),
                    ("--notes-file", notes_file),
                    ("--draft", draft),
                    ("--prerelease/--no-prerelease", prerelease is not None),
                    ("--create-tag", create_tag),
                    ("--expected-commit", expected_commit),
                    ("--resume", resume),
                    ("--hostname", hostname),
                )
                if given
            ]
            if ignored:
                printer.warning(
                    f"Ignored outside a platform release: {', '.join(ignored)}."
                )
            PublishService.publish_release(
                cfg,
                [],
                tag=resolved_tag,
                title=resolved_title,
                destination=destination,
                release_destination=release_destination,
            )
            printer.success("Release assets transferred")
            logger.info("Release assets uploaded")
            return

        if destination:
            raise typer.BadParameter(
                "--destination does not apply to a platform publication: "
                "the repository comes from release_endpoint (owner/repo)."
            )

        # Every check runs BEFORE the recap: once the operator confirms,
        # only a network risk is left.
        body = _read_notes_file(notes_file) if notes_file else notes
        assets = list(preflight.assets)

        _show_release_recap(
            preflight,
            resolved_tag,
            resolved_title,
            is_pre,
            draft,
            body,
            resume=resume,
        )

        if (
            preflight.will_create_tag
            and not yes
            and not typer.confirm(
                f"Remote tag '{resolved_tag}' does not exist. Create it remotely?",
                default=False,
            )
        ):
            printer.info(_CANCELLED_MESSAGE)
            sys.exit(1)

        if not yes and not typer.confirm("Publish this release?", default=False):
            printer.info(_CANCELLED_MESSAGE)
            sys.exit(1)

        url = PublishService.publish_release(
            cfg,
            assets,
            tag=resolved_tag,
            title=resolved_title,
            notes=body,
            prerelease=is_pre,
            draft=draft,
            release_destination=release_destination,
            expected_digests=preflight.asset_digests,
            target_commit=preflight.target_commit,
            resume=resume,
            hostname=hostname,
            account=account,
            no_keyring=no_keyring,
        )
        printer.success(f"Release {resolved_tag} published: {url}")
        logger.info("Release %s published: %s", resolved_tag, url)

    except (
        AuthError,
        ConfigurationError,
        PublishError,
        UploadError,
        ReleaseError,
    ) as e:
        printer.error(str(e))
        logger.exception("%s", e)
        sys.exit(1)


@publish.command("update")
def publish_update_command(
    config: Annotated[
        Path | None,
        typer.Option(
            "--config", "-c", exists=True, help="Config file path (YAML, JSON)"
        ),
    ] = None,
    pyproject: Annotated[
        Path | None,
        typer.Option(
            "--pyproject", "-p", exists=True, help="Explicit pyproject.toml path"
        ),
    ] = None,
    repo_destination: Annotated[
        Literal["disk", "server", "r2"] | None,
        typer.Option(
            "--repo-destination",
            "-rd",
            help="Backend for the TUF tree (overrides config)",
        ),
    ] = None,
    destination: Annotated[
        str | None,
        typer.Option("--destination", "-d", help="Destination (override config)"),
    ] = None,
    yes: Annotated[
        bool, typer.Option("--yes", "-y", help="Do not ask for confirmation")
    ] = False,
    allow_stale: Annotated[
        bool,
        typer.Option(
            "--allow-stale",
            help="Publish even if the tree does not hold the config version",
        ),
    ] = False,
) -> None:
    """Publish the TUF update tree.

    Refused when the version of the config is not signed in the tree.

    The more irreversible of the two publications: TUF metadata versions
    are monotonic and clients auto-update with no human action. You do
    not unpublish, you republish higher.

    Examples:

        ezcompiler publish update

        ezcompiler publish update --repo-destination r2 --yes
    """
    _force_utf8_stdout()
    printer = _get_printer()
    logger = _get_logger()

    try:
        cfg = ConfigService.build_compiler_config(
            config_path=Path(config) if config else None,
            pyproject_path=Path(pyproject) if pyproject else None,
        )

        repo_dir = TufService.repo_dir(cfg)
        # Read the version from the signed tree itself: that is the one
        # clients will receive, not necessarily the config one.
        withdrawn = TufService.withdrawn_versions(repo_dir)
        tree_version = TufService.read_tree_version(cfg, allow_empty=bool(withdrawn))
        # Before the recap: --yes must not turn a forgotten release step into
        # a successful publication of the previous version.
        if not allow_stale:
            TufService.ensure_version_in_tree(cfg)
        config_withdrawn = any(
            TufService.same_version(cfg.version, w) for w in withdrawn
        )
        shown = tree_version or "none (all withdrawn)"

        repo_dest = repo_destination or cfg.repo_destination
        if repo_dest == "r2" and destination:
            printer.warning(
                "--destination is ignored with r2: the target comes from "
                "repo_endpoint (bucket/prefix)."
            )
        target = _describe_update_target(cfg, repo_dest, destination)
        file_count = sum(1 for f in repo_dir.rglob("*") if f.is_file())

        printer.info("─" * 60)
        printer.info("TUF update tree to publish")
        printer.info(f"   Backend    : {repo_dest}")
        printer.info(f"   Destination: {target}")
        printer.info(f"   Version    : {shown}")
        printer.info(f"   Files      : {file_count}")
        printer.info("─" * 60)
        if config_withdrawn:
            printer.warning(
                f"{cfg.version} was withdrawn: the republished tree offers "
                f"{shown}, so that {cfg.version} no longer reaches new "
                f"clients. Clients already on {cfg.version} stay there until "
                "a higher version."
            )
        elif tree_version is None:
            printer.warning(
                "The republished tree no longer offers any version: "
                "installed clients stay on their current version."
            )
        else:
            if not TufService.same_version(tree_version, cfg.version):
                printer.warning(
                    f"The config announces {cfg.version}, but the signed tree "
                    f"carries {tree_version}: {tree_version} is what will be "
                    "published."
                )
            printer.warning(
                f"Installed clients will move to {shown} automatically. "
                "This publication cannot be undone, only replaced by a "
                "higher version."
            )

        if not yes and not typer.confirm("Publish this tree?", default=False):
            printer.info(_CANCELLED_MESSAGE)
            sys.exit(1)

        PublishService.publish_update(
            cfg,
            destination=destination,
            repo_destination=repo_destination,
            allow_stale=allow_stale,
        )
        printer.success(f"TUF tree published ({repo_dest})")
        logger.info("TUF update tree published (%s)", repo_dest)

    except (ConfigurationError, UploadError, ReleaseError) as e:
        printer.error(str(e))
        logger.exception("%s", e)
        sys.exit(1)


@main.command()
def init(
    format_type: Annotated[
        Literal["yaml", "json", "pyproject"], typer.Argument(case_sensitive=False)
    ],
    output_dir: Annotated[
        Path | None,
        typer.Option(
            "--output",
            "-o",
            file_okay=False,
            dir_okay=True,
            help="Output directory (defaults to current working directory)",
        ),
    ] = None,
) -> None:
    """
    Initialize a new EzCompiler project with FORMAT_TYPE configuration.

    FORMAT_TYPE must be one of: yaml, json, pyproject.

    \b
    Examples:
        ezcompiler init yaml
        ezcompiler init json -o ./configs
        ezcompiler init pyproject -o ../my-project
    """
    printer = _get_printer()
    logger = _get_logger()

    try:
        # Resolve output directory (default: CWD)
        output_dir = output_dir or Path.cwd()
        output_dir.mkdir(parents=True, exist_ok=True)

        printer.info(f"Initializing EzCompiler project in {output_dir}...")

        # Collect basic project information via prompts (outside progress bar)
        project_name = typer.prompt(_PROJECT_NAME_LABEL)
        version = typer.prompt("Version", default="1.0.0")
        project_description = typer.prompt(_PROJECT_DESCRIPTION_LABEL, default="")
        company_name = typer.prompt(_COMPANY_NAME_LABEL, default="")
        author = typer.prompt("Author", default="")
        main_file = typer.prompt(_MAIN_FILE_LABEL, default=_DEFAULT_MAIN_FILE)

        # Build configuration dictionary with sensible defaults
        config_dict: dict[str, Any] = {
            "version": version,
            "project_name": project_name,
            "project_description": project_description,
            "company_name": company_name,
            "author": author,
            "main_file": main_file,
            "icon": "",
            "version_filename": _DEFAULT_VERSION_FILE,
            "output_folder": "dist",
            "include_files": {"files": [], "folders": []},
            "packages": [],
            "includes": [],
            "excludes": ["debugpy", "test", "unittest"],
            "compilation": {
                "console": True,
                "compiler": "PyInstaller",
            },
            "upload": {
                "repo_destination": "disk",
                "release_destination": "disk",
                "repo_endpoint": "",
                "release_endpoint": "",
            },
            "optimize": True,
            "strip": False,
            "advanced": {"debug": False},
        }

        # File generation with progress tracking
        stages: list[StageConfig] = [
            {
                "name": "config",
                "type": "spinner",
                "description": f"Generating {format_type} configuration",
            },
            {"name": "build", "type": "spinner", "description": "Generating build.py"},
        ]

        template_service = _get_template_service()
        current_phase = "config"
        pipeline_error: Exception | None = None

        with printer.wizard.dynamic_layered_progress(stages) as dlp:
            try:
                # Config file generation
                current_phase = "config"
                dlp.update_layer("config", 0, f"Writing {format_type} file...")

                if format_type == "yaml":
                    yaml_content = template_service.process_config_template(
                        "yaml", config_dict
                    )
                    target = output_dir / _YAML_CONFIG_FILENAME
                    target.write_text(yaml_content, encoding="utf-8")
                    logger.info(f"ezcompiler.yaml generated: {target}")

                elif format_type == "json":
                    json_content = template_service.process_config_template(
                        "json", config_dict
                    )
                    target = output_dir / _JSON_CONFIG_FILENAME
                    target.write_text(json_content, encoding="utf-8")
                    logger.info(f"ezcompiler.json generated: {target}")

                else:  # pyproject
                    _create_or_update_pyproject(
                        output_dir / "pyproject.toml", config_dict
                    )

                dlp.complete_layer("config")

                # Setup file generation
                current_phase = "build"
                dlp.update_layer("build", 0, "Processing template...")
                template_service.generate_setup_file(config_dict, output_dir=output_dir)
                logger.info(f"build.py generated: {output_dir / 'build.py'}")
                dlp.complete_layer("build")

            except (TemplateError, ConfigError) as e:
                dlp.handle_error(current_phase, str(e))
                dlp.emergency_stop(str(e))
                pipeline_error = e
            except Exception as e:
                dlp.handle_error(current_phase, str(e))
                dlp.emergency_stop(str(e))
                pipeline_error = e

        if pipeline_error:
            printer.error(str(pipeline_error))
            logger.error("%s", pipeline_error, exc_info=pipeline_error)
            sys.exit(1)

        printer.success("EzCompiler project initialized successfully")
        printer.tip("Run 'ezcompiler compile' to build your project.")

    except (TemplateError, ConfigError) as e:
        printer.error(str(e))
        logger.exception("%s", e)
        sys.exit(1)


tuf = typer.Typer(
    help="Local TUF update tree: keys, status, version withdrawal.\n\n    These commands only change the local tree; `ezcompiler publish\n    update` publishes it.\n    "
)
main.add_typer(tuf, name="tuf")


@tuf.command("init")
def tuf_init(
    config: Annotated[
        Path | None,
        typer.Option(
            "--config", "-c", exists=True, help="Config file path (YAML, JSON)"
        ),
    ] = None,
    pyproject: Annotated[
        Path | None,
        typer.Option(
            "--pyproject", "-p", exists=True, help="Explicit pyproject.toml path"
        ),
    ] = None,
) -> None:
    """Initialise TUF signing keys and repository skeleton.

    Run once per project, before the first `ezcompiler compile` with
    tuf_enabled = true. Keys are written to tuf_keys_dir (config).
    Safe to re-run: skips silently when keys already exist.
    """
    printer = _get_printer()
    logger = _get_logger()
    try:
        compiler_config = ConfigService.build_compiler_config(
            config_path=Path(config) if config else None,
            pyproject_path=Path(pyproject) if pyproject else None,
        )
        repo_dir = TufService.repo_dir(compiler_config)
        keys_dir = TufService.keys_dir(compiler_config)
        initialized = ReleaseService.init_release(
            app_name=compiler_config.project_name,
            repo_dir=repo_dir,
            keys_dir=keys_dir,
            releaser_config={
                "keys_dir": keys_dir,
                "expiration_days": compiler_config.tuf_expiration_days,
            },
        )
        if initialized:
            printer.success(f"TUF keys initialized in {keys_dir}")
            logger.info("TUF keys initialized: %s", keys_dir)
        else:
            printer.info(f"Keys already present in {keys_dir} — skipped.")
            logger.info("TUF keys already present, skipped.")
    except (ReleaseError, SigningKeyError, ConfigError, ConfigurationError) as e:
        printer.error(str(e))
        logger.exception("%s", e)
        sys.exit(1)


@tuf.command("migrate-keys")
def tuf_migrate_keys(
    source_dir: Annotated[
        Path,
        typer.Argument(
            exists=True, file_okay=False, help="Keystore written by ezcompiler 4.x"
        ),
    ],
    target_dir: Annotated[
        Path,
        typer.Argument(file_okay=False, help="New keystore, outside source_dir"),
    ],
) -> None:
    """Convert a tufup keystore (ezcompiler 4.x) to the eztuf format.

    Run once when upgrading to ezcompiler 5. Key IDs are kept, so the
    published root metadata still verifies and installed applications keep
    receiving updates. The original files are left untouched; point
    tuf_keys_dir at TARGET_DIR afterwards. Encrypted keys ask for their
    password.

    The .tufup-repo-config file of the current directory is converted too,
    as `ezcompiler tuf migrate-config` does.

    Examples:

        ezcompiler tuf migrate-keys .tuf_keys .tuf_keys_v5
    """
    printer = _get_printer()
    logger = _get_logger()
    try:
        converted = ReleaseService.migrate_keys(source_dir, target_dir)
    except (ReleaseError, SigningKeyError) as e:
        printer.error(str(e))
        logger.exception("%s", e)
        sys.exit(1)
    if not converted:
        printer.warning(f"No tufup key file found in {source_dir}.")
        return
    printer.success(f"{len(converted)} key file(s) converted into {target_dir}")
    printer.tip(f"Set tuf_keys_dir to {target_dir} in your configuration.")
    logger.info("TUF keys migrated: %s -> %s", source_dir, target_dir)
    try:
        _migrate_repo_config(target_dir)
    except ReleaseError as e:
        printer.error(str(e))
        printer.tip(
            "The keys are converted. Fix the config file, then run "
            f"`ezcompiler tuf migrate-config {target_dir}`."
        )
        logger.exception("%s", e)
        sys.exit(1)


def _migrate_repo_config(keys_dir: Path) -> None:
    """Convert .tufup-repo-config for ``keys_dir`` and report what was done."""
    printer = _get_printer()
    backup = ReleaseService.migrate_config(keys_dir)
    if backup is None:
        printer.info("No .tufup-repo-config to convert in the current directory.")
        return
    printer.success(f".tufup-repo-config converted (original kept as {backup.name})")
    _get_logger().info("TUF repository config migrated, backup: %s", backup)


@tuf.command("migrate-config")
def tuf_migrate_config(
    keys_dir: Annotated[
        Path,
        typer.Argument(
            exists=True, file_okay=False, help="Keystore converted by migrate-keys"
        ),
    ],
) -> None:
    """Convert .tufup-repo-config (ezcompiler 4.x) to the eztuf format.

    `migrate-keys` already does it. Run this command from the project
    directory when the keys were converted by ezcompiler 5.3 or older, which
    left the file unchanged. The settings eztuf refuses are removed, keys_dir
    points at KEYS_DIR and the original is kept as .tufup-repo-config.bak.

    Examples:

        ezcompiler tuf migrate-config .tuf_keys_v5
    """
    try:
        _migrate_repo_config(keys_dir)
    except ReleaseError as e:
        _get_printer().error(str(e))
        _get_logger().exception("%s", e)
        sys.exit(1)


@tuf.command("refresh")
def tuf_refresh(
    config: Annotated[
        Path | None,
        typer.Option(
            "--config", "-c", exists=True, help="Config file path (YAML, JSON)"
        ),
    ] = None,
    pyproject: Annotated[
        Path | None,
        typer.Option(
            "--pyproject", "-p", exists=True, help="Explicit pyproject.toml path"
        ),
    ] = None,
    roles: Annotated[
        list[str] | None,
        typer.Option(
            "--role",
            help="TUF role(s) to refresh (repeatable). Default: targets/snapshot/timestamp.",
        ),
    ] = None,
    days: Annotated[
        int | None,
        typer.Option(
            "--days",
            help="Expiration in days from now (default: config tuf_expiration_days).",
        ),
    ] = None,
) -> None:
    """Re-sign TUF metadata to extend expiration without a new release.

    Native eztuf keep-alive for projects updated irregularly: repushes the
    expiration date of the short-lived roles so clients keep trusting the
    repository between releases. Requires signing keys (`tuf init`).
    """
    printer = _get_printer()
    logger = _get_logger()
    try:
        compiler_config = ConfigService.build_compiler_config(
            config_path=Path(config) if config else None,
            pyproject_path=Path(pyproject) if pyproject else None,
        )
        from .python_api import EzCompiler  # noqa: PLC0415

        repo = EzCompiler(config=compiler_config).refresh_release_expiration(
            roles=tuple(roles) if roles else ("targets", "snapshot", "timestamp"),
            days=days,
        )
        printer.success(f"TUF metadata expiration refreshed in {repo}")
        logger.info("TUF metadata expiration refreshed: %s", repo)
    except (ReleaseError, SigningKeyError, ConfigError, ConfigurationError) as e:
        printer.error(str(e))
        logger.exception("%s", e)
        sys.exit(1)


@tuf.command("status")
def tuf_status(
    config: Annotated[
        Path | None,
        typer.Option(
            "--config", "-c", exists=True, help="Config file path (YAML, JSON)"
        ),
    ] = None,
    pyproject: Annotated[
        Path | None,
        typer.Option(
            "--pyproject", "-p", exists=True, help="Explicit pyproject.toml path"
        ),
    ] = None,
) -> None:
    """Show the state of the local TUF tree (read-only).

    Signed versions, flags, role expirations and withdrawn versions.

    Example:

        ezcompiler tuf status
    """
    _force_utf8_stdout()
    printer = _get_printer()
    logger = _get_logger()
    try:
        cfg = ConfigService.build_compiler_config(
            config_path=Path(config) if config else None,
            pyproject_path=Path(pyproject) if pyproject else None,
        )
        status = TufService.status(cfg)
    except (ConfigurationError, ReleaseError) as e:
        printer.error(str(e))
        logger.exception("%s", e)
        sys.exit(1)

    printer.info(f"TUF tree: {status.repo_dir}")
    printer.info("Versions (newest to oldest)")
    if not status.versions:
        printer.info("   (none)")
    for v in status.versions:
        flags = [
            f for f, on in (("mandatory", v.required), ("patch", v.has_patch)) if on
        ]
        printer.info(f"   {v.version:<12} {'  '.join(flags)}".rstrip())

    printer.info("Expirations")
    for role, expires in status.expirations.items():
        refresh = "ezcompiler tuf refresh" + (" --role root" if role == "root" else "")
        days = status.days_left(role)
        line = f"   {role:<10} {expires:%Y-%m-%d}   ({days} d)"
        if days <= 0:
            printer.error(f"{line}   expired: run `{refresh}`")
        elif days < cfg.tuf_expiration_warn_days:
            printer.warning(f"{line}   expiring soon: run `{refresh}`")
        else:
            printer.info(line)

    printer.info("Withdrawn versions: " + (", ".join(status.withdrawn) or "none"))


@tuf.command("remove-latest")
def tuf_remove_latest(
    config: Annotated[
        Path | None,
        typer.Option(
            "--config", "-c", exists=True, help="Config file path (YAML, JSON)"
        ),
    ] = None,
    pyproject: Annotated[
        Path | None,
        typer.Option(
            "--pyproject", "-p", exists=True, help="Explicit pyproject.toml path"
        ),
    ] = None,
    yes: Annotated[
        bool, typer.Option("--yes", "-y", help="Do not ask for confirmation")
    ] = False,
) -> None:
    """Withdraw the latest version from the local TUF tree and re-sign it.

    Clients that do not have this version yet will no longer receive it
    once the tree is republished (`ezcompiler publish update`). Those that
    already have it will only leave it for a higher version.

    Examples:

        ezcompiler tuf remove-latest

        ezcompiler tuf remove-latest --yes
    """
    _force_utf8_stdout()
    printer = _get_printer()
    logger = _get_logger()
    try:
        cfg = ConfigService.build_compiler_config(
            config_path=Path(config) if config else None,
            pyproject_path=Path(pyproject) if pyproject else None,
        )
        keys_dir = TufService.keys_dir(cfg)
        if not keys_dir.is_dir():
            raise SigningKeyError(
                f"Signing keys not found: {keys_dir}. "
                "Run `ezcompiler tuf init` or fix tuf_keys_dir."
            )
        status = TufService.status(cfg)
        if not status.versions:
            raise ReleaseError(f"No version to withdraw in {status.repo_dir}.")

        latest = status.versions[0]
        previous = status.versions[1].version if len(status.versions) > 1 else None
        files = [f"{cfg.project_name}-{latest.version}.tar.gz"]
        if latest.has_patch:
            files.append(f"{cfg.project_name}-{latest.version}.patch")

        printer.info("─" * 60)
        printer.info(f"Version withdrawn: {latest.version}")
        printer.info(f"Files deleted locally: {', '.join(files)}")
        printer.info(f"New latest version: {previous or 'none'}")
        printer.info("─" * 60)
        if previous is None:
            printer.warning(
                "This is the only version in the tree: once republished, it "
                "will offer no version at all."
            )
        printer.warning(
            f"Clients that already installed {latest.version} stay there: "
            "only a higher version will move them off it."
        )

        if not yes and not typer.confirm("Withdraw this version?", default=False):
            printer.info(_CANCELLED_MESSAGE)
            sys.exit(1)

        removed = TufService.remove_latest(cfg)
        printer.success(f"Version {removed} withdrawn from the local tree, re-signed.")
        printer.info(
            "Next: `ezcompiler compile --required` with a version "
            f"> {removed}, then `ezcompiler publish update`."
        )
        logger.info("TUF version %s withdrawn locally", removed)

    except (ConfigurationError, ReleaseError, SigningKeyError) as e:
        printer.error(str(e))
        logger.exception("%s", e)
        sys.exit(1)


release = typer.Typer(help="[Deprecated] Use `ezcompiler tuf` instead.")
main.add_typer(release, name="release", hidden=True)


@release.command("init")
def _release_init(
    config: Annotated[Path | None, typer.Option("--config", "-c", exists=True)] = None,
    pyproject: Annotated[
        Path | None, typer.Option("--pyproject", "-p", exists=True)
    ] = None,
) -> None:
    """[Deprecated] Alias of `ezcompiler tuf init`."""
    _get_printer().warning(
        "`ezcompiler release init` is deprecated and will be removed in v5. "
        "Use `ezcompiler tuf init`."
    )
    tuf_init(config, pyproject)


@release.command("refresh")
def _release_refresh(
    config: Annotated[Path | None, typer.Option("--config", "-c", exists=True)] = None,
    pyproject: Annotated[
        Path | None, typer.Option("--pyproject", "-p", exists=True)
    ] = None,
    roles: Annotated[list[str] | None, typer.Option("--role")] = None,
    days: Annotated[int | None, typer.Option("--days")] = None,
) -> None:
    """[Deprecated] Alias of `ezcompiler tuf refresh`."""
    _get_printer().warning(
        "`ezcompiler release refresh` is deprecated and will be removed in v5. "
        "Use `ezcompiler tuf refresh`."
    )
    tuf_refresh(config, pyproject, roles, days)


updater = typer.Typer(help="Updater client generation (eztuf).")
main.add_typer(updater, name="updater")


@updater.command("generate")
def updater_generate(
    config_path: Annotated[
        Path | None,
        typer.Option(
            "--config",
            exists=True,
            dir_okay=False,
            help="Path to ezcompiler config file (auto-detected if omitted).",
        ),
    ] = None,
    output_dir: Annotated[
        Path | None,
        typer.Option(
            "--output-dir",
            file_okay=False,
            help="Directory where updater files are written (default: main_file directory).",
        ),
    ] = None,
    no_patch: Annotated[
        bool,
        typer.Option("--no-patch", help="Do not add generated files to include_files."),
    ] = False,
) -> None:
    """Generate update.py, settings.py, and copy root.json for the compiled app.

    Run before compiling. The generated files must be included in the
    bundle (done automatically unless --no-patch is specified).
    """
    printer = _get_printer()
    logger = _get_logger()
    try:
        config_service = ConfigService()
        cfg_dict = config_service.load_config(config_path)
        from ..shared import CompilerConfig  # noqa: PLC0415

        compiler_config = CompilerConfig.from_dict(cfg_dict)
        resolved_dir = output_dir or Path(compiler_config.main_file).parent
        files = UpdaterService.generate(compiler_config, resolved_dir)

        if not no_patch:
            compiler_config.include_files["files"].extend(str(f) for f in files)

        printer.success(f"Updater files generated in {resolved_dir}")
        for f in files:
            printer.info(f"  {f.name}")
        logger.info("Updater generated: %s", [str(f) for f in files])

    except Exception as e:
        printer.error(str(e))
        logger.exception("%s", e)
        sys.exit(1)


def _create_or_update_pyproject(path: Path, config_dict: dict[str, Any]) -> None:
    """Create or update a pyproject.toml with the [tool.ezcompiler] section."""
    printer = _get_printer()
    logger = _get_logger()

    # Read existing file or start empty
    data: dict[str, Any] = {}
    if path.exists():
        with open(path, "rb") as f:
            data = tomllib.load(f)
        printer.info(f"Updating existing pyproject.toml: {path}")
    else:
        printer.info(f"Creating new pyproject.toml: {path}")

    # Add/update [tool.ezcompiler] section
    if "tool" not in data:
        data["tool"] = {}
    data["tool"]["ezcompiler"] = config_dict

    # Write back
    with open(path, "wb") as f:
        tomli_w.dump(data, f)

    printer.success(f"pyproject.toml updated: {path}")
    logger.info(f"pyproject.toml updated: {path}")


if __name__ == "__main__":
    main()
