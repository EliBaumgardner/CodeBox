"""The versions record every collected row carries, so any analysis can be filtered by the system it ran under.

`capture` returns the git commit of the project, of CodeBox (with its plugin version) and of TreeJev, a hash of the
project's TreeJev flow and trees (they are gitignored, so git cannot name their state), and whether each repository
had uncommitted changes. With `at` (an ISO timestamp) it reads git history as of that time instead, for rows rebuilt
from past sessions: the commits are then the ones in force at `at`, and the flow-and-trees hash and the dirty flags are
left empty because nothing records them.

CodeBox usually runs from the installed plugin copy under `~/.claude/plugins/cache/`, which is not a git repository, so its
commit is read from the source repository the marketplace names (`codebox.source.path` in
`~/.claude/plugins/known_marketplaces.json`, as sync-live finds it), and a live row's plugin version from the copy that ran.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
from functools import lru_cache
from pathlib import Path

from treeval.projectfolders import treejev_dir


COMMIT_CHARACTERS = 12
HASH_CHARACTERS = 12
CODEBOX_ROOT = Path(__file__).resolve().parents[1]
PLUGIN_FILE = ".claude-plugin/plugin.json"
PACKAGE_FILE = "package.json"
MARKETPLACES = Path.home() / ".claude" / "plugins" / "known_marketplaces.json"


def git(repo: Path, *args: str) -> str | None:
    try:
        result = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return result.stdout.strip() if result.returncode == 0 else None


def codebox_repo() -> Path:
    if (CODEBOX_ROOT / ".git").exists():
        return CODEBOX_ROOT
    try:
        source = Path(json.loads(MARKETPLACES.read_text(encoding="utf-8"))["codebox"]["source"]["path"])
    except (OSError, ValueError, KeyError, TypeError):
        return CODEBOX_ROOT
    return source if (source / ".git").exists() else CODEBOX_ROOT


def installed_plugin_version() -> str | None:
    try:
        return json.loads((CODEBOX_ROOT / PLUGIN_FILE).read_text(encoding="utf-8")).get("version")
    except (OSError, ValueError):
        return None


def treejev_repo() -> Path | None:
    configured = os.environ.get("TREEJEV_REPO")
    if configured:
        return Path(configured)
    binary = shutil.which("treejev")
    if not binary:
        return None
    for parent in Path(binary).resolve().parents:
        if (parent / PACKAGE_FILE).exists() and (parent / ".git").exists():
            return parent
    return None


def head_at(repo: Path | None, at: str | None) -> str | None:
    if repo is None:
        return None
    commit = git(repo, "rev-list", "-1", f"--before={at}", "HEAD") if at else git(repo, "rev-parse", "HEAD")
    return commit[:COMMIT_CHARACTERS] if commit else None


@lru_cache(maxsize=None)
def json_field_at(repo: Path, commit: str, path: str, field: str) -> str | None:
    text = git(repo, "show", f"{commit}:{path}")
    if text is None:
        return None
    try:
        return json.loads(text).get(field)
    except ValueError:
        return None


def dirty(repo: Path | None) -> bool | None:
    if repo is None:
        return None
    status = git(repo, "status", "--porcelain")
    return None if status is None else bool(status)


def flow_hash(project_root: Path) -> str | None:
    treejev = treejev_dir(project_root)
    files = sorted((treejev / "flows").glob("*.json")) + sorted((treejev / "trees").glob("*.json"))
    if not files:
        return None
    digest = hashlib.sha1()
    for path in files:
        digest.update(path.name.encode())
        digest.update(path.read_bytes())
    return digest.hexdigest()[:HASH_CHARACTERS]


def capture(project_root: Path, at: str | None = None) -> dict:
    treejev = treejev_repo()
    codebox = codebox_repo()
    project_commit = head_at(project_root, at)
    codebox_commit = head_at(codebox, at)
    treejev_commit = head_at(treejev, at)
    plugin = json_field_at(codebox, codebox_commit, PLUGIN_FILE, "version") if codebox_commit else None
    package = json_field_at(treejev, treejev_commit, PACKAGE_FILE, "version") if treejev and treejev_commit else None
    live = at is None
    if live:
        plugin = installed_plugin_version() or plugin
    return {
        "project": project_commit,
        "codebox": codebox_commit,
        "codebox_plugin": plugin,
        "treejev": treejev_commit,
        "treejev_package": package,
        "flow_and_trees": flow_hash(project_root) if live else None,
        "dirty": {"project": dirty(project_root), "codebox": dirty(codebox), "treejev": dirty(treejev)} if live else None,
    }
