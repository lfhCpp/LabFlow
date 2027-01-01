"""Check the independently buildable Python project against the repository."""

import tomllib
from pathlib import Path

import pytest

PROJECT = Path(__file__).resolve().parents[1]


def test_release_notices():
    project = tomllib.loads((PROJECT / "pyproject.toml").read_text())["project"]
    assert project["license"] == "Apache-2.0"
    names = {"LICENSE", "NOTICE", "THIRD_PARTY_NOTICES.md", "TRADEMARKS.md", "DISCLAIMER.md"}
    assert set(project["license-files"]) == names
    for name in names:
        assert (PROJECT / name).stat().st_size
    if not (PROJECT.parent / "LabFlow").exists():
        pytest.skip("Standalone source distribution has no outer repository")
    for name in names:
        assert (PROJECT / name).read_bytes() == (PROJECT.parent / name).read_bytes()
