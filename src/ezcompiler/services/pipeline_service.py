# ///////////////////////////////////////////////////////////////
# PIPELINE_SERVICE - Build pipeline orchestration helpers
# Project: ezcompiler
# ///////////////////////////////////////////////////////////////

"""
Pipeline service - Compilation, ZIP and upload orchestration.

This service extracts the compile->zip->upload workflow from interfaces
so the orchestration logic remains reusable and testable.
"""

from __future__ import annotations

# ///////////////////////////////////////////////////////////////
# IMPORTS
# ///////////////////////////////////////////////////////////////
# Standard library imports
import dataclasses as _dc
import hashlib
import json
import logging
import shutil
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, Literal, cast

# Local imports
from ..shared import CompilationResult, CompilerConfig
from ..shared._installer_config import InstallerConfig
from ..shared.exceptions import ReleaseError
from .compiler_service import CompilerService
from .installer_service import InstallerService
from .release_service import ReleaseService
from .tuf_service import TufService
from .uploader_service import UploaderService

# ///////////////////////////////////////////////////////////////
# CONSTANTS
# ///////////////////////////////////////////////////////////////

_logger = logging.getLogger(__name__)

# Frame fields: stay meaningful even in file mode (iss_path is provided).
_FRAME_FIELDS = frozenset({"enabled", "iss_path", "output_dir", "iscc_path"})

# Suffix of the sidecar recording which build produced the ZIP archive.
_ZIP_MANIFEST_SUFFIX = ".build.json"

_HASH_CHUNK_SIZE = 1024 * 1024

# ///////////////////////////////////////////////////////////////
# FUNCTIONS
# ///////////////////////////////////////////////////////////////


def _warn_ignored_options(installer: InstallerConfig) -> None:
    """Warn about typed fields left meaningless when ``iss_path`` is set.

    In file mode, ISCC compiles the user's own ``.iss`` file directly: every
    typed field besides the frame ones (``enabled``/``iss_path``/
    ``output_dir``/``iscc_path``) is silently ignored. Only fields the user
    actually set (differing from the dataclass default) are named, so an
    untouched default is not flagged as a false positive.
    """
    defaults = InstallerConfig()
    changed = [
        f.name
        for f in _dc.fields(installer)
        if f.name not in _FRAME_FIELDS
        and getattr(installer, f.name) != getattr(defaults, f.name)
    ]
    if changed:
        _logger.warning(
            "installer.iss_path is set: the following options are ignored "
            "because ISCC compiles that file directly instead of one "
            "generated from config: %s. Run `generate iss --force` to "
            "regenerate the script from config and pick them up.",
            ", ".join(sorted(changed)),
        )


# ///////////////////////////////////////////////////////////////
# CLASSES
# ///////////////////////////////////////////////////////////////


class PipelineService:
    """Service that coordinates compile, zip and upload stages."""

    def __init__(
        self,
        compiler_service_factory: (
            Callable[[CompilerConfig], CompilerService] | None
        ) = None,
    ) -> None:
        """Initialise the pipeline service.

        Args:
            compiler_service_factory: Optional factory to create a CompilerService
                from a CompilerConfig. Defaults to ``CompilerService`` constructor.
                Inject a custom factory in tests to avoid triggering real compilation.
        """
        self._compiler_service_factory: Callable[[CompilerConfig], CompilerService] = (
            compiler_service_factory or CompilerService
        )

    def compile_project(
        self,
        config: CompilerConfig,
        console: bool = True,
        compiler: str | None = None,
        targets: list[str] | None = None,
    ) -> tuple[CompilerService, CompilationResult]:
        """Compile a project and return service + result.

        ``targets`` selects the targets to build in a multi-executable
        project (None: all of them).
        """
        compiler_service = self._compiler_service_factory(config)
        compiler_name = cast(
            Literal["Cx_Freeze", "PyInstaller", "Nuitka"] | None, compiler
        )
        if targets:
            compilation_result = compiler_service.compile(
                console=console, compiler=compiler_name, targets=targets
            )
        else:
            compilation_result = compiler_service.compile(
                console=console, compiler=compiler_name
            )
        return compiler_service, compilation_result

    def reuse_build(
        self,
        config: CompilerConfig,
        compiler: str | None = None,
    ) -> tuple[CompilerService, CompilationResult]:
        """Reuse an existing build (skip compilation) and return service + result."""
        compiler_service = self._compiler_service_factory(config)
        compilation_result = compiler_service.use_existing_build(
            compiler=cast(
                Literal["Cx_Freeze", "PyInstaller", "Nuitka"] | None,
                compiler,
            ),
        )
        return compiler_service, compilation_result

    def zip_artifact(
        self,
        config: CompilerConfig,
        compiler_service: CompilerService,
        compilation_result: CompilationResult | None,
        progress_callback: Callable[[str, int], None] | None = None,
    ) -> bool:
        """Create ZIP artifact when required and return True when created."""
        zip_needed = compilation_result.zip_needed if compilation_result else True
        if not zip_needed:
            return False

        compiler_service._zip_artifact(
            output_path=str(config.zip_file_path),
            progress_callback=progress_callback,
        )
        PipelineService.record_zip_identity(config)
        return True

    @staticmethod
    def build_stages(
        config: CompilerConfig,
        should_zip: bool = False,
        should_upload: bool = False,
        should_release: bool = False,
        should_installer: bool = False,
        should_build: bool = True,
    ) -> list[dict[str, Any]]:
        """
        Build the stage list for dynamic_layered_progress.

        Args:
            config: Compiler configuration (used for display labels)
            should_zip: Whether a ZIP stage should be included
            should_upload: Whether an upload stage should be included
            should_release: Whether a TUF release stage should be included
            should_installer: Whether an installer stage should be included
            should_build: Whether version + compile stages run; when False a
                single "reuse existing build" stage replaces them

        Returns:
            list[dict]: Stage configuration list ready for dynamic_layered_progress
        """
        stages: list[dict[str, Any]] = [
            {
                "name": "main",
                "type": "main",
                "description": f"Building {config.project_name} v{config.version}",
            },
        ]
        if should_build:
            stages += [
                {
                    "name": "version",
                    "type": "spinner",
                    "description": "Generating version file",
                },
                {
                    "name": "compile",
                    "type": "spinner",
                    "description": f"Compiling with {config.compiler}",
                },
            ]
        else:
            stages.append(
                {
                    "name": "compile",
                    "type": "spinner",
                    "description": f"Reusing existing build in {config.output_folder}",
                }
            )
        if should_zip:
            stages.append(
                {
                    "name": "zip",
                    "type": "progress",
                    "description": "Creating ZIP archive",
                    "total": 100,
                }
            )
        if should_installer:
            stages.append(
                {
                    "name": "installer",
                    "type": "spinner",
                    "description": "Building installer",
                }
            )
        if should_release:
            stages.append(
                {
                    "name": "release",
                    "type": "spinner",
                    "description": "Building TUF release",
                }
            )
        if should_upload:
            stages.append(
                {
                    "name": "upload",
                    "type": "spinner",
                    "description": "Uploading artifacts",
                }
            )
        return stages

    def upload_artifact(
        self,
        config: CompilerConfig,
        structure: str,
        destination: str,
        compilation_result: CompilationResult | None,
        upload_config: dict[str, Any] | None = None,
    ) -> None:
        """Upload project artifact to a destination."""
        zip_needed = compilation_result.zip_needed if compilation_result else True
        source_file = (
            str(config.zip_file_path) if zip_needed else str(config.output_folder)
        )

        UploaderService.upload(
            source_path=Path(source_file),
            upload_type=cast(Literal["disk", "server"], structure),
            destination=destination,
            upload_config=upload_config,
        )

    @staticmethod
    def resolve_publishable_assets(
        config: CompilerConfig,
    ) -> tuple[Path | None, Path | None]:
        """Resolve the publishable artifacts, with the same contract everywhere.

        Both publication paths (platform and files) rely on this resolution:
        an enabled but missing installer fails whatever the destination,
        instead of being published silently to disk/server/r2.

        Args:
            config: Configuration (supplies installer, zip_file_path, paths).

        Returns:
            tuple: ``(installer, zip)``, each element being ``None`` when it
                is not expected (installer disabled) or absent (single-file
                compilation without a zip).

        Raises:
            ReleaseError: If the enabled installer is missing, if the ZIP was
                not produced by the build of this version (see
                ``zip_artifact``), or if no publishable artifact exists.
        """
        installer_exe = PipelineService._installer_exe_path(config)
        if installer_exe is not None and not installer_exe.is_file():
            # Installer enabled but missing: failed installer build or a
            # misaligned version. Publishing without it would be an
            # incomplete release, irreversible on the platform side.
            raise ReleaseError(
                f"Installer not found: {installer_exe} "
                "(installer.enabled = true). "
                "Run the build pipeline again before publishing."
            )
        if installer_exe is not None:
            PipelineService._check_installer_identity(config, installer_exe)

        zip_path = Path(config.zip_file_path)
        zip_asset = zip_path if zip_path.is_file() else None
        if zip_asset is not None:
            # The ZIP name carries no version: without the identity recorded
            # at build time, an archive left by an earlier build would be
            # published under the current version.
            PipelineService._check_zip_identity(config, zip_asset)

        if installer_exe is None and zip_asset is None:
            raise ReleaseError(
                "No publishable artifact in "
                f"{config.output_folder.parent}. "
                "Run `ezcompiler compile` first."
            )
        return installer_exe, zip_asset

    @staticmethod
    def assemble_release_dir(config: CompilerConfig) -> Path:
        """Assemble the release directory holding the zip and the installer.

        Layout (cleaned on every run)::

            release/
            ├── <App>.zip                     (if the file exists)
            └── <App>-<version>-setup.exe      (if installer.enabled=True)

        With ``release_latest_alias``, each file is also copied under a fixed
        name: ``<App>-latest.zip`` and ``<App>-latest-setup.exe``.

        The TUF tree (metadata/ + targets/) stays in tuf_repo_dir and is
        pushed straight to the update backend by upload().

        Artifact resolution is shared by both publication paths (see
        ``resolve_publishable_assets``): an enabled but missing installer
        fails here too.

        Args:
            config: Configuration (supplies output_folder and zip_file_path).

        Returns:
            Path: The assembled ``release/`` directory.
        """
        installer_exe, zip_path = PipelineService.resolve_publishable_assets(config)

        release_dir = config.output_folder.parent / "release"
        if release_dir.exists():
            shutil.rmtree(release_dir)
        release_dir.mkdir(parents=True)

        if zip_path is not None:
            shutil.copy2(zip_path, release_dir / zip_path.name)
        if installer_exe is not None:
            shutil.copy2(installer_exe, release_dir / installer_exe.name)

        if config.release_latest_alias:
            latest = f"{config.project_name}-latest"
            if zip_path is not None:
                shutil.copy2(zip_path, release_dir / f"{latest}.zip")
            if installer_exe is not None:
                shutil.copy2(installer_exe, release_dir / f"{latest}-setup.exe")

        return release_dir

    @staticmethod
    def stage_versioned_assets(config: CompilerConfig) -> list[Path]:
        """Resolve the publishable artifacts and version the zip name.

        ``config.zip_file_path`` is ``dist/<Project>.zip`` — without a version.
        Publishing that name as is would produce assets indistinguishable
        between two releases, so the zip is copied to
        ``<Project>-<version>.zip``. The copy is idempotent: running the
        method again changes nothing.

        A project without an installer (``installer.enabled = False``) is a
        legitimate case: the list then holds the zip alone. An enabled but
        missing installer, however, is an error. The zip stays optional: a
        single-file compilation does not produce one.

        Versioned copies accumulate in ``dist/`` (one per version); they are
        never cleaned up automatically.

        Args:
            config: Configuration (supplies project_name, version, paths).

        Returns:
            list[Path]: The existing assets — installer first, then zip.

        Raises:
            ReleaseError: If the enabled installer is missing, or if no
                publishable artifact exists.
        """
        installer_exe, zip_path = PipelineService.resolve_publishable_assets(config)

        assets: list[Path] = []
        if installer_exe is not None:
            assets.append(installer_exe)
        if zip_path is not None:
            versioned = zip_path.with_name(
                f"{config.project_name}-{config.version}{zip_path.suffix}"
            )
            if versioned != zip_path:
                shutil.copy2(zip_path, versioned)
            assets.append(versioned)

        return assets

    @staticmethod
    def zip_manifest_path(config: CompilerConfig) -> Path:
        """Sidecar recording which build produced ``config.zip_file_path``."""
        zip_path = Path(config.zip_file_path)
        return zip_path.with_name(zip_path.name + _ZIP_MANIFEST_SUFFIX)

    @staticmethod
    def record_zip_identity(config: CompilerConfig) -> None:
        """Record the project, version and digest of the ZIP just built."""
        identity = {
            "project_name": config.project_name,
            "version": config.version,
            "sha256": PipelineService._sha256(Path(config.zip_file_path)),
        }
        PipelineService.zip_manifest_path(config).write_text(
            json.dumps(identity, indent=2) + "\n", encoding="utf-8"
        )

    @staticmethod
    def _check_zip_identity(config: CompilerConfig, zip_path: Path) -> None:
        """Refuse a ZIP that the build of this project version did not produce.

        Raises:
            ReleaseError: If the identity sidecar is missing or unreadable, or
                if it names another project or version, or another archive.
        """
        manifest = PipelineService.zip_manifest_path(config)
        remedy = (
            "Rebuild it with `ezcompiler compile`, or delete it if this build "
            "produces no ZIP."
        )
        try:
            identity = json.loads(manifest.read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            raise ReleaseError(
                f"ZIP archive {zip_path} has no readable build record "
                f"({manifest.name}): it cannot be tied to version "
                f"{config.version}. {remedy}"
            ) from e

        expected = {"project_name": config.project_name, "version": config.version}
        recorded = {
            key: identity.get(key) if isinstance(identity, dict) else None
            for key in expected
        }
        if recorded != expected:
            raise ReleaseError(
                f"ZIP archive {zip_path} was built for "
                f"{recorded['project_name']} {recorded['version']}, not "
                f"{config.project_name} {config.version}. {remedy}"
            )
        if identity.get("sha256") != PipelineService._sha256(zip_path):
            raise ReleaseError(
                f"ZIP archive {zip_path} changed after the build of version "
                f"{config.version}. {remedy}"
            )

    @staticmethod
    def installer_manifest_path(installer_path: Path) -> Path:
        """Sidecar recording which build produced ``installer_path``."""
        return installer_path.with_name(installer_path.name + _ZIP_MANIFEST_SUFFIX)

    @staticmethod
    def record_installer_identity(config: CompilerConfig, installer_path: Path) -> None:
        """Record the project, version and SHA-256 digest of a built installer."""
        identity = {
            "project_name": config.project_name,
            "version": config.version,
            "sha256": PipelineService._sha256(installer_path),
        }
        PipelineService.installer_manifest_path(installer_path).write_text(
            json.dumps(identity, indent=2) + "\n", encoding="utf-8"
        )

    @staticmethod
    def _check_installer_identity(config: CompilerConfig, installer_path: Path) -> None:
        """Verify the installer SHA-256 sidecar when present.

        Unlike the unversioned ZIP, the installer filename already carries the
        version; when ezcompiler built it and wrote a sidecar, we reject any
        post-build modification or mismatch.
        """
        manifest = PipelineService.installer_manifest_path(installer_path)
        if not manifest.exists():
            return
        remedy = "Rebuild the installer with `ezcompiler compile` before publishing."
        try:
            identity = json.loads(manifest.read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            raise ReleaseError(
                f"Installer {installer_path} has an unreadable build record "
                f"({manifest.name}). {remedy}"
            ) from e
        expected = {"project_name": config.project_name, "version": config.version}
        recorded = {
            key: identity.get(key) if isinstance(identity, dict) else None
            for key in expected
        }
        if recorded != expected:
            raise ReleaseError(
                f"Installer {installer_path} was built for "
                f"{recorded['project_name']} {recorded['version']}, not "
                f"{config.project_name} {config.version}. {remedy}"
            )
        if identity.get("sha256") != PipelineService._sha256(installer_path):
            raise ReleaseError(
                f"Installer {installer_path} changed after the build of version "
                f"{config.version}. {remedy}"
            )

    @staticmethod
    def compute_asset_digests(assets: Sequence[Path]) -> dict[str, str]:
        """Compute hex SHA-256 digests for all staged release assets."""
        digests: dict[str, str] = {}
        for asset in assets:
            if not asset.is_file():
                raise ReleaseError(
                    f"Release asset not found: {asset}. Run `ezcompiler compile` first."
                )
            digests[asset.name] = PipelineService._sha256(asset)
        return digests

    @staticmethod
    def verify_asset_digests(
        assets: Sequence[Path], expected_digests: Mapping[str, str]
    ) -> None:
        """Re-verify SHA-256 digests immediately before upload (anti-TOCTOU).

        Raises:
            ReleaseError: If any asset vanished, changed on disk, or does not
                match the set of digests computed during preflight.
        """
        current_names = {asset.name for asset in assets}
        expected_names = set(expected_digests.keys())
        if current_names != expected_names:
            raise ReleaseError(
                "Release asset set changed between preflight and publication. "
                "Publication aborted; run preflight again."
            )
        for asset in assets:
            if not asset.is_file():
                raise ReleaseError(
                    f"Release asset disappeared before upload: {asset}. "
                    "Publication aborted."
                )
            actual = PipelineService._sha256(asset)
            if actual != expected_digests[asset.name]:
                raise ReleaseError(
                    f"Release asset '{asset.name}' changed on disk between "
                    "preflight and publication (SHA-256 mismatch). "
                    "Publication aborted."
                )

    @staticmethod
    def _sha256(path: Path) -> str:
        """Hex SHA-256 digest of a file, read in chunks."""
        digest = hashlib.sha256()
        with path.open("rb") as handle:
            while chunk := handle.read(_HASH_CHUNK_SIZE):
                digest.update(chunk)
        return digest.hexdigest()

    @staticmethod
    def _installer_exe_path(config: CompilerConfig) -> Path | None:
        """Expected installer path, or None when the installer is disabled."""
        if not config.installer.enabled:
            return None
        installer_dir = config.installer.output_dir or (
            config.output_folder.parent / "installer"
        )
        return installer_dir / f"{config.project_name}-{config.version}-setup.exe"

    @staticmethod
    def release_artifact(
        config: CompilerConfig,
        compilation_result: CompilationResult | None,  # noqa: ARG004
        *,
        required: bool = False,
    ) -> Path:
        """Build the local TUF repo from output_folder. Never publishes."""
        repo_dir = TufService.repo_dir(config)
        keys_dir = TufService.keys_dir(config)
        return ReleaseService.release_and_publish(
            bundle_dir=config.output_folder,
            app_name=config.project_name,
            version=config.version,
            repo_dir=repo_dir,
            publish=False,
            releaser_config={
                "keys_dir": keys_dir,
                "expiration_days": config.tuf_expiration_days,
            },
            required=required,
        )

    @staticmethod
    def build_installer(
        config: CompilerConfig,
        compilation_result: CompilationResult | None,  # noqa: ARG004
    ) -> Path | None:
        """Build the Inno Setup installer when installer.enabled=True."""
        if not config.installer.enabled:
            return None

        output_dir = config.installer.output_dir or (
            config.output_folder.parent / "installer"
        )

        if config.installer.iss_path is not None:
            _warn_ignored_options(config.installer)

        built = InstallerService.build_installer(
            bundle_dir=config.output_folder,
            app_name=config.project_name,
            version=config.version,
            output_dir=output_dir,
            installer_config=config.installer,
            company_name=config.company_name,
            icon=config.icon,
            main_file=config.main_file,
            **InstallerService.target_layout(config),
        )
        if built is not None and built.is_file():
            PipelineService.record_installer_identity(config, built)
        return built
