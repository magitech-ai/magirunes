"""Version metadata stays aligned across the package and project manifest."""

from __future__ import annotations

import tomllib
from pathlib import Path

from magirunes import __version__


def test_exported_version_matches_project_version() -> None:
    project_file = Path(__file__).parents[3] / "pyproject.toml"
    project = tomllib.loads(project_file.read_text(encoding="utf-8"))

    assert __version__ == project["project"]["version"]
