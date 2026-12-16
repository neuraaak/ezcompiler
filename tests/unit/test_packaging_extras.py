from __future__ import annotations

import tomllib
from pathlib import Path


def test_eztuf_extra_declared() -> None:
    data = tomllib.loads(Path("pyproject.toml").read_text(encoding="utf-8"))
    extras = data["project"]["optional-dependencies"]
    assert any(dep.startswith("eztuf") for dep in extras["eztuf"])


def test_should_keep_tufup_extra_as_alias_of_eztuf() -> None:
    data = tomllib.loads(Path("pyproject.toml").read_text(encoding="utf-8"))
    extras = data["project"]["optional-dependencies"]
    assert extras["tufup"] == extras["eztuf"]


def test_should_keep_dev_tooling_out_of_the_published_extras() -> None:
    """`pip install ezcompiler[dev]` must not be a valid command: the dev
    tooling lives in [dependency-groups] (PEP 735), which is not published."""
    data = tomllib.loads(Path("pyproject.toml").read_text(encoding="utf-8"))
    extras = data["project"]["optional-dependencies"]
    groups = data["dependency-groups"]
    assert not {"dev", "test", "docs"} & set(extras)
    assert {"dev", "test", "docs"} <= set(groups)


def test_eztuf_adapter_excluded_from_coverage() -> None:
    data = tomllib.loads(Path("pyproject.toml").read_text(encoding="utf-8"))
    omit = data["tool"]["coverage"]["run"]["omit"]
    assert any("_eztuf_releaser.py" in entry for entry in omit)
