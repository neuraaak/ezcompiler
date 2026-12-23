# ///////////////////////////////////////////////////////////////
# EZTUF_RELEASER - eztuf (TUF) secure-release adapter
# Project: ezcompiler
# ///////////////////////////////////////////////////////////////

"""
eztuf releaser - Adapter packaging a compiled bundle into a signed TUF
repository via the optional ``eztuf`` dependency.

``eztuf`` is imported lazily inside each operation so importing this module
never requires the optional extra. This adapter only builds/signs the LOCAL
repository tree; publishing it to a remote target is delegated to the existing
uploaders by ``ReleaseService``.

Targets eztuf 1.x (the tufup fork ported to python-tuf 7). eztuf keeps
tufup's on-disk layout, so repositories built by ezcompiler 4.x stay valid;
only their key files and ``.tufup-repo-config`` need a one-time
``ezcompiler tuf migrate-keys``.
"""

from __future__ import annotations

# ///////////////////////////////////////////////////////////////
# IMPORTS
# ///////////////////////////////////////////////////////////////
import getpass
import importlib
import json
import shutil
from pathlib import Path
from typing import Any

from ..shared import DEFAULT_TUF_EXPIRATION_DAYS
from ..shared.exceptions import ReleaseError, SigningKeyError
from .base_releaser import BaseReleaser

# ///////////////////////////////////////////////////////////////
# CONSTANTS
# ///////////////////////////////////////////////////////////////

# Root metadata, relative to the repository directory: its presence marks a
# fully initialized TUF tree.
_ROOT_METADATA = Path("metadata") / "root.json"

# Settings tufup wrote in the repository config and eztuf refuses.
_TUFUP_ONLY_SETTINGS = ("binary_diff",)

_EZTUF_MISSING = "eztuf is not installed; install ezcompiler[eztuf]"
_TUF_INIT_HINT = "Run `ezcompiler tuf init` first."

# ///////////////////////////////////////////////////////////////
# FUNCTIONS
# ///////////////////////////////////////////////////////////////


def _require_keys_dir(keys_dir: Path, hint: str) -> None:
    """Raise SigningKeyError when the private keys directory is missing."""
    if not keys_dir.is_dir():
        raise SigningKeyError(f"Signing keys directory not found: {keys_dir}. {hint}")


def _require_initialized_repo(repo_dir: Path, hint: str) -> None:
    """Raise ReleaseError when the TUF metadata tree is missing."""
    root_metadata = repo_dir / _ROOT_METADATA
    if not root_metadata.exists():
        raise ReleaseError(
            f"TUF repository not initialized at {repo_dir} "
            f"(missing {root_metadata}). {hint}"
        )


def _require_eztuf_keys(keys_dir: Path) -> None:
    """Raise SigningKeyError when the keystore still holds tufup key files.

    tufup wrote public keys in the legacy securesystemslib JSON format,
    without a ``keyid`` field; eztuf stores the key ID and cannot read the old
    files (it fails with a bare ``KeyError: 'keyid'``). Detecting them here
    turns that into an actionable message.
    """
    for public_key in sorted(keys_dir.glob("*.pub")):
        try:
            key_dict = json.loads(public_key.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(key_dict, dict) and "keyid" not in key_dict:
            raise SigningKeyError(
                f"Key files in {keys_dir} use the tufup format, which eztuf "
                "cannot read. Convert them once with `ezcompiler tuf "
                "migrate-keys <old_keys_dir> <new_keys_dir>`, then point "
                "`release.tuf_keys_dir` at the new directory."
            )


def _prompt_password(path: Path) -> str:
    """Read a key password without storing it in the project configuration."""
    return getpass.getpass(f"Password for {path.name}: ")


def _signing_password(path: Path) -> str | None:
    """Only encrypted PKCS#8 keys need a password for signing."""
    if path.read_bytes().startswith(b"-----BEGIN ENCRYPTED PRIVATE KEY-----"):
        return _prompt_password(path)
    return None


def _import_eztuf_module(name: str) -> Any:
    """Import an ``eztuf`` module lazily, as eztuf is an optional extra."""
    try:
        return importlib.import_module(name)
    except ImportError as exc:
        raise ReleaseError(_EZTUF_MISSING) from exc


def _import_eztuf_repo() -> Any:
    """Import ``eztuf.repo`` lazily."""
    return _import_eztuf_module("eztuf.repo")


# ///////////////////////////////////////////////////////////////
# CLASSES
# ///////////////////////////////////////////////////////////////


class EztufReleaser(BaseReleaser):
    """Releaser backed by the ``eztuf`` TUF framework."""

    # ////////////////////////////////////////////////
    # RELEASE
    # ////////////////////////////////////////////////

    def release(
        self,
        bundle_dir: Path,
        app_name: str,
        version: str,
        repo_dir: Path,
        *,
        patch: bool = True,
        required: bool = False,
    ) -> Path:
        """Build and sign the local TUF repository for the bundle."""
        self._validate_bundle_dir(bundle_dir)

        keys_dir = Path(self._config.get("keys_dir", repo_dir / "keystore"))
        _require_keys_dir(
            keys_dir,
            "Initialize keys first (admin operation, never part of automated build).",
        )
        _require_eztuf_keys(keys_dir)

        _require_initialized_repo(
            repo_dir,
            "Run key/repo initialization first (e.g. `ezcompiler tuf init`).",
        )

        eztuf_repo = _import_eztuf_repo()

        try:
            repository = self._open_repository(eztuf_repo, app_name, repo_dir, keys_dir)
            # Reject duplicate versions before eztuf silently reuses the archive.
            archive_path = repository.targets_dir / _import_eztuf_module(
                "eztuf.common"
            ).TargetMeta.compose_filename(
                name=app_name, version=version, is_archive=True
            )
            if archive_path.exists():
                raise ReleaseError(
                    f"Version {version} already released for {app_name} "
                    f"({archive_path}). Bump the version to release again."
                )
            # Load existing keys/roles from disk (self.roles stays None otherwise).
            # Use create_keys=False — same path as Repository.from_config() — so the
            # build never regenerates keys.
            repository._load_keys_and_roles(create_keys=False)
            repository.add_bundle(
                new_bundle_dir=bundle_dir,
                new_version=version,
                skip_patch=not patch,
                required=required,
            )
            repository.publish_changes(
                private_key_dirs=[keys_dir], password_provider=_signing_password
            )
        except (ReleaseError, SigningKeyError):
            raise
        except Exception as exc:
            raise ReleaseError(f"eztuf release failed: {exc}") from exc

        return repo_dir

    # ////////////////////////////////////////////////
    # INIT
    # ////////////////////////////////////////////////

    def init_keys(self, app_name: str, repo_dir: Path, keys_dir: Path) -> bool:
        """Initialize keys and the TUF repo skeleton. Idempotent.

        Returns True if the init ran, False if it was already present (skip).
        """
        try:
            keys_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise SigningKeyError(f"Cannot create keys directory: {keys_dir}") from exc

        # Idempotent only when the repo is FULLY initialized: keys present AND
        # the metadata tree exists. Keys and metadata live in separate dirs, so
        # checking keys alone would skip initialize() on a repo whose metadata
        # was never created (or was cleaned). initialize() is safe to
        # call for existing keys (it never regenerates them).
        if any(keys_dir.iterdir()) and (repo_dir / _ROOT_METADATA).exists():
            return False
        _require_eztuf_keys(keys_dir)

        eztuf_repo = _import_eztuf_repo()

        try:
            repository = self._open_repository(eztuf_repo, app_name, repo_dir, keys_dir)
            repository.save_config()
            repository.initialize(password_provider=_signing_password)
        except (ReleaseError, SigningKeyError):
            raise
        except Exception as exc:
            raise ReleaseError(f"eztuf init failed: {exc}") from exc

        return True

    # ////////////////////////////////////////////////
    # REFRESH
    # ////////////////////////////////////////////////

    def refresh_expiration(
        self,
        app_name: str,
        repo_dir: Path,
        keys_dir: Path,
        *,
        roles: tuple[str, ...] = ("targets", "snapshot", "timestamp"),
        days: int | None = None,
    ) -> Path:
        """Re-sign metadata to push out expiration without a new release.

        Native eztuf keep-alive for projects updated irregularly: bumps the
        expiration date of the short-lived roles (``targets``/``snapshot``/
        ``timestamp`` by default) and re-publishes. ``root`` is long-lived
        (365 days) and left untouched unless explicitly requested.

        Args:
            app_name: Application name (must match the initialized repo).
            repo_dir: Root of the local TUF repository tree.
            keys_dir: Directory holding the private signing keys.
            roles: Role names whose expiration should be refreshed.
            days: Number of days from now. None → the repo's configured
                per-role ``expiration_days`` (365 days by default).

        Returns:
            Path: The local repository directory.

        Raises:
            SigningKeyError: If the keys directory is missing.
            ReleaseError: If the repo is not initialized or refresh fails.
        """
        _require_keys_dir(keys_dir, "Initialize keys first (admin operation).")
        _require_eztuf_keys(keys_dir)
        _require_initialized_repo(repo_dir, _TUF_INIT_HINT)
        eztuf_repo = _import_eztuf_repo()

        try:
            repository = self._open_repository(eztuf_repo, app_name, repo_dir, keys_dir)
            repository._load_keys_and_roles(create_keys=False)
            for role_name in roles:
                repository.refresh_expiration_date(role_name=role_name, days=days)
            repository.publish_changes(
                private_key_dirs=[keys_dir], password_provider=_signing_password
            )
        except (ReleaseError, SigningKeyError):
            raise
        except Exception as exc:
            raise ReleaseError(f"eztuf expiration refresh failed: {exc}") from exc

        return repo_dir

    # ////////////////////////////////////////////////
    # REMOVE LATEST
    # ////////////////////////////////////////////////

    def remove_latest(self, app_name: str, repo_dir: Path, keys_dir: Path) -> str:
        """Remove the latest archive and its patch, then re-sign the tree.

        Native eztuf ``remove_latest_bundle``: only the latest version can be
        removed, intermediate ones would break the patch chain. The change is
        local; ``ezcompiler publish update`` publishes it.

        Args:
            app_name: Application name (must match the initialized repo).
            repo_dir: Root of the local TUF repository tree.
            keys_dir: Directory holding the private signing keys.

        Returns:
            str: The removed version, as spelled in the archive name.

        Raises:
            SigningKeyError: If the keys directory is missing.
            ReleaseError: If the repo is not initialized, holds no version,
                or eztuf fails.
        """
        _require_keys_dir(keys_dir, "Initialize keys first (`ezcompiler tuf init`).")
        _require_eztuf_keys(keys_dir)
        _require_initialized_repo(repo_dir, _TUF_INIT_HINT)
        eztuf_repo = _import_eztuf_repo()

        try:
            repository = self._open_repository(eztuf_repo, app_name, repo_dir, keys_dir)
            repository._load_keys_and_roles(create_keys=False)
            if repository.roles is None:
                # Under python -O an assert would vanish and the error
                # deviendrait un AttributeError en pleine signature.
                raise ReleaseError(
                    f"Unreadable TUF roles in {repo_dir}: missing or "
                    "arbre incomplet. Relancer `ezcompiler tuf init`."
                )
            latest = repository.roles.get_latest_archive()
            if latest is None:
                raise ReleaseError(f"No version to withdraw in {repo_dir}.")
            # TargetMeta.version is normalized (1.0.1rc1): return the
            # archive-name spelling (1.0.1-rc.1), the one the config uses.
            name = Path(latest.target_path_str).name
            version = name[len(app_name) + 1 : -len(".tar.gz")]
            repository.remove_latest_bundle()
            repository.publish_changes(
                private_key_dirs=[keys_dir], password_provider=_signing_password
            )
        except (ReleaseError, SigningKeyError):
            raise
        except Exception as exc:
            raise ReleaseError(f"eztuf remove-latest failed: {exc}") from exc

        return version

    # ////////////////////////////////////////////////
    # MIGRATE KEYS
    # ////////////////////////////////////////////////

    def migrate_keys(self, source_dir: Path, target_dir: Path) -> list[Path]:
        """Convert tufup key files to the eztuf format, once.

        Thin wrapper over ``eztuf.repo.migrate.migrate_keys``: key IDs are
        kept, so the published root metadata still verifies and installed
        clients keep trusting the repository. Originals are never modified
        and existing target files are never overwritten. Encrypted keys
        prompt for their password.

        Args:
            source_dir: Directory holding the tufup key files.
            target_dir: Directory for the converted files; must lie outside
                ``source_dir``.

        Returns:
            list[Path]: The converted key files.

        Raises:
            SigningKeyError: If the source is missing, the target is invalid
                or already holds key files, or a key cannot be converted.
        """
        migrate = _import_eztuf_module("eztuf.repo.migrate")
        try:
            return list(
                migrate.migrate_keys(
                    source_dir, target_dir, password_provider=_prompt_password
                )
            )
        except (OSError, ValueError) as exc:
            raise SigningKeyError(f"Key migration failed: {exc}") from exc

    def migrate_config(self, keys_dir: Path) -> Path | None:
        """Convert tufup's ``.tufup-repo-config`` to eztuf settings, once.

        eztuf reads that file from the current directory and refuses the
        settings only tufup knew. They are dropped and ``keys_dir`` points at
        the converted keystore. The result is validated before anything is
        written, and the original is kept as ``.tufup-repo-config.bak``.

        Args:
            keys_dir: Directory holding the converted key files.

        Returns:
            Path | None: The backup, or None when there is no config file or
                it already fits.

        Raises:
            ReleaseError: If the file cannot be read, converted or written, or
                a backup already exists.
        """
        eztuf_repo = _import_eztuf_repo()
        path = Path(eztuf_repo.Repository.get_config_file_path())
        if not path.is_file():
            return None

        # Same spelling as eztuf's save_config(): POSIX, relative to the
        # current directory when possible.
        keys_path = keys_dir.resolve()
        cwd = Path.cwd().resolve()
        if keys_path.is_relative_to(cwd):
            keys_path = keys_path.relative_to(cwd)

        backup = path.with_name(f"{path.name}.bak")
        try:
            original = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(original, dict):
                raise ValueError("expected a JSON object")
            converted = {
                key: value
                for key, value in original.items()
                if key not in _TUFUP_ONLY_SETTINGS
            }
            converted["keys_dir"] = keys_path.as_posix()
            if converted == original:
                return None
            _import_eztuf_module("eztuf.repo._config").validate_config(converted)
            if backup.exists():
                raise FileExistsError(f"backup already exists: {backup}")
            shutil.copy2(path, backup)
            path.write_text(
                json.dumps(converted, sort_keys=True, indent=4), encoding="utf-8"
            )
        except (OSError, ValueError) as exc:
            raise ReleaseError(f"Cannot convert {path}: {exc}") from exc
        return backup

    # ////////////////////////////////////////////////
    # PRIVATE HELPERS
    # ////////////////////////////////////////////////

    def _open_repository(
        self, eztuf_repo: Any, app_name: str, repo_dir: Path, keys_dir: Path
    ) -> Any:
        """Instantiate an eztuf Repository bound to this releaser's config."""
        # eztuf's own defaults (timestamp: 1 day) suit a server that re-signs
        # continuously: between two desktop releases they would expire and
        # clients would stop updating. eztuf 1.x requires all four roles, so a
        # partial override is completed.
        days = {
            **DEFAULT_TUF_EXPIRATION_DAYS,
            **(self._config.get("expiration_days") or {}),
        }
        return eztuf_repo.Repository(
            app_name=app_name,
            repo_dir=str(repo_dir),
            keys_dir=str(keys_dir),
            expiration_days=days,
        )

    # ////////////////////////////////////////////////
    # METADATA
    # ////////////////////////////////////////////////

    def get_releaser_name(self) -> str:
        return "Eztuf"


# Deprecated alias kept for 5.x imports; removed in 6.0.
TufupReleaser = EztufReleaser
