from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest

from ezcompiler import CompilerConfig
from ezcompiler.interfaces.python_api import EzCompiler
from ezcompiler.shared.exceptions import SigningKeyError


@pytest.fixture
def cfg(tmp_path: Path) -> CompilerConfig:
    main = tmp_path / "main.py"
    main.write_text("# main", encoding="utf-8")
    return CompilerConfig(
        version="2.0.0",
        project_name="MyApp",
        main_file=str(main),
        include_files={"files": [], "folders": []},
        output_folder=tmp_path / "dist",
        tuf_repo_dir=tmp_path / "repo",
        tuf_keys_dir=tmp_path / "keystore",
    )


def test_release_delegates_to_service(
    monkeypatch, tmp_path: Path, cfg: CompilerConfig
) -> None:
    captured: dict = {}

    def _fake_release(**kwargs):
        captured.update(kwargs)
        return tmp_path / "repo" / "repository"

    monkeypatch.setattr(
        "ezcompiler.interfaces.python_api.ReleaseService.release_and_publish",
        staticmethod(_fake_release),
    )

    EzCompiler(cfg).release(bundle_dir=tmp_path / "bundle")

    assert captured["app_name"] == "MyApp"
    assert captured["version"] == "2.0.0"
    assert captured["repo_dir"] == tmp_path / "repo"


def test_release_uses_output_folder_as_default_repo(
    monkeypatch, tmp_path: Path
) -> None:
    (tmp_path / "main.py").write_text("# m", encoding="utf-8")
    cfg_no_repo = CompilerConfig(
        version="1.0.0",
        project_name="App",
        main_file=str(tmp_path / "main.py"),
        include_files={"files": [], "folders": []},
        output_folder=tmp_path / "dist",
    )

    captured: dict = {}
    monkeypatch.setattr(
        "ezcompiler.interfaces.python_api.ReleaseService.release_and_publish",
        staticmethod(lambda **kw: captured.update(kw) or (tmp_path / "r")),
    )

    EzCompiler(cfg_no_repo).release(bundle_dir=tmp_path / "bundle")

    assert captured["repo_dir"] == tmp_path / "dist" / "repo"


def _make_cfg(tmp_path: Path, **kwargs: Any) -> CompilerConfig:
    main = tmp_path / "main.py"
    if not main.exists():
        main.write_text("# main", encoding="utf-8")
    return CompilerConfig(
        version="2.0.0",
        project_name="MyApp",
        main_file=str(main),
        include_files={"files": [], "folders": []},
        output_folder=tmp_path / "dist",
        tuf_repo_dir=tmp_path / "repo",
        tuf_keys_dir=tmp_path / "keystore",
        **kwargs,
    )


def test_init_release_delegates_to_service(monkeypatch, tmp_path: Path) -> None:
    cfg = _make_cfg(tmp_path)
    captured: dict = {}

    monkeypatch.setattr(
        "ezcompiler.interfaces.python_api.ReleaseService.init_release",
        staticmethod(lambda **kw: captured.update(kw) or True),
    )

    result = EzCompiler(cfg).init_release()

    assert result is True
    assert captured["app_name"] == "MyApp"
    assert captured["repo_dir"] == tmp_path / "repo"
    assert captured["keys_dir"] == tmp_path / "keystore"


def test_run_pipeline_preflight_raises_before_compile_when_keys_missing(
    monkeypatch, tmp_path: Path
) -> None:
    cfg = _make_cfg(tmp_path, tuf_enabled=True)
    compile_called: list = []

    monkeypatch.setattr(
        "ezcompiler.interfaces.python_api.PipelineService.compile_project",
        lambda *_a, **_kw: compile_called.append(True),
    )

    compiler = EzCompiler(cfg)
    with pytest.raises(SigningKeyError, match="ezcompiler tuf init"):
        compiler.run_pipeline()

    assert compile_called == [], "compile_project must NOT be called before pre-flight"


def test_run_pipeline_preflight_refuses_a_withdrawn_version_before_compile(
    monkeypatch, tmp_path: Path
) -> None:
    from ezcompiler.services.tuf_service import TufService
    from ezcompiler.shared.exceptions import ReleaseError

    cfg = _make_cfg(tmp_path, tuf_enabled=True)
    (tmp_path / "keystore").mkdir()
    (tmp_path / "keystore" / "root").write_text("k", encoding="utf-8")
    (tmp_path / "repo").mkdir()
    TufService.record_withdrawn(tmp_path / "repo", "2.0.0")
    compile_called: list = []
    monkeypatch.setattr(
        "ezcompiler.interfaces.python_api.PipelineService.compile_project",
        lambda *_a, **_kw: compile_called.append(True),
    )

    compiler = EzCompiler(cfg)
    with pytest.raises(ReleaseError, match="withdrawn"):
        compiler.run_pipeline()

    assert compile_called == [], "compile_project must NOT run for a withdrawn version"


def test_run_pipeline_does_not_upload(monkeypatch, tmp_path: Path) -> None:
    cfg = _make_cfg(tmp_path, tuf_enabled=True)
    (tmp_path / "keystore").mkdir()
    (tmp_path / "keystore" / "root").write_bytes(b"k")

    upload_calls: list = []
    monkeypatch.setattr(
        "ezcompiler.interfaces.python_api.UploaderService.upload",
        staticmethod(lambda **_kw: upload_calls.append(True)),
    )
    monkeypatch.setattr(
        "ezcompiler.interfaces.python_api.PipelineService.release_artifact",
        staticmethod(lambda **_: tmp_path / "repo"),
    )
    monkeypatch.setattr(
        "ezcompiler.interfaces.python_api.PipelineService.compile_project",
        lambda *_a, **_kw: (MagicMock(), MagicMock(zip_needed=False)),
    )
    monkeypatch.setattr(
        "ezcompiler.interfaces.python_api.TemplateService.generate_version_file",
        lambda *_a, **_kw: None,
    )

    ez = EzCompiler(cfg)
    ez._printer = MagicMock()
    ez.run_pipeline(console=False)

    assert upload_calls == [], "run_pipeline must not upload anymore"


def test_release_publish_true_warns(monkeypatch, tmp_path: Path) -> None:
    import warnings

    cfg = _make_cfg(
        tmp_path,
        repo_destination="disk",
        repo_endpoint=str(tmp_path / "remote"),
    )
    monkeypatch.setattr(
        "ezcompiler.interfaces.python_api.ReleaseService.release_and_publish",
        staticmethod(lambda **_: tmp_path / "repo" / "repository"),
    )
    compiler = EzCompiler(cfg)
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        compiler.release(tmp_path / "bundle", publish=True)
    deprecations = [w for w in caught if issubclass(w.category, DeprecationWarning)]
    assert deprecations
    # The message must point at the real replacement: run_pipeline() does not
    # upload (see test_run_pipeline_does_not_upload above), so it cannot be
    # advertised as handling the transfer on its own. upload() is itself
    # deprecated, so the CLI publish commands are the replacement.
    message = str(deprecations[0].message)
    assert "run_pipeline()" in message
    assert "ezcompiler publish" in message
    assert "stage upload" not in message


def test_run_pipeline_skip_release_bypasses_release_stage(
    monkeypatch, tmp_path: Path
) -> None:
    cfg = _make_cfg(tmp_path, tuf_enabled=True)
    release_calls: list = []

    monkeypatch.setattr(
        "ezcompiler.interfaces.python_api.PipelineService.release_artifact",
        staticmethod(
            lambda **_: release_calls.append(True) or (tmp_path / "repo" / "repository")
        ),
    )
    monkeypatch.setattr(
        "ezcompiler.interfaces.python_api.PipelineService.compile_project",
        lambda *_a, **_kw: (MagicMock(), MagicMock(zip_needed=False)),
    )
    monkeypatch.setattr(
        "ezcompiler.interfaces.python_api.TemplateService.generate_version_file",
        lambda *_a, **_kw: None,
    )

    ez = EzCompiler(cfg)
    ez._printer = MagicMock()
    ez.run_pipeline(skip_release=True, skip_zip=True)

    assert release_calls == []


def test_release_should_forward_required(monkeypatch, tmp_path: Path) -> None:
    captured: dict = {}
    monkeypatch.setattr(
        "ezcompiler.interfaces.python_api.ReleaseService.release_and_publish",
        staticmethod(lambda **kw: captured.update(kw) or tmp_path),
    )
    compiler = EzCompiler(config=_make_cfg(tmp_path, tuf_enabled=True))

    compiler.release(tmp_path, required=True)

    assert captured["required"] is True


@pytest.mark.parametrize("skip_release", [True, False])
def test_run_pipeline_should_refuse_required_without_release_stage(
    tmp_path: Path, skip_release: bool
) -> None:
    from ezcompiler.shared.exceptions import ConfigurationError

    cfg = _make_cfg(tmp_path, tuf_enabled=skip_release)
    compiler = EzCompiler(config=cfg)
    with pytest.raises(ConfigurationError, match="required"):
        compiler.run_pipeline(skip_release=skip_release, required=True)
