"""Git worktree preparation, submodule checkout, plugin-registry remapping, and diff capture."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

from treeval import githubsink, snapshot

GITLINK_MODE = "160000"


def project_plugins(registry: dict, root: Path) -> dict[str, dict]:
    found = {}
    for name, entries in (registry.get("plugins") or {}).items():
        for entry in entries if isinstance(entries, list) else []:
            if entry.get("scope") == "project" and entry.get("projectPath") and Path(entry["projectPath"]).resolve() == root.resolve():
                found[name] = entry
    return found


def worktree_registry(registry: dict, root: Path, worktree: Path) -> dict:
    plugins = {name: list(entries) for name, entries in (registry.get("plugins") or {}).items()}
    for name, entry in project_plugins(registry, root).items():
        plugins[name].append(entry | {"projectPath": str(worktree)})
    return registry | {"plugins": plugins}


def changed_files(worktree: Path, start: str | None) -> list[str]:
    end = (snapshot.working_tree(worktree) or {}).get("tree")
    if not start or not end:
        return []
    done = subprocess.run(["git", "-C", str(worktree), "diff", "--name-only", start, end], capture_output=True, text=True)
    return done.stdout.split()


def kept_diff(worktree: Path, start: str | None, target: Path) -> str:
    end = (snapshot.working_tree(worktree) or {}).get("tree")
    if not start or not end:
        return ""
    done = subprocess.run(["git", "-C", str(worktree), "diff", start, end], capture_output=True, text=True)
    if not done.stdout:
        return ""
    target.write_text(done.stdout, encoding="utf-8")
    return str(target)


def isolated_checkout(source: Path, target: Path, revision: str) -> str:
    """Fetch the recorded commit and its ancestors without exposing later branches or tags."""
    resolved = subprocess.run(["git", "-C", str(source), "rev-parse", "--verify", "--end-of-options",
                               f"{revision}^{{commit}}"], capture_output=True, text=True)
    if resolved.returncode:
        return resolved.stderr.strip()
    commit = resolved.stdout.strip()
    for command in (["init", "-q", str(target)],
                    ["-C", str(target), "fetch", "-q", "--no-tags", "--no-write-fetch-head",
                     "--no-recurse-submodules", str(source.resolve()), commit],
                    ["-C", str(target), "checkout", "-q", "--detach", commit]):
        result = subprocess.run(["git", *command], capture_output=True, text=True)
        if result.returncode:
            return result.stderr.strip() or "git checkout failed"
    return ""


def checked_out_submodules(root: Path, worktree: Path) -> str:
    listing = subprocess.run(["git", "-C", str(worktree), "ls-tree", "-r", "HEAD"], capture_output=True, text=True).stdout
    for line in listing.splitlines():
        header, path = line.split("\t", 1)
        mode, _, commit = header.split()
        if mode != GITLINK_MODE:
            continue
        target = worktree / path
        shutil.rmtree(target, ignore_errors=True)
        problem = isolated_checkout(root / path, target, commit)
        if problem:
            return f"submodule {path}: {problem}"
    return ""


def prepared_worktree(settings: dict, root: Path, task: dict, folder: Path, submodules: bool) -> tuple[Path | None, str]:
    worktree = folder / root.name
    problem = isolated_checkout(root, worktree, task["head"])
    if problem:
        return None, f"worktree: {problem}"
    if task["patch"]:
        patch = githubsink.read_file(settings, f"{snapshot.PATCHES_FOLDER}/{task['patch']}.patch")
        if patch is None:
            return worktree, "the patch is not in the hub"
        if githubsink.blob_sha(patch) != task["patch"]:
            return worktree, "project patch digest mismatch"
        applied = subprocess.run(["git", "-C", str(worktree), "apply", "--binary", "--whitespace=nowarn"], input=patch, capture_output=True)
        if applied.returncode != 0:
            return worktree, f"patch: {applied.stderr.decode()[:300]}"
    if submodules:
        return worktree, checked_out_submodules(root, worktree)
    return worktree, ""
