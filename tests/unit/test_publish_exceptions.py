from __future__ import annotations

from ezcompiler.shared.exceptions import (
    EzCompilerError,
    PublishAuthError,
    PublishCliError,
    PublishConflictError,
    PublishError,
    PublisherTypeError,
    PublishTagMismatchError,
)


def test_publish_error_derives_from_ezcompiler_error() -> None:
    assert issubclass(PublishError, EzCompilerError)


def test_publish_subclasses_derive_from_publish_error() -> None:
    for exc in (
        PublisherTypeError,
        PublishCliError,
        PublishAuthError,
        PublishConflictError,
        PublishTagMismatchError,
    ):
        assert issubclass(exc, PublishError)


def test_publish_error_carries_its_message() -> None:
    assert "already exists" in str(PublishConflictError("Release already exists"))
    assert "tag mismatch" in str(PublishTagMismatchError("tag mismatch"))
