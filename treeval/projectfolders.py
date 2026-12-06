"""Where a project keeps its TreeJev and analyst folders: under tooling/ when it has them there, else at the project root."""

from __future__ import annotations

from pathlib import Path


def treejev_dir(root: Path) -> Path:
    tooling = root / "tooling" / "treejev"
    if tooling.exists():
        return tooling
    return root / "treejev"


def analyst_dir(root: Path) -> Path:
    tooling = root / "tooling" / "analyst"
    if tooling.exists():
        return tooling
    return root / ".analyst"
