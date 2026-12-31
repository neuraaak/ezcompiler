# ///////////////////////////////////////////////////////////////
# UPDATER_SERVICE - Update client generation service
# Project: ezcompiler
# ///////////////////////////////////////////////////////////////

"""
Updater service - Generates auto-update client files for compiled apps.

Produces update.py, settings.py, and copies root.json from the local
TUF repository. Files are meant to be embedded in the compiled bundle
via include_files.
"""

from __future__ import annotations

import shutil
from pathlib import Path

from ..shared import CompilerConfig
from ..shared._constants import UPDATE_SUBDIR
from ..shared.exceptions import UpdaterConfigError, UpdaterGenerationError
from ..utils import expand_env_vars, references_env_vars
from ..utils._compiler_utils import UPDATER_GUI_BUNDLE_DIR

_TEMPLATES_DIR = Path(__file__).parent.parent / "assets" / "templates" / "updater"
_ROOT_JSON = "root.json"


class UpdaterService:
    """Service that generates the eztuf client update files."""

    @staticmethod
    def generate(config: CompilerConfig, output_dir: Path) -> list[Path]:
        """Generate update.py, settings.py, and copy root.json.

        Args:
            config: Compiler configuration (must have tuf_enabled=True).
            output_dir: Directory where files are written (created if absent).

        Returns:
            List of generated file paths [settings.py, update.py, root.json].

        Raises:
            UpdaterConfigError: If config is invalid (tuf_enabled=False,
                root.json absent, repo_public_url missing for non-disk,
                environment variable in repo_endpoint without
                tuf_update_url_env).
            UpdaterGenerationError: If writing files fails.
        """
        UpdaterService._validate(config)
        update_url = UpdaterService._update_url_code(config)

        try:
            output_dir.mkdir(parents=True, exist_ok=True)
            return [
                UpdaterService._render_template(
                    "settings", config, update_url, output_dir
                ),
                UpdaterService._render_template(
                    "update", config, update_url, output_dir
                ),
                UpdaterService._copy_root_json(config, output_dir),
            ]
        except (UpdaterConfigError, UpdaterGenerationError):
            raise
        except Exception as exc:
            raise UpdaterGenerationError(
                f"Failed to generate updater files in {output_dir}: {exc}"
            ) from exc

    @staticmethod
    def _validate(config: CompilerConfig) -> None:
        if not config.tuf_enabled:
            raise UpdaterConfigError(
                "tuf_enabled must be True to generate updater files. "
                "Set tuf_enabled=True in your config."
            )
        if config.tuf_repo_dir is None:
            raise UpdaterConfigError("tuf_repo_dir is required to locate root.json.")
        root_json = config.tuf_repo_dir / "metadata" / _ROOT_JSON
        if not root_json.exists():
            raise UpdaterConfigError(
                f"root.json not found at {root_json}. "
                "Run 'ezcompiler tuf init' first to initialise the TUF repository."
            )

    @staticmethod
    def _update_url_code(config: CompilerConfig) -> str:
        """Python code of settings.py that assigns ``UPDATE_URL``.

        Raises:
            UpdaterConfigError: If the URL depends on the build machine.
        """
        env = config.tuf_update_url_env
        if not env:
            return f'UPDATE_URL = "{UpdaterService._resolve_update_url(config)}"'
        parts = config.tuf_update_url_path.replace("\\", "/").split("/")
        args = ", ".join(repr(p) for p in (*filter(None, parts), UPDATE_SUBDIR))
        return (
            f"# Folder of the update repository, from {env} on each machine. The\n"
            "# URL is empty, and no update check runs, when it is not set.\n"
            f'_UPDATE_ROOT = Path(os.environ.get("{env}", ""))\n'
            "UPDATE_URL = (\n"
            f"    _UPDATE_ROOT.joinpath({args}).as_uri()\n"
            "    if _UPDATE_ROOT.is_absolute()\n"
            '    else ""\n'
            ")"
        )

    @staticmethod
    def _resolve_update_url(config: CompilerConfig) -> str:
        # The client URL must mirror where UploaderService writes the TUF
        # tree: disk/server place it under the UPDATE_SUBDIR subdir, while r2
        # uploads straight to the bucket prefix. Sharing the constant keeps
        # both sides in sync.
        if config.repo_destination == "disk":
            if references_env_vars(config.repo_endpoint):
                raise UpdaterConfigError(
                    f"repo_endpoint '{config.repo_endpoint}' uses an environment "
                    "variable, whose value differs on the client machines. Set "
                    "release.tuf_update_url_env (and tuf_update_url_path) so "
                    "that the client resolves its update folder at runtime."
                )
            # No variable left: only "$$" and "%%" are replaced here.
            endpoint = (
                expand_env_vars(config.repo_endpoint).rstrip("/").replace("\\", "/")
            )
            if not endpoint.startswith("/"):
                endpoint = f"/{endpoint}"
            return f"file://{endpoint}/{UPDATE_SUBDIR}"
        if config.repo_destination == "r2":
            return config.repo_public_url.rstrip("/")
        # server
        return config.repo_public_url.rstrip("/") + f"/{UPDATE_SUBDIR}"

    @staticmethod
    def _render_template(
        name: str,
        config: CompilerConfig,
        update_url: str,
        output_dir: Path,
    ) -> Path:
        tmpl_path = _TEMPLATES_DIR / f"{name}.py.template"
        try:
            content = tmpl_path.read_text(encoding="utf-8")
        except OSError as exc:
            raise UpdaterGenerationError(
                f"Cannot read template {tmpl_path}: {exc}"
            ) from exc

        content = content.replace("#APP_NAME#", config.project_name)
        content = content.replace("#VERSION#", config.version)
        content = content.replace("#UPDATE_URL_CODE#", update_url)
        content = content.replace("#UPDATER_GUI#", str(config.tuf_updater_gui))
        content = content.replace("#GUI_THEME#", config.tuf_updater_gui_theme)
        content = content.replace("#GUI_ACCENT#", config.tuf_updater_gui_accent)
        content = content.replace("#GUI_LANGUAGE#", config.tuf_updater_gui_language)
        content = content.replace("#GUI_LAYOUT#", config.tuf_updater_gui_layout)
        content = content.replace("#GUI_BUTTONS#", config.tuf_updater_gui_buttons)
        content = content.replace("#GUI_BACKGROUND#", config.tuf_updater_gui_background)
        icon = Path(config.tuf_updater_gui_icon).name
        content = content.replace(
            "#GUI_ICON#", repr(f"{UPDATER_GUI_BUNDLE_DIR}/{icon}" if icon else "")
        )

        dest = output_dir / f"{name}.py"
        try:
            dest.write_text(content, encoding="utf-8")
        except OSError as exc:
            raise UpdaterGenerationError(f"Cannot write {dest}: {exc}") from exc
        return dest

    @staticmethod
    def _copy_root_json(config: CompilerConfig, output_dir: Path) -> Path:
        if config.tuf_repo_dir is None:
            # Guaranteed by _validate; an assert would vanish under
            # python -O and the clear error would become an opaque TypeError.
            raise UpdaterConfigError(
                "tuf_repo_dir is required to copy root.json into the updater."
            )
        src = config.tuf_repo_dir / "metadata" / _ROOT_JSON
        dst = output_dir / _ROOT_JSON
        try:
            shutil.copy2(src, dst)
        except OSError as exc:
            raise UpdaterGenerationError(
                f"Cannot copy root.json from {src} to {dst}: {exc}"
            ) from exc
        return dst
