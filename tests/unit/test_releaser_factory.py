from __future__ import annotations

import pytest

from ezcompiler._types import ReleaserPort
from ezcompiler.adapters._eztuf_releaser import EztufReleaser, TufupReleaser
from ezcompiler.adapters.releaser_factory import ReleaserFactory
from ezcompiler.shared.exceptions import ReleaserTypeError


def test_create_eztuf_releaser() -> None:
    releaser = ReleaserFactory.create_releaser("eztuf")
    assert isinstance(releaser, ReleaserPort)
    assert releaser.get_releaser_name() == "Eztuf"


def test_should_warn_and_return_eztuf_when_type_is_tufup() -> None:
    with pytest.warns(DeprecationWarning, match="'tufup' is deprecated"):
        releaser = ReleaserFactory.create_releaser("tufup")
    assert isinstance(releaser, EztufReleaser)


def test_should_keep_tufup_releaser_as_alias() -> None:
    assert TufupReleaser is EztufReleaser


def test_unknown_type_raises() -> None:
    with pytest.raises(ReleaserTypeError):
        ReleaserFactory.create_releaser("github")


def test_supported_types() -> None:
    assert ReleaserFactory.get_supported_types() == ["eztuf"]
