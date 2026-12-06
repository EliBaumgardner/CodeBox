"""Where the session-data hub is: the `[session_data]` table in `.claude/research.toml` (and `research.local.toml`).

    [session_data]
    project = "SequenceTree"
    github  = "EliBaumgardner/SequenceTree-ai-data"

The hub is a private GitHub repository and the whole data process lives in it: the eval ledger (every label and verdict),
the per-prompt table, the session summaries, transcripts and the rest. githubsink.py reads and writes it; ledger.py and
collect.py call that. A project with no `github` key has no hub, and the ledger stays a local file.
"""

from __future__ import annotations

import tomllib
from pathlib import Path


def find_root(ledger_path: str) -> Path | None:
    for folder in Path(ledger_path).resolve().parents:
        if (folder / ".claude" / "research.toml").is_file():
            return folder
    return None


def read_settings(root: Path) -> dict:
    values: dict = {}
    for name in ("research.toml", "research.local.toml"):
        path = root / ".claude" / name
        if path.is_file():
            values.update(tomllib.loads(path.read_text(encoding="utf-8")).get("session_data", {}))
    return values


def hub_of(ledger_path: str) -> dict | None:
    root = find_root(ledger_path)
    if root is None:
        return None
    settings = read_settings(root)
    return settings if settings.get("github") else None
