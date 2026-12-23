# ///////////////////////////////////////////////////////////////
# UTILS - Utility classes for file operations and validation
# Project: ezcompiler
# ///////////////////////////////////////////////////////////////

"""
Utils module - Utility classes for file operations, validation, ZIP handling, and logging.

This module provides utility classes for common operations used throughout
the EzCompiler project, including file manipulation, data validation,
ZIP archive management, logging utilities, and exception definitions.

Utils layer can only use DEBUG and ERROR log levels.
"""

from __future__ import annotations

# ///////////////////////////////////////////////////////////////
# IMPORTS
# ///////////////////////////////////////////////////////////////
# Local imports
from . import validators
from ._compiler_utils import CompilerUtils
from ._config_utils import ConfigUtils
from ._file_utils import FileUtils
from ._path_utils import expand_env_vars, references_env_vars
from ._process_utils import BoundedRunResult, ProcessUtils
from ._template_utils import TemplateProcessor
from ._uploader_utils import UploaderUtils
from ._version_utils import is_prerelease
from ._zip_utils import ZipUtils

# ///////////////////////////////////////////////////////////////
# PUBLIC API
# ///////////////////////////////////////////////////////////////

__all__ = [
    # Utility classes
    "CompilerUtils",
    "ConfigUtils",
    "FileUtils",
    "ProcessUtils",
    "BoundedRunResult",
    "UploaderUtils",
    "TemplateProcessor",
    "ZipUtils",
    "expand_env_vars",
    "is_prerelease",
    "references_env_vars",
    # Validators package
    "validators",
]
