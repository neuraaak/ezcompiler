# ///////////////////////////////////////////////////////////////
# COMPILER_CONFIG - Configuration dataclass
# Project: ezcompiler
# ///////////////////////////////////////////////////////////////

"""
Compiler configuration - Configuration dataclass for EzCompiler.

This module provides the CompilerConfig dataclass for centralizing all
configuration parameters needed for project compilation, versioning,
packaging, and distribution.
"""

from __future__ import annotations

# ///////////////////////////////////////////////////////////////
# IMPORTS
# ///////////////////////////////////////////////////////////////
# Standard library imports
import copy
import dataclasses
import math
import re
from dataclasses import dataclass, field
from pathlib import Path, PureWindowsPath
from typing import TYPE_CHECKING, Any, Literal

# Local imports
from ._constants import TUF_PUBLIC_DIRS
from ._installer_config import InstallerConfig, raise_on_legacy_installer_keys
from ._target_config import TargetConfig
from .exceptions import ConfigurationError

if TYPE_CHECKING:
    from .._types import ReleaseDestination, RepoDestination

# ///////////////////////////////////////////////////////////////
# CONSTANTS
# ///////////////////////////////////////////////////////////////

# Appearance accepted by eztuf's GUI installer (eztuf.updater checks the
# same values at runtime, after the build).
UPDATER_GUI_CHOICES: dict[str, tuple[str, ...]] = {
    "tuf_updater_gui_theme": ("system", "light", "dark"),
    "tuf_updater_gui_language": ("system", "en", "fr"),
    "tuf_updater_gui_layout": ("classic", "centered", "split", "compact"),
    "tuf_updater_gui_buttons": ("rounded", "pill", "square"),
    "tuf_updater_gui_background": (
        "plain",
        "cubes",
        "data",
        "matrix",
        "ripple",
        "contours",
        "circuit",
        "orbits",
    ),
}
_UPDATER_GUI_ACCENT = re.compile(r"#?[0-9a-fA-F]{6}")
_UPDATER_GUI_ICON_SUFFIXES = (".png", ".ico")

# Mapping compiler name -> per-compiler config section key.
# Only the section matching config.compiler is applied; the others may
# coexist in the file as ready-to-use alternative configurations.
COMPILER_SECTION_KEYS: dict[str, str] = {
    "PyInstaller": "pyinstaller",
    "Cx_Freeze": "cx_freeze",
    "Nuitka": "nuitka",
}

# Keys accepted by each nested config section. The flattening of from_dict()
# validates against this schema: without it, any field is accepted in any
# section and a key present in two sections is resolved by the merge order.
# 'installer' is not listed here — it stays a sub-object (InstallerConfig).
SECTION_SCHEMA: dict[str, frozenset[str]] = {
    "compilation": frozenset({"console", "compiler", "compile_timeout"}),
    "upload": frozenset(
        {
            "repo_destination",
            "release_destination",
            "repo_endpoint",
            "release_endpoint",
            "release_host",
            "repo_public_url",
            "disk_upload_mode",
            "release_latest_alias",
            "release_keep",
        }
    ),
    "advanced": frozenset({"debug"}),
    "release": frozenset(
        {
            "tuf_enabled",
            "tuf_repo_dir",
            "tuf_keys_dir",
            "tuf_expiration_days",
            "tuf_expiration_warn_days",
            "tuf_updater_gui",
            "tuf_updater_gui_theme",
            "tuf_updater_gui_accent",
            "tuf_updater_gui_language",
            "tuf_updater_gui_layout",
            "tuf_updater_gui_buttons",
            "tuf_updater_gui_background",
            "tuf_updater_gui_icon",
            "tuf_update_url_env",
            "tuf_update_url_path",
        }
    ),
}

# Keys removed by past migrations, with the message that names the
# replacement. Checked both inside a section (during the strict flattening)
# and at the top level, so the diagnostic is the same wherever the key sits.
REMOVED_KEYS: dict[str, str] = {
    "repo_path": "'repo_path' was removed. Use 'upload.repo_endpoint'.",
    "server_url": "'server_url' was removed. Use 'upload.repo_endpoint' or 'upload.release_endpoint'.",
    "update_repo_url": "'update_repo_url' was removed. Use 'upload.repo_endpoint'.",
    "r2_bucket": "'r2_bucket' was removed. Use 'upload.repo_endpoint' in \"bucket/prefix\" form.",
    "r2_remote_prefix": "'r2_remote_prefix' was removed. See 'upload.repo_endpoint' (\"bucket/prefix\" form).",
    "release_needed": "'release_needed' was renamed to 'tuf_enabled'.",
    "release_type": "'release_type' was removed. eztuf is the only release backend.",
    "repo_needed": "'repo_needed' was removed. Use 'release.tuf_enabled'.",
    "structure": "'upload.structure' / 'upload_structure' was removed. "
    "Use 'upload.repo_destination' and 'upload.release_destination'.",
    "upload_structure": "'upload.structure' / 'upload_structure' was removed. "
    "Use 'upload.repo_destination' and 'upload.release_destination'.",
    "zip_needed": "'zip_needed' was removed. The zip is always produced when "
    "tuf_enabled=True. In the release-less flow, the zip depends on the "
    "compilation result.",
}

# Default deadline of one compiler run, in seconds. Generous enough for a
# large Nuitka build, short enough to stop a build that hangs. 0 disables it.
DEFAULT_COMPILE_TIMEOUT_SECONDS = 3600

_ENV_NAME_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_OWNER_REPO_RE = re.compile(r"[A-Za-z0-9._-]+/[A-Za-z0-9._-]+")
_GITLAB_PROJECT_PATH_RE = re.compile(r"[A-Za-z0-9._-]+(?:/[A-Za-z0-9._-]+)+")
_RELEASE_HOST_RE = re.compile(
    r"^[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?(?::[0-9]{1,5})?$"
)

# Folder, next to the output folder, where each target is compiled before
# the outputs are merged into the bundle.
STAGING_DIRNAME = ".ezcompiler-staging"


def project_setting_keys() -> frozenset[str]:
    """Keys that describe the whole bundle, refused inside a target.

    Every configuration field and section, except the per-executable keys a
    target may refine. Used to tell a misplaced project setting apart from a
    plain typo in a target table.
    """
    from ._target_config import TARGET_KEYS  # noqa: PLC0415

    keys = {f.name for f in dataclasses.fields(CompilerConfig)}
    keys |= set(SECTION_SCHEMA)
    for section_keys in SECTION_SCHEMA.values():
        keys |= section_keys
    keys |= {"installer", "version_file"}
    return frozenset(keys - TARGET_KEYS)


# ///////////////////////////////////////////////////////////////
# CLASSES
# ///////////////////////////////////////////////////////////////


@dataclass
class CompilerConfig:
    """
    Configuration class for project compilation.

    Centralizes all configuration parameters needed for project
    compilation, version generation, packaging, and distribution.
    Validates configuration on initialization and provides helper
    properties for file paths.

    Attributes:
        version: Project version (e.g., "1.0.0")
        project_name: Name of the project
        main_file: Path to main Python file
        include_files: Dict with 'files' and 'folders' lists
        output_folder: Path to output directory
        version_filename: Name of version info file (default: "version_info.txt")
        project_description: Project description
        company_name: Company or organization name
        author: Project author
        icon: Path to project icon
        packages: List of Python packages to include
        includes: List of modules to include
        excludes: List of modules to exclude
        console: Show console window in compiled app (default: True)
        compiler: Compiler to use - "" (unset -> prompt), "Cx_Freeze", "PyInstaller", "Nuitka"
        compile_timeout: Deadline of the compiler run in seconds; the
            compiler and its child processes are stopped when it expires.
            0 disables it (default: 3600)
        repo_destination: TUF repo upload backend - "disk" | "server" | "r2"
        release_destination: Release asset destination - disk, server, r2,
            github, or gitlab
        repo_endpoint: Endpoint for TUF repo upload (path, URL, or "bucket/prefix").
            Environment variables of a disk path are expanded when publishing
        release_endpoint: Release endpoint (path, URL, bucket/prefix, or
            owner/repo). Same expansion as repo_endpoint
        disk_upload_mode: How publishing to a folder treats what is already
            there - "merge" copies file by file and deletes nothing,
            "replace" deletes the folder first (default: "merge")
        release_latest_alias: Also publish the installer and the zip as
            <project>-latest-setup.exe and <project>-latest.zip, on disk,
            server and r2 (default: False)
        release_keep: Number of versions kept in a disk release folder,
            the published one included. 0 keeps them all (default: 0)
        optimize: Optimize code (default: True)
        strip: Strip debug info (default: False)
        debug: Enable debug mode (default: False)
        optimize: Optimize code (compiler-specific, set via the compiler section)
        strip: Strip debug info (compiler-specific, set via the compiler section)
        compiler_options: Compiler-specific options dict, populated from the
            per-compiler section ([tool.ezcompiler.<pyinstaller|cx_freeze|nuitka>])
            that matches the selected compiler (default: {})
        tuf_enabled: Enable TUF secure release pipeline (default: False)
        tuf_repo_dir: Path to TUF repository directory
        tuf_keys_dir: Path to TUF keys directory
        tuf_expiration_days: Metadata lifetime in days, by TUF role
            (default: 365 for every role)
        tuf_expiration_warn_days: Warn when a role has fewer days left than
            this (default: 30)
        tuf_update_url_env: Environment variable that holds the root of the
            shared update folder on the client machines (default: "", the
            update URL is fixed at build time)
        tuf_update_url_path: Path from that root to the folder the update
            tree is published to, without the final "update"

    Example:
        >>> config = CompilerConfig(
        ...     version="1.0.0",
        ...     project_name="MyApp",
        ...     main_file="main.py",
        ...     include_files={"files": ["config.yaml"], "folders": ["lib"]},
        ...     output_folder=Path("dist")
        ... )
        >>> config_dict = config.to_dict()
    """

    # ////////////////////////////////////////////////
    # REQUIRED FIELDS
    # ////////////////////////////////////////////////

    version: str
    project_name: str
    main_file: str
    include_files: dict[str, list[str]]
    output_folder: Path

    # ////////////////////////////////////////////////
    # OPTIONAL FIELDS WITH DEFAULTS
    # ////////////////////////////////////////////////

    version_filename: str = "version_info.txt"
    project_description: str = ""
    company_name: str = ""
    author: str = ""
    icon: str = ""
    packages: list[str] = field(default_factory=list)
    includes: list[str] = field(default_factory=list)
    excludes: list[str] = field(default_factory=list)

    # ////////////////////////////////////////////////
    # COMPILATION OPTIONS
    # ////////////////////////////////////////////////

    console: bool = True
    compiler: str = ""  # "" (unset -> prompt), "Cx_Freeze", "PyInstaller", "Nuitka"
    # Executable name without extension; "" means project_name.
    exe_name: str = ""
    compile_timeout: float = DEFAULT_COMPILE_TIMEOUT_SECONDS

    # ////////////////////////////////////////////////
    # UPLOAD OPTIONS
    # ////////////////////////////////////////////////

    repo_destination: RepoDestination = "disk"
    release_destination: ReleaseDestination = "disk"
    repo_endpoint: str = ""
    release_endpoint: str = ""
    release_host: str = ""
    repo_public_url: str = ""
    disk_upload_mode: Literal["merge", "replace"] = "merge"
    release_latest_alias: bool = False
    release_keep: int = 0

    # ////////////////////////////////////////////////
    # ADVANCED OPTIONS
    # ////////////////////////////////////////////////

    optimize: bool = True
    strip: bool = False
    debug: bool = False

    # ////////////////////////////////////////////////
    # SECURE RELEASE OPTIONS (eztuf)
    # ////////////////////////////////////////////////

    tuf_enabled: bool = False
    tuf_repo_dir: Path | None = None
    tuf_keys_dir: Path | None = None
    # Per-role metadata lifetimes (days). Maps TUF role names
    # (root/targets/snapshot/timestamp) to expiration days. Missing
    # roles, or None → 365 days, so that metadata does not expire between two
    # releases. Shorter values need a scheduled `ezcompiler tuf refresh`.
    tuf_expiration_days: dict[str, int] | None = None
    # A release and `ezcompiler tuf status` warn about each role that has fewer
    # days left than this. 0 only reports expired roles.
    tuf_expiration_warn_days: int = 30
    # Install updates through eztuf's native GUI installer:
    # the generated client passes gui=True and the compilers embed the
    # Windows binary where eztuf looks for it inside the bundle.
    tuf_updater_gui: bool = False
    # GUI appearance: "light", "dark" or "system", and the accent colour
    # (#RRGGBB) of the progress bar and other highlighted elements.
    tuf_updater_gui_theme: str = "system"
    tuf_updater_gui_accent: str = "#6C63FF"
    # Accepted values: UPDATER_GUI_CHOICES.
    tuf_updater_gui_language: str = "system"
    tuf_updater_gui_layout: str = "classic"
    tuf_updater_gui_buttons: str = "rounded"
    tuf_updater_gui_background: str = "plain"
    # PNG or ICO file shown instead of the application's initial. The
    # compilers embed it next to the GUI binary.
    tuf_updater_gui_icon: str = ""
    # Update folder resolved on the client machine: the variable that holds
    # its root, then the path from there to the folder of repo_endpoint.
    tuf_update_url_env: str = ""
    tuf_update_url_path: str = ""

    # ////////////////////////////////////////////////
    # INSTALLER OPTIONS (Inno Setup)
    # ////////////////////////////////////////////////

    installer: InstallerConfig = field(default_factory=InstallerConfig)

    # ////////////////////////////////////////////////
    # COMPILER-SPECIFIC OPTIONS
    # ////////////////////////////////////////////////

    compiler_options: dict[str, Any] = field(default_factory=dict)

    # ////////////////////////////////////////////////
    # BUILD TARGETS (several executables in one bundle)
    # ////////////////////////////////////////////////

    # Ordered by declaration. Empty: a single executable built from
    # main_file, exactly as before targets existed.
    targets: dict[str, TargetConfig] = field(default_factory=dict)

    # ////////////////////////////////////////////////
    # INITIALIZATION AND VALIDATION
    # ////////////////////////////////////////////////

    def __post_init__(self) -> None:
        """
        Validate configuration after initialization.

        Called automatically after __init__ to validate all fields
        and ensure configuration is valid before use.

        Raises:
            ConfigurationError: If any validation fails
        """
        self._resolve_targets()
        self._validate_required_fields()
        self._validate_include_files()
        self._validate_paths()
        self._validate_compiler_option()
        self._validate_compile_timeout()
        self._validate_destinations()
        self._validate_release_folder()
        self._validate_installer_icon()
        self._validate_updater_gui()
        self._validate_update_url_env()

    def _resolve_targets(self) -> None:
        """
        Resolve every target: primary, executable name and console mode.

        The primary target gives ``main_file`` its value, so code that knows
        nothing about targets keeps reading the main entry point there.

        Raises:
            ConfigurationError: If the primary target is missing or not
                unique, two targets produce the same executable, a target's
                main file is missing, or ``main_file`` names another script
        """
        if not self.targets:
            return
        if not isinstance(self.targets, dict):
            raise ConfigurationError("targets must be a mapping of name -> target")

        primary_name = self._primary_target_name()
        resolved: dict[str, TargetConfig] = {}
        seen_exes: dict[str, str] = {}
        for target in self.targets.values():
            resolved[target.name] = self._resolve_target(
                target, target.name == primary_name, seen_exes
            )
        self.targets = resolved

        primary_main = resolved[primary_name].main_file
        if self.main_file and self.main_file != primary_main:
            raise ConfigurationError(
                f"main_file ({self.main_file}) differs from the primary target's "
                f"({primary_main}). With targets, declare main_file in each target."
            )
        self.main_file = primary_main

    def _primary_target_name(self) -> str:
        """Name of the primary target (implicit when there is only one).

        Raises:
            ConfigurationError: If several targets exist and not exactly one
                is primary
        """
        if len(self.targets) == 1:
            return next(iter(self.targets))
        primaries = [t.name for t in self.targets.values() if t.primary]
        if len(primaries) == 1:
            return primaries[0]
        if not primaries:
            raise ConfigurationError(
                f"Several targets ({', '.join(self.targets)}) and none is "
                "primary: set 'primary = true' on the main executable."
            )
        raise ConfigurationError(
            f"Only one target can be primary, got: {', '.join(primaries)}."
        )

    def _resolve_target(
        self, target: TargetConfig, is_primary: bool, seen_exes: dict[str, str]
    ) -> TargetConfig:
        """Fill in a target's executable name, primary flag and console mode.

        Args:
            target: Target as parsed
            is_primary: Whether it is the primary target
            seen_exes: Executable names already taken (lowercase -> target),
                updated in place

        Raises:
            ConfigurationError: If the executable name is taken or the main
                file is missing
        """
        default_exe = (
            self.project_name if is_primary else f"{self.project_name}-{target.name}"
        )
        exe_name = target.exe_name or default_exe
        # Windows file names are case-insensitive.
        key = exe_name.lower()
        if key in seen_exes:
            raise ConfigurationError(
                f"Targets '{seen_exes[key]}' and '{target.name}' both "
                f"produce '{exe_name}': set a distinct 'exe_name'."
            )
        seen_exes[key] = target.name
        if not Path(target.main_file).exists():
            raise ConfigurationError(
                f"Target '{target.name}': main file not found: {target.main_file}"
            )
        return copy.replace(
            target,
            exe_name=exe_name,
            primary=is_primary,
            console=self.console if target.console is None else target.console,
        )

    def _validate_updater_gui(self) -> None:
        """
        Validate the GUI installer appearance against what eztuf accepts.

        Checked even when ``tuf_updater_gui`` is off, so turning it on later
        cannot reveal a typo only on the end user's machine.

        Raises:
            ConfigurationError: If an option has a value eztuf refuses, or if
                the icon is not a PNG or ICO file, or is missing while the
                GUI installer is enabled
        """
        for name, choices in UPDATER_GUI_CHOICES.items():
            value = getattr(self, name)
            if value not in choices:
                raise ConfigurationError(
                    f"{name} must be one of: {', '.join(choices)} (got {value!r})"
                )
        accent = self.tuf_updater_gui_accent
        if not isinstance(accent, str) or not _UPDATER_GUI_ACCENT.fullmatch(accent):
            raise ConfigurationError(
                f"tuf_updater_gui_accent must be a #RRGGBB colour (got {accent!r})"
            )
        icon = self.tuf_updater_gui_icon
        if not icon:
            return
        if Path(icon).suffix.lower() not in _UPDATER_GUI_ICON_SUFFIXES:
            raise ConfigurationError(
                f"tuf_updater_gui_icon must be a .png or .ico file: {icon}"
            )
        # eztuf ignores a missing icon at runtime: only the build can tell.
        if self.tuf_updater_gui and not Path(icon).is_file():
            raise ConfigurationError(f"tuf_updater_gui_icon not found: {icon}")

    def _validate_update_url_env(self) -> None:
        """
        Validate the update folder resolved on the client machine.

        Raises:
            ConfigurationError: If the variable name or the path is invalid,
                or if the update tree is not published to a folder
        """
        env, path = self.tuf_update_url_env, self.tuf_update_url_path
        if not env:
            if path:
                raise ConfigurationError(
                    "tuf_update_url_path requires tuf_update_url_env"
                )
            return
        if not isinstance(env, str) or not _ENV_NAME_RE.fullmatch(env):
            raise ConfigurationError(
                "tuf_update_url_env must be the name of an environment "
                f"variable, without % or $ (got {env!r})"
            )
        # Windows rules also cover "/": both forms would drop the root.
        if not isinstance(path, str) or PureWindowsPath(path).anchor:
            raise ConfigurationError(
                f"tuf_update_url_path must be a relative path (got {path!r})"
            )
        if self.repo_destination != "disk":
            raise ConfigurationError(
                "tuf_update_url_env requires repo_destination = 'disk' "
                f"(got '{self.repo_destination}')"
            )

    def _validate_required_fields(self) -> None:
        """
        Validate required fields are not empty.

        Raises:
            ConfigurationError: If any required field is empty
        """
        if not self.version:
            raise ConfigurationError("Version cannot be empty")
        if not self.project_name:
            raise ConfigurationError("Project name cannot be empty")
        if not self.main_file:
            raise ConfigurationError("Main file cannot be empty")

    def _validate_include_files(self) -> None:
        """
        Validate and normalize include_files payload.

        Expected format:
            {"files": ["..."], "folders": ["..."]}

        Raises:
            ConfigurationError: If include_files structure is invalid
        """
        if not isinstance(self.include_files, dict):
            raise ConfigurationError("include_files must be a dictionary")

        files = self.include_files.get("files", [])
        folders = self.include_files.get("folders", [])

        if not isinstance(files, list):
            raise ConfigurationError("include_files['files'] must be a list")
        if not isinstance(folders, list):
            raise ConfigurationError("include_files['folders'] must be a list")

        if not all(isinstance(item, str) and item.strip() for item in files):
            raise ConfigurationError(
                "include_files['files'] must contain non-empty strings"
            )
        if not all(isinstance(item, str) and item.strip() for item in folders):
            raise ConfigurationError(
                "include_files['folders'] must contain non-empty strings"
            )

        # Normalize to canonical shape even when keys are missing.
        self.include_files = {
            "files": files,
            "folders": folders,
        }

    def _validate_paths(self) -> None:
        """
        Validate file and folder paths.

        Ensures main file exists and output folder is accessible.
        Converts output_folder and tuf dirs to Path if they are strings.

        Raises:
            ConfigurationError: If main file doesn't exist
        """
        if not Path(self.main_file).exists():
            raise ConfigurationError(f"Main file not found: {self.main_file}")

        if isinstance(self.output_folder, str):
            self.output_folder = Path(self.output_folder)

        if isinstance(self.tuf_repo_dir, str):
            self.tuf_repo_dir = Path(self.tuf_repo_dir)

        if isinstance(self.tuf_keys_dir, str):
            self.tuf_keys_dir = Path(self.tuf_keys_dir)

        self._validate_tuf_keys_location()
        self._validate_tuf_expiration_warning()

    def _validate_tuf_expiration_warning(self) -> None:
        """
        Validate the expiration warning threshold.

        Raises:
            ConfigurationError: If it is not a whole number of days, 0 or more
        """
        days = self.tuf_expiration_warn_days
        if isinstance(days, bool) or not isinstance(days, int) or days < 0:
            raise ConfigurationError(
                "tuf_expiration_warn_days must be a whole number of days, "
                f"0 or more (got {days!r})"
            )

    def _validate_tuf_keys_location(self) -> None:
        """
        Refuse a private keystore placed inside the published part of the tree.

        Only ``metadata/`` and ``targets/`` of the TUF repository are uploaded,
        so a ``tuf_keys_dir`` sitting under one of them would publish the
        private signing keys.

        Raises:
            ConfigurationError: If ``tuf_keys_dir`` resolves inside
                ``<tuf_repo_dir>/metadata`` or ``<tuf_repo_dir>/targets``.
        """
        if self.tuf_keys_dir is None:
            return

        repo_dir = self.tuf_repo_dir or (Path(self.output_folder) / "repo")
        keys = Path(self.tuf_keys_dir).expanduser().resolve()
        for public in TUF_PUBLIC_DIRS:
            forbidden = (Path(repo_dir).expanduser() / public).resolve()
            if keys == forbidden or forbidden in keys.parents:
                raise ConfigurationError(
                    f"Invalid tuf_keys_dir: {self.tuf_keys_dir} is under "
                    f"{forbidden}, which is published with the TUF tree — the "
                    "private signing keys would leave the machine. Move the "
                    "keystore outside metadata/ and targets/ (default "
                    "<tuf_repo_dir>/keystore)."
                )

    def _validate_compiler_option(self) -> None:
        """
        Validate compiler option.

        Ensures compiler is one of the supported options. An empty string
        means "unset" (resolved interactively at compile time) and is allowed.

        Raises:
            ConfigurationError: If compiler is not valid
        """
        valid_compilers = ["Cx_Freeze", "PyInstaller", "Nuitka"]
        if self.compiler and self.compiler not in valid_compilers:
            raise ConfigurationError(
                f"Invalid compiler: {self.compiler}. Must be one of {valid_compilers}"
            )

    def _validate_compile_timeout(self) -> None:
        """
        Validate the compiler deadline.

        Raises:
            ConfigurationError: If compile_timeout is not a number >= 0
        """
        value = self.compile_timeout
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ConfigurationError(
                "compile_timeout must be a number of seconds (0 disables it), "
                f"not {type(value).__name__}"
            )
        if value < 0 or math.isnan(value):
            raise ConfigurationError(
                f"compile_timeout must be >= 0 (0 disables it), got {value}"
            )

    def _validate_destinations(self) -> None:
        """
        Validate upload and publication destinations and their endpoints.

        The TUF repository may be uploaded to disk, server or r2. Release assets
        may also be published to github or gitlab. Server and r2 destinations
        require an endpoint; publication destinations may infer the repository.

        Raises:
            ConfigurationError: If a destination is not supported or endpoint is missing
        """
        valid_repo = ["disk", "server", "r2"]
        if self.repo_destination not in valid_repo:
            raise ConfigurationError(
                f"Invalid repo_destination: {self.repo_destination}. "
                f"Must be one of {valid_repo}"
            )

        valid_release = ["disk", "server", "r2", "github", "gitlab", "bitbucket"]
        if self.release_destination not in valid_release:
            raise ConfigurationError(
                f"Invalid release_destination: {self.release_destination}. "
                f"Must be one of {valid_release}"
            )

        if self.disk_upload_mode not in ("merge", "replace"):
            raise ConfigurationError(
                f"Invalid disk_upload_mode: {self.disk_upload_mode}. "
                "Must be one of ['merge', 'replace']"
            )

        if self.repo_destination != "disk" and not self.repo_endpoint:
            raise ConfigurationError(
                f"repo_endpoint is required when repo_destination='{self.repo_destination}'. "
                "For 'server': provide a URL. For 'r2': provide 'bucket/prefix'."
            )

        if self.release_destination in ("github", "bitbucket"):
            if self.release_endpoint and not _OWNER_REPO_RE.fullmatch(
                self.release_endpoint
            ):
                example = (
                    '"workspace/repo"'
                    if self.release_destination == "bitbucket"
                    else '"owner/repo"'
                )
                raise ConfigurationError(
                    f"Invalid release_endpoint for "
                    f"release_destination='{self.release_destination}': "
                    f"'{self.release_endpoint}'. Expected the "
                    f"{example} form (no URL, no protocol), or empty to "
                    "let the CLI infer the repository from the git remote."
                )
        elif self.release_destination == "gitlab":
            if self.release_endpoint:
                segments = self.release_endpoint.split("/")
                if not _GITLAB_PROJECT_PATH_RE.fullmatch(self.release_endpoint) or any(
                    seg in (".", "..") for seg in segments
                ):
                    raise ConfigurationError(
                        "Invalid release_endpoint for release_destination='gitlab': "
                        f"'{self.release_endpoint}'. Expected 'namespace/project' "
                        "or 'group/subgroup/.../project' (no URL, no protocol), "
                        "or empty to infer from the git remote."
                    )
        elif self.release_destination != "disk" and not self.release_endpoint:
            raise ConfigurationError(
                f"release_endpoint is required when release_destination='{self.release_destination}'. "
                "For 'server': provide a URL. For 'r2': provide 'bucket/prefix'."
            )

        if self.release_host:
            cleaned_host = self.release_host.strip()
            if (
                "://" in cleaned_host
                or "/" in cleaned_host
                or "@" in cleaned_host
                or not _RELEASE_HOST_RE.fullmatch(cleaned_host)
            ):
                raise ConfigurationError(
                    f"Invalid release_host '{self.release_host}'. "
                    "Provide a bare hostname (e.g. 'gitgud.io' or 'gitlab.example.com'), "
                    "without scheme, path, or credentials."
                )
            if self.release_destination not in ("gitlab", "disk"):
                raise ConfigurationError(
                    f"release_host does not apply to "
                    f"release_destination='{self.release_destination}'. "
                    "It is only used for self-hosted GitLab instances."
                )
            self.release_host = cleaned_host.lower()

        if (
            self.tuf_enabled
            and self.repo_destination != "disk"
            and not self.repo_public_url
        ):
            raise ConfigurationError(
                f"repo_public_url is required when tuf_enabled=True and "
                f"repo_destination='{self.repo_destination}'. "
                "Provide the public URL where the TUF repository is served "
                "(e.g. 'https://updates.myapp.com')."
            )

    def _validate_release_folder(self) -> None:
        """
        Validate the options of a release published as files.

        Raises:
            ConfigurationError: If a value is invalid, or if the release
                destination cannot apply it
        """
        if not isinstance(self.release_latest_alias, bool):
            raise ConfigurationError(
                "release_latest_alias must be true or false "
                f"(got {self.release_latest_alias!r})"
            )
        keep = self.release_keep
        if isinstance(keep, bool) or not isinstance(keep, int) or keep < 0:
            raise ConfigurationError(
                "release_keep must be a whole number of versions, "
                f"0 to keep them all (got {keep!r})"
            )
        if self.release_latest_alias and self.release_destination in (
            "github",
            "gitlab",
            "bitbucket",
        ):
            raise ConfigurationError(
                "release_latest_alias does not apply to "
                f"release_destination='{self.release_destination}'"
            )
        if keep and self.release_destination != "disk":
            raise ConfigurationError(
                "release_keep requires release_destination='disk' "
                f"(got '{self.release_destination}')"
            )

    def _validate_installer_icon(self) -> None:
        """
        Validate the icon format when the installer stage is enabled.

        Inno Setup requires a .ico file; other formats fail ISCC with an
        opaque exit 2. Compilers accept other icon formats, so this check
        only applies once the installer stage is enabled.

        Raises:
            ConfigurationError: If installer.enabled and icon is not a .ico file
        """
        if (
            self.installer.enabled
            and self.icon
            and Path(self.icon).suffix.lower() != ".ico"
        ):
            raise ConfigurationError(
                f"icon must be a .ico file when the installer is enabled: {self.icon}"
            )

    # ////////////////////////////////////////////////
    # PATH HELPER PROPERTIES
    # ////////////////////////////////////////////////

    @property
    def version_file(self) -> Path:
        """
        Get the full path to the version file.

        Returns:
            Path: Full path to version_info.txt in output folder
        """
        return self.output_folder / self.version_filename

    @property
    def zip_file_path(self) -> Path:
        """
        Get the path to the zip file.

        Uses the project name as the zip filename, placed next to the
        output folder (e.g., dist/MyApp.zip).

        Returns:
            Path: Path to the zip archive file
        """
        return self.output_folder.parent / f"{self.project_name}.zip"

    @property
    def executable_name(self) -> str:
        """Executable name without extension (``exe_name`` or project name)."""
        return self.exe_name or self.project_name

    # ////////////////////////////////////////////////
    # TARGET HELPERS
    # ////////////////////////////////////////////////

    @property
    def primary_target(self) -> TargetConfig | None:
        """The primary target, or None for a single-executable project."""
        return next((t for t in self.targets.values() if t.primary), None)

    @property
    def staging_root(self) -> Path:
        """Folder holding each target's own build before the merge."""
        return Path(self.output_folder).parent / STAGING_DIRNAME

    def target_version_filename(self, name: str) -> str:
        """Version resource file of one target (``version_info.<name>.txt``)."""
        path = Path(self.version_filename)
        return str(path.with_name(f"{path.stem}.{name}{path.suffix}"))

    def select_targets(self, names: list[str] | None) -> list[str]:
        """
        Validate a target selection and return it in declaration order.

        Args:
            names: Requested target names, or None/empty for all of them

        Returns:
            list[str]: Selected target names (all of them when ``names`` is empty)

        Raises:
            ConfigurationError: If the project has no targets or a name is unknown
        """
        if not names:
            return list(self.targets)
        if not self.targets:
            raise ConfigurationError(
                "This project declares no targets: [tool.ezcompiler.targets.<name>]."
            )
        unknown = [n for n in names if n not in self.targets]
        if unknown:
            raise ConfigurationError(
                f"Unknown target(s): {', '.join(unknown)}. "
                f"Declared: {', '.join(self.targets)}."
            )
        return [n for n in self.targets if n in names]

    def for_target(self, name: str, compiler: str | None = None) -> CompilerConfig:
        """
        Return the single-executable configuration of one target.

        The project values are the base; the target replaces its own keys
        and its compiler section is merged key by key over the project's.
        The result compiles into the target's staging folder, with its own
        version file, and holds no targets.

        Args:
            name: Target name
            compiler: Compiler whose section applies (default: ``compiler``)

        Returns:
            CompilerConfig: Configuration compiling that target alone

        Raises:
            KeyError: If ``name`` is not a declared target
        """
        target = self.targets[name]
        compiler = compiler or self.compiler
        section_key = COMPILER_SECTION_KEYS.get(compiler)
        section = (
            dict(target.compiler_sections.get(section_key, {})) if section_key else {}
        )
        optimize = section.pop("optimize", self.optimize)
        strip = section.pop("strip", self.strip)

        def _pick(value: list[str] | None, base: list[str]) -> list[str]:
            return list(base) if value is None else list(value)

        return copy.replace(
            self,
            main_file=target.main_file,
            exe_name=target.exe_name,
            console=bool(target.console),
            icon=self.icon if target.icon is None else target.icon,
            packages=_pick(target.packages, self.packages),
            includes=_pick(target.includes, self.includes),
            excludes=_pick(target.excludes, self.excludes),
            compiler=compiler,
            compiler_options={**self.compiler_options, **section},
            optimize=optimize,
            strip=strip,
            output_folder=self.staging_root / name,
            version_filename=self.target_version_filename(name),
            targets={},
        )

    # ////////////////////////////////////////////////
    # RELEASE HELPER PROPERTIES
    # ////////////////////////////////////////////////

    @property
    def resolved_repo_destination(self) -> str | None:
        """Resolved destination for the TUF tree."""
        return self.repo_endpoint or None

    @property
    def resolved_release_destination(self) -> str | None:
        """Resolved destination for the installer zip."""
        return self.release_endpoint or None

    # ////////////////////////////////////////////////
    # SERIALIZATION METHODS
    # ////////////////////////////////////////////////

    def to_dict(self) -> dict[str, Any]:
        """
        Convert configuration to dictionary.

        Creates a comprehensive dictionary representation of the
        configuration with nested structures for compilation, upload,
        and advanced settings. Compiler-specific options (optimize, strip
        and free-form compiler_options) are emitted under the per-compiler
        section key matching the selected compiler.

        Returns:
            dict[str, Any]: Configuration as nested dictionary

        Example:
            >>> config = CompilerConfig(...)
            >>> config_dict = config.to_dict()
            >>> print(config_dict["version"])
            '1.0.0'
        """
        result: dict[str, Any] = {
            "version": self.version,
            "project_name": self.project_name,
            "project_description": self.project_description,
            "company_name": self.company_name,
            "author": self.author,
            "main_file": self.main_file,
            "exe_name": self.exe_name,
            "icon": self.icon,
            "version_filename": self.version_filename,
            "output_folder": str(self.output_folder),
            "include_files": self.include_files,
            "packages": self.packages,
            "includes": self.includes,
            "excludes": self.excludes,
            "compilation": {
                "console": self.console,
                "compiler": self.compiler,
                "compile_timeout": self.compile_timeout,
            },
            "upload": {
                "repo_destination": self.repo_destination,
                "release_destination": self.release_destination,
                "repo_endpoint": self.repo_endpoint,
                "release_endpoint": self.release_endpoint,
                "release_host": self.release_host,
                "repo_public_url": self.repo_public_url,
                "disk_upload_mode": self.disk_upload_mode,
                "release_latest_alias": self.release_latest_alias,
                "release_keep": self.release_keep,
            },
            "advanced": {
                "debug": self.debug,
            },
            "release": {
                "tuf_enabled": self.tuf_enabled,
                "tuf_repo_dir": str(self.tuf_repo_dir) if self.tuf_repo_dir else None,
                "tuf_keys_dir": str(self.tuf_keys_dir) if self.tuf_keys_dir else None,
                "tuf_expiration_days": self.tuf_expiration_days,
                "tuf_expiration_warn_days": self.tuf_expiration_warn_days,
                "tuf_updater_gui": self.tuf_updater_gui,
                "tuf_updater_gui_theme": self.tuf_updater_gui_theme,
                "tuf_updater_gui_accent": self.tuf_updater_gui_accent,
                "tuf_updater_gui_language": self.tuf_updater_gui_language,
                "tuf_updater_gui_layout": self.tuf_updater_gui_layout,
                "tuf_updater_gui_buttons": self.tuf_updater_gui_buttons,
                "tuf_updater_gui_background": self.tuf_updater_gui_background,
                "tuf_updater_gui_icon": self.tuf_updater_gui_icon,
                "tuf_update_url_env": self.tuf_update_url_env,
                "tuf_update_url_path": self.tuf_update_url_path,
            },
            "installer": self.installer.to_dict(),
        }

        # Emit compiler-specific options under the per-compiler section key.
        section_key = COMPILER_SECTION_KEYS.get(self.compiler)
        if section_key:
            result[section_key] = {
                "optimize": self.optimize,
                "strip": self.strip,
                **self.compiler_options,
            }
        if not self.exe_name:
            del result["exe_name"]
        if self.targets:
            # main_file lives in each target: from_dict refuses both.
            del result["main_file"]
            result["targets"] = {
                name: target.to_dict() for name, target in self.targets.items()
            }
        return result

    @classmethod
    def _flatten_sections(cls, config: dict[str, Any]) -> None:
        """
        Flatten the nested config sections in place, strictly.

        Two silent behaviours are removed here: a key accepted in a section it
        does not belong to, and a key defined in two sections where the order
        of the merges decided the winner (``[advanced] debug=false`` used to
        beat ``[compilation] debug=true`` without a word).

        Args:
            config: Mutable config mapping; sections are popped and their keys
                promoted to the top level.

        Raises:
            ConfigurationError: If a key sits in the wrong section, or is
                defined both at the top level and in a section, or in two
                sections at once.
        """
        owner: dict[str, str] = {
            key: "the top level" for key in config if key not in SECTION_SCHEMA
        }
        for section, allowed in SECTION_SCHEMA.items():
            values = config.pop(section, {})
            if not values:
                continue
            if not isinstance(values, dict):
                raise ConfigurationError(
                    f"Section '{section}' must be a table, not a "
                    f"{type(values).__name__}."
                )
            for key, value in values.items():
                cls._check_section_key(key, section, allowed, owner)
                owner[key] = section
                config[key] = value

    @staticmethod
    def _check_section_key(
        key: str, section: str, allowed: frozenset[str], owner: dict[str, str]
    ) -> None:
        """Reject a removed key, a misplaced key or a key defined twice.

        Raises:
            ConfigurationError: If ``key`` cannot be accepted in ``section``.
        """
        if key in REMOVED_KEYS:
            raise ConfigurationError(REMOVED_KEYS[key])
        if key not in allowed:
            expected = next(
                (s for s, keys in SECTION_SCHEMA.items() if key in keys), None
            )
            hint = f" That key belongs to section '{expected}'." if expected else ""
            raise ConfigurationError(
                f"Invalid key '{key}' in section '{section}'.{hint}"
            )
        if key in owner:
            raise ConfigurationError(
                f"Key '{key}' defined twice: in '{owner[key]}' and "
                f"in '{section}'. Declare it only once — the merge "
                "order must not decide which value wins."
            )

    @classmethod
    def from_dict(cls, config_dict: dict[str, Any]) -> CompilerConfig:
        """
        Create configuration from dictionary.

        Flattens nested structures (compilation, upload, advanced)
        and creates a new CompilerConfig instance. Handles backward
        compatibility for 'version_file' key.

        Args:
            config_dict: Configuration dictionary with nested structures

        Returns:
            CompilerConfig: New configuration instance

        Raises:
            ConfigurationError: If required fields are missing or invalid

        Example:
            >>> config_dict = {
            ...     "version": "1.0.0",
            ...     "project_name": "MyApp",
            ...     "main_file": "main.py",
            ...     "include_files": {"files": [], "folders": []},
            ...     "output_folder": "dist"
            ... }
            >>> config = CompilerConfig.from_dict(config_dict)
        """
        config_copy = config_dict.copy()

        targets = cls._parse_targets(config_copy)

        # Pop per-compiler sections before flattening; only the one matching
        # the selected compiler is applied (the others may coexist as
        # ready-to-use alternatives and are ignored).
        per_compiler_sections = {
            key: config_copy.pop(key)
            for key in COMPILER_SECTION_KEYS.values()
            if key in config_copy
        }

        # 'compiler_options' (flat dict shared across compilers) has been
        # replaced by per-compiler sections.
        if "compiler_options" in config_copy:
            raise ConfigurationError(
                "'compiler_options' was removed. Use a per-compiler "
                "section: [tool.ezcompiler.pyinstaller], "
                "[tool.ezcompiler.cx_freeze] ou [tool.ezcompiler.nuitka]."
            )

        # 'optimize'/'strip' left 'advanced' for the per-compiler sections.
        advanced = config_copy.get("advanced", {})
        if "optimize" in advanced or "strip" in advanced:
            raise ConfigurationError(
                "'advanced.optimize' / 'advanced.strip' moved to the compiler "
                "section ([tool.ezcompiler.<pyinstaller|cx_freeze|nuitka>])."
            )

        # Legacy flat installer keys (pre-4.0.0) — same pattern as the
        # compiler_options / advanced.optimize removals.
        raise_on_legacy_installer_keys(config_copy)

        # Flatten the nested sections. Each key is checked against the schema
        # of its own section, and a key defined twice is an error instead of
        # being resolved silently by the order of the merges.
        cls._flatten_sections(config_copy)

        installer_section = config_copy.pop("installer", {})
        if isinstance(installer_section, InstallerConfig):
            config_copy["installer"] = installer_section
        else:
            config_copy["installer"] = InstallerConfig.from_dict(installer_section)

        # Select the per-compiler section matching the resolved compiler.
        # optimize/strip are promoted to top-level fields; the remaining keys
        # become the free-form compiler_options passed to the adapter.
        section_key = COMPILER_SECTION_KEYS.get(config_copy.get("compiler", ""))
        selected_section = (
            dict(per_compiler_sections.get(section_key, {})) if section_key else {}
        )
        if "optimize" in selected_section:
            config_copy["optimize"] = selected_section.pop("optimize")
        if "strip" in selected_section:
            config_copy["strip"] = selected_section.pop("strip")
        config_copy["compiler_options"] = selected_section

        # 'auto' was removed: no implicit default compiler any more.
        if config_copy.get("compiler") == "auto":
            raise ConfigurationError(
                "compiler='auto' was removed. State explicitly "
                "'Cx_Freeze', 'PyInstaller' or 'Nuitka', or leave the field "
                "empty to choose interactively at compile time."
            )

        # Migration errors for removed upload/release fields.
        for key, msg in REMOVED_KEYS.items():
            if key in config_copy:
                raise ConfigurationError(msg)

        # Handle backward compatibility
        if "version_file" in config_copy and "version_filename" not in config_copy:
            config_copy["version_filename"] = config_copy.pop("version_file")

        # Reject unknown keys with a clear error
        import dataclasses as _dc

        valid_fields = {f.name for f in _dc.fields(cls)}
        unknown = set(config_copy) - valid_fields
        if unknown:
            raise ConfigurationError(
                f"Unknown configuration key(s): {sorted(unknown)}. "
                "Check your config file for typos or removed keys."
            )

        config_copy["targets"] = targets
        return cls(**config_copy)

    @staticmethod
    def _parse_targets(config: dict[str, Any]) -> dict[str, TargetConfig]:
        """
        Pop and parse the ``targets`` table.

        Raises:
            ConfigurationError: If ``targets`` is not a non-empty table, a
                target is invalid, or ``main_file`` is also set at the root
        """
        raw = config.pop("targets", None)
        if raw is None:
            return {}
        if not isinstance(raw, dict) or not raw:
            raise ConfigurationError(
                "'targets' must be a table of named targets: "
                "[tool.ezcompiler.targets.<name>]."
            )
        if config.get("main_file"):
            raise ConfigurationError(
                "'main_file' and 'targets' are both set. With targets, move "
                "main_file into each target."
            )
        # The primary target provides it (see _resolve_targets).
        config["main_file"] = ""
        return {
            name: TargetConfig.from_dict(name, value) for name, value in raw.items()
        }
