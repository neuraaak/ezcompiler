# ///////////////////////////////////////////////////////////////
# EXCEPTIONS PACKAGE - Specialized exception hierarchy
# Project: ezcompiler
# ///////////////////////////////////////////////////////////////

"""
Exceptions package - Specialized exceptions organized by module functionality.

This package provides fine-grained exceptions for different layers and utilities
of the EzCompiler project, enabling precise error handling.

Structure:
- services: Service layer exceptions (compiler, template, uploader services)
- utils: Utility layer exceptions
  - file_exceptions: File and directory operation errors
  - compiler_exceptions: Compiler operation errors
  - uploader_exceptions: Upload operation errors
  - validation_exceptions: Validation errors
  - zip_exceptions: ZIP archive errors
  - config_exceptions: Configuration errors
  - template_exceptions: Template processing errors
"""

from __future__ import annotations

# ///////////////////////////////////////////////////////////////
# IMPORTS - Exception modules from services
# ///////////////////////////////////////////////////////////////
from . import services
from .services import (
    AuthError,
    CompilationError,
    CompilerServiceError,
    ConfigurationError,
    CredentialProtectionError,
    CredentialValidationError,
    KeyringLockedError,
    KeyringUnavailableError,
    PublishAuthError,
    PublishCliError,
    PublishConflictError,
    PublishError,
    PublisherTypeError,
    PublishTagMismatchError,
    ReleaseError,
    TemplateError,
    TemplateServiceError,
    UpdaterError,
    UploadError,
    UploaderServiceError,
    VersionError,
)

# ///////////////////////////////////////////////////////////////
# IMPORTS - Exception modules from utils
# ///////////////////////////////////////////////////////////////
from .utils import (
    _auth_exceptions,
    _base,
    _compiler_exceptions,
    _config_exceptions,
    _file_exceptions,
    _http_exceptions,
    _template_exceptions,
    _uploader_exceptions,
    _validation_exceptions,
    _zip_exceptions,
)

# ///////////////////////////////////////////////////////////////
# RE-EXPORTS - Base exception for backward compatibility
# ///////////////////////////////////////////////////////////////
from .utils._base import EzCompilerError
from .utils._config_exceptions import ConfigError
from .utils._http_exceptions import (
    HttpHostError,
    HttpRedirectError,
    HttpRequestError,
    HttpStatusError,
)
from .utils._installer_exceptions import (
    InstallerBuildError,
    InstallerConfigError,
    InstallerError,
    InstallerRenderError,
    InstallerTypeError,
    IsccNotFoundError,
)
from .utils._release_exceptions import (
    BundleBuildError,
    ReleaseConfigError,
    ReleaserTypeError,
    SigningKeyError,
)
from .utils._updater_exceptions import (
    UpdaterConfigError,
    UpdaterGenerationError,
)
from .utils._zip_exceptions import ZipError

# ///////////////////////////////////////////////////////////////
# PUBLIC API - Exception modules
# ///////////////////////////////////////////////////////////////

__all__ = [
    # Exception modules
    "services",
    "_auth_exceptions",
    "_base",
    "_compiler_exceptions",
    "_config_exceptions",
    "_file_exceptions",
    "_uploader_exceptions",
    "_template_exceptions",
    "_validation_exceptions",
    "_zip_exceptions",
    # Base exception (re-exported for convenience)
    "EzCompilerError",
    # Auth exceptions
    "AuthError",
    "KeyringUnavailableError",
    "KeyringLockedError",
    "CredentialValidationError",
    "CredentialProtectionError",
    # HTTP exceptions
    "HttpRequestError",
    "HttpHostError",
    "HttpRedirectError",
    "HttpStatusError",
    "_http_exceptions",
    # Service exceptions (re-exported for convenience)
    "CompilerServiceError",
    "CompilationError",
    "ConfigurationError",
    "TemplateServiceError",
    "TemplateError",
    "VersionError",
    "UploaderServiceError",
    "UploadError",
    # Release exceptions
    "ReleaseError",
    "ReleaserTypeError",
    "BundleBuildError",
    "SigningKeyError",
    "ReleaseConfigError",
    # Publish exceptions
    "PublishError",
    "PublisherTypeError",
    "PublishCliError",
    "PublishAuthError",
    "PublishConflictError",
    "PublishTagMismatchError",
    # Installer exceptions
    "InstallerError",
    "InstallerTypeError",
    "IsccNotFoundError",
    "InstallerBuildError",
    "InstallerConfigError",
    "InstallerRenderError",
    # Updater exceptions
    "UpdaterError",
    "UpdaterConfigError",
    "UpdaterGenerationError",
    # Util exceptions promoted for interface layer use
    "ConfigError",
    "ZipError",
]
