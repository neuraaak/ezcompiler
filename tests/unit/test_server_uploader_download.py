import json
from unittest.mock import MagicMock, patch

import pytest

from ezcompiler.adapters._server_uploader import ServerUploader
from ezcompiler.shared.exceptions import UploadError


def _resp(status, *, content=b"", text=""):
    r = MagicMock()
    r.status_code = status
    r.ok = status == 200
    r.content = content
    r.text = text
    r.iter_content.return_value = [content]
    return r


@patch("ezcompiler.adapters._server_uploader.requests.get")
def test_download_metadata_driven(mock_get, tmp_path):
    targets_doc = {"signed": {"targets": {"App-1.0.tar.gz": {}}}}

    def route(url, **_):
        if url.endswith("metadata/timestamp.json"):
            return _resp(200, content=b"{}")
        if url.endswith("metadata/snapshot.json"):
            return _resp(200, content=b"{}")
        if url.endswith("metadata/root.json"):
            return _resp(200, content=b"{}")
        if url.endswith("metadata/targets.json"):
            return _resp(200, content=json.dumps(targets_doc).encode())
        if url.endswith("targets/App-1.0.tar.gz"):
            return _resp(200, content=b"BUNDLE")
        return _resp(404)

    mock_get.side_effect = route
    local = tmp_path / "local"
    ServerUploader({"server_url": "https://updates.example.com"}).download(
        "https://updates.example.com", local
    )

    assert (local / "metadata" / "targets.json").exists()
    assert (local / "targets" / "App-1.0.tar.gz").read_bytes() == b"BUNDLE"


@patch("ezcompiler.adapters._server_uploader.requests.get")
def test_download_rejects_path_traversal_target(mock_get, tmp_path):
    targets_doc = {"signed": {"targets": {"../evil.txt": {}}}}

    def route(url, **_):
        if url.endswith("metadata/timestamp.json"):
            return _resp(200, content=b"{}")
        if url.endswith("metadata/targets.json"):
            return _resp(200, content=json.dumps(targets_doc).encode())
        if url.endswith(("metadata/snapshot.json", "metadata/root.json")):
            return _resp(200, content=b"{}")
        return _resp(404)

    mock_get.side_effect = route
    local = tmp_path / "local"
    with pytest.raises(UploadError, match="Unsafe target name"):
        ServerUploader({"server_url": "https://updates.example.com"}).download(
            "https://updates.example.com", local
        )
    assert not (tmp_path / "evil.txt").exists()


@patch("ezcompiler.adapters._server_uploader.requests.get")
def test_download_first_run_noop(mock_get, tmp_path):
    mock_get.return_value = _resp(404)
    local = tmp_path / "local"
    ServerUploader({"server_url": "https://updates.example.com"}).download(
        "https://updates.example.com", local
    )
    assert not (local / "metadata").exists() or not any((local / "metadata").iterdir())


@patch("ezcompiler.adapters._server_uploader.requests.get")
def test_download_streams_in_chunks(mock_get, tmp_path):
    resp = _resp(200)
    resp.iter_content.return_value = [b"AB", b"CD", b"EF"]
    mock_get.return_value = resp
    up = ServerUploader({"server_url": "https://updates.example.com", "chunk_size": 2})

    dest = tmp_path / "deep" / "file.bin"
    assert up._download_file("https://updates.example.com/file.bin", dest)

    assert dest.read_bytes() == b"ABCDEF"
    assert mock_get.call_args.kwargs["stream"] is True
    resp.iter_content.assert_called_once_with(chunk_size=2)
    resp.close.assert_called_once()
    assert list(dest.parent.iterdir()) == [dest]


@patch("ezcompiler.adapters._server_uploader.requests.get")
def test_interrupted_download_keeps_previous_file(mock_get, tmp_path):
    def broken_stream(**_):
        yield b"PARTIAL"
        raise ConnectionError("connection reset")

    resp = _resp(200)
    resp.iter_content.side_effect = broken_stream
    mock_get.return_value = resp
    dest = tmp_path / "file.bin"
    dest.write_bytes(b"PREVIOUS")

    with pytest.raises(ConnectionError):
        ServerUploader({"server_url": "https://updates.example.com"})._download_file(
            "https://updates.example.com/file.bin", dest
        )

    assert dest.read_bytes() == b"PREVIOUS"
    assert list(tmp_path.iterdir()) == [dest]
    resp.close.assert_called_once()
