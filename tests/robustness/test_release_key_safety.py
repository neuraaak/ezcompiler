from __future__ import annotations

from pathlib import Path

import pytest

from ezcompiler.services.pipeline_service import PipelineService
from ezcompiler.services.release_service import ReleaseService
from ezcompiler.shared import CompilerConfig


class _RepoBuildingReleaser:
    """Writes tufup's real layout: metadata/ and targets/ directly under
    repo_dir, next to the default keystore (repo_dir/keystore)."""

    def release(
        self, bundle_dir, app_name, version, repo_dir, *, patch=True, required=False
    ) -> Path:
        (repo_dir / "metadata").mkdir(parents=True, exist_ok=True)
        (repo_dir / "targets").mkdir(parents=True, exist_ok=True)
        (repo_dir / "metadata" / "root.json").write_text("{}", encoding="utf-8")
        (repo_dir / "targets" / f"{app_name}-{version}.tar.gz").write_bytes(b"a")
        keystore = repo_dir / "keystore"
        keystore.mkdir(parents=True, exist_ok=True)
        (keystore / "root").write_text("PRIVATE-KEY", encoding="utf-8")
        return repo_dir

    def get_releaser_name(self) -> str:
        return "fake"


@pytest.mark.robustness
def test_published_tree_contains_no_private_key(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr(
        "ezcompiler.services.release_service.ReleaserFactory.create_releaser",
        lambda *_a, **_k: _RepoBuildingReleaser(),
    )
    published: dict[str, str] = {}

    def _capture(**kwargs) -> None:
        # La source est une copie temporaire : on la lit pendant l'upload.
        root: Path = kwargs["source_path"]
        for p in root.rglob("*"):
            if p.is_file():
                published[p.relative_to(root).as_posix()] = p.read_text(
                    encoding="utf-8", errors="ignore"
                )

    monkeypatch.setattr(
        "ezcompiler.services.release_service.UploaderService.upload",
        _capture,
        raising=False,
    )

    ReleaseService().release_and_publish(
        bundle_dir=tmp_path / "bundle",
        app_name="MyApp",
        version="1.0.0",
        repo_dir=tmp_path / "repo",
        publish=True,
        upload_type="disk",
        destination=str(tmp_path / "remote"),
    )

    assert set(published) == {"metadata/root.json", "targets/MyApp-1.0.0.tar.gz"}
    leaked = [name for name, text in published.items() if "PRIVATE-KEY" in text]
    assert leaked == [], f"private key leaked into published tree: {leaked}"


@pytest.mark.robustness
def test_release_dir_contains_no_private_key(tmp_path: Path) -> None:
    main = tmp_path / "main.py"
    main.write_text("# m", encoding="utf-8")
    cfg = CompilerConfig(
        version="1.0.0",
        project_name="App",
        main_file=str(main),
        include_files={"files": [], "folders": []},
        output_folder=tmp_path / "dist",
    )
    cfg.output_folder.mkdir(parents=True)
    # Un artefact au moins est requis : sans lui l'assemblage refuse.
    Path(cfg.zip_file_path).write_bytes(b"zip")
    PipelineService.record_zip_identity(cfg)

    release = PipelineService.assemble_release_dir(cfg)

    private_markers = ("root", "snapshot", "targets", "timestamp")
    for path in release.rglob("*"):
        if path.is_file() and path.suffix == "":
            # tufup private keys are extension-less files named after roles
            assert path.name not in private_markers, f"private key leaked: {path}"


@pytest.mark.uploader
def test_r2_upload_never_includes_keystore(monkeypatch, tmp_path):
    monkeypatch.setenv("R2_ENDPOINT", "https://acc.r2.cloudflarestorage.com")
    monkeypatch.setenv("R2_ACCESS_KEY_ID", "k")
    monkeypatch.setenv("R2_SECRET_ACCESS_KEY", "s")

    from unittest.mock import MagicMock, patch

    client = MagicMock()
    boto3 = MagicMock()
    boto3.client.return_value = client
    with patch.dict("sys.modules", {"boto3": boto3}):
        from ezcompiler.adapters._r2_uploader import R2Uploader

        repo = tmp_path / "repo"
        (repo / "metadata").mkdir(parents=True)
        (repo / "metadata" / "root.json").write_text("{}")
        # On ne pousse JAMAIS le keystore : il n'est pas sous repo_dir.
        R2Uploader({"bucket": "updates"}).upload(repo, "chan")

    keys = {c.kwargs["Key"] for c in client.upload_file.call_args_list}
    assert not any("keystore" in k or k.endswith(".pem") for k in keys)
    assert not any("private" in k.lower() for k in keys)
