from __future__ import annotations

import tracemalloc
from email.parser import BytesParser
from email.policy import HTTP
from unittest.mock import MagicMock, patch

from ezcompiler.adapters._server_uploader import ServerUploader, _MultipartFileBody


def _parse(body: bytes, content_type: str):
    message = BytesParser(policy=HTTP).parsebytes(
        f"Content-Type: {content_type}\r\n\r\n".encode() + body
    )
    return {
        part.get_param("name", header="content-disposition"): part
        for part in message.iter_parts()
    }


def test_body_is_valid_multipart_and_length_matches(tmp_path):
    payload = bytes(range(256)) * 300
    f = tmp_path / "App.zip"
    f.write_bytes(payload)

    # Quotes are not allowed in Windows file names: only the announced
    # name carries them.
    with f.open("rb") as fh:
        body = _MultipartFileBody(fh, len(payload), 'App "v1".zip', "downloads/App.zip")
        chunks = []
        while chunk := body.read(1000):
            chunks.append(chunk)
    raw = b"".join(chunks)

    assert len(raw) == len(body)
    parts = _parse(raw, body.content_type)
    assert parts["destination"].get_content() == "downloads/App.zip"
    assert parts["file"].get_content() == payload
    assert parts["file"].get_filename() == "App %22v1%22.zip"


def test_read_all_at_once(tmp_path):
    f = tmp_path / "a.bin"
    f.write_bytes(b"xyz")
    with f.open("rb") as fh:
        body = _MultipartFileBody(fh, 3, "a.bin", "a.bin")
        raw = body.read()
        assert body.read() == b""
    assert len(raw) == len(body)
    assert b"\r\n\r\nxyz\r\n--" in raw


def test_reading_body_does_not_buffer_the_file(tmp_path):
    size = 16 * 1024 * 1024
    f = tmp_path / "big.bin"
    with f.open("wb") as fh:
        fh.truncate(size)

    with f.open("rb") as fh:
        body = _MultipartFileBody(fh, size, "big.bin", "big.bin")
        tracemalloc.start()
        try:
            total = 0
            while chunk := body.read(64 * 1024):
                total += len(chunk)
            _, peak = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()

    assert total == len(body)
    assert peak < 1024 * 1024


@patch("ezcompiler.adapters._server_uploader.requests.post")
def test_upload_posts_streamed_body(mock_post, tmp_path):
    mock_post.return_value = MagicMock(ok=True)
    f = tmp_path / "App.zip"
    f.write_bytes(b"zip")

    ServerUploader(
        {"server_url": "https://srv.example.com", "extra_headers": {"X-A": "1"}}
    ).upload(f, "App.zip")

    kwargs = mock_post.call_args.kwargs
    body = kwargs["data"]
    assert isinstance(body, _MultipartFileBody)
    assert "files" not in kwargs
    assert kwargs["headers"]["Content-Type"] == body.content_type
    assert kwargs["headers"]["X-A"] == "1"
