from pathlib import Path
from unittest.mock import MagicMock

import pytest
from ezplog import Ezpl

from ezcompiler import CompilerConfig, EzCompiler
from ezcompiler.shared.exceptions import ConfigurationError


@pytest.mark.parametrize("initialized", [False, True])
def test_should_explain_logging_setup_when_pipeline_progress_is_unavailable(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, initialized: bool
) -> None:
    monkeypatch.setattr(Ezpl, "is_initialized", classmethod(lambda _cls: initialized))
    monkeypatch.setattr(
        Ezpl, "is_lib_printer_hook_enabled", classmethod(lambda _cls: False)
    )
    main = tmp_path / "main.py"
    main.write_text("# application", encoding="utf-8")
    compiler = EzCompiler(
        CompilerConfig(
            version="1.0.0",
            project_name="App",
            main_file=str(main),
            output_folder=tmp_path / "dist",
            include_files={"files": [], "folders": []},
        )
    )
    compiler._template_service = MagicMock()
    compiler._pipeline_service = MagicMock()
    initialize_logging = MagicMock(
        side_effect=AssertionError("library initialized logging")
    )
    monkeypatch.setattr(Ezpl, "__init__", initialize_logging)

    with pytest.raises(ConfigurationError, match=r"Ezpl\(hook_printer=True\)"):
        compiler.run_pipeline(skip_zip=True)

    initialize_logging.assert_not_called()
    compiler._template_service.generate_version_file.assert_not_called()
    compiler._pipeline_service.compile_project.assert_not_called()
