"""The state a prompt arrived in, saved so the prompt can be replayed later on exactly what Claude saw.

A row's `versions` names the commits, but most prompts arrive with uncommitted work, and the agent setup (the project's
`.claude/`, `CLAUDE.local.md`, `.mcp.json`, the TreeJev flow and trees, Claude's memory folder and the user's own
`~/.claude/CLAUDE.md`) is gitignored, so a commit alone
cannot rebuild either. At every UserPromptSubmit `hook` writes both into the project's own git object store, which
takes well under a second and fixes them before Claude acts:

    working trees  for the project, CodeBox and TreeJev, a tree object of the working tree (tracked and untracked files,
                   ignored ones left out) built through a temporary index, so the real index is never touched
    agent setup    one blob per file of the setup, written with `git hash-object -w`

It then starts `upload` in the background, which turns each working tree into a binary patch against its HEAD and sends
the patches, the setup blobs (under their git blob ids, so a file already sent is skipped) and a manifest naming every
setup file to the session-data hub, then appends one pointer record to `snapshots/by-session/<session>.jsonl` there and
to the same file in the collector's local state, where promptrows.py joins it to the prompt's row. Nothing is copied to a
second place: every byte is read back from git when it is sent.

    session-data snapshot              at UserPromptSubmit, reading the hook payload on stdin
    python -m treeval.snapshot upload  the background half (arguments written by `hook`)

Nothing runs when CODEBOX_REPLAY is set: a replayed prompt is not a new prompt of the owner's.
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from treeval import githubsink, ledger, sessiondata, versions
from treeval.projectfolders import analyst_dir, treejev_dir


CLAUDE_HOME = Path.home() / ".claude"
MEMORY_KEY = "@memory"
USER_KEY = "@user"
USER_FILES = ("CLAUDE.md",)
PROJECT_SETUP = (".claude", "CLAUDE.local.md", ".mcp.json")
TREEJEV_SETUP = ("flows", "trees", "config.json")
SKIPPED_NAMES = (".DS_Store",)
POINTERS_FOLDER = "snapshots/by-session"
PATCHES_FOLDER = "snapshots/patches"
BLOBS_FOLDER = "config/blobs"
MANIFESTS_FOLDER = "config/manifests"
GIT_SECONDS = 60


def replaying() -> bool:
    return bool(os.environ.get(ledger.REPLAY_ENV))


def git(repo: Path, *args: str, env: dict | None = None, data: bytes | None = None) -> subprocess.CompletedProcess:
    command = ["git", "-C", str(repo), *args]
    try:
        return subprocess.run(command, capture_output=True, input=data, env=env, timeout=GIT_SECONDS)
    except (OSError, subprocess.TimeoutExpired) as error:
        return subprocess.CompletedProcess(command, 1, b"", str(error).encode())


def output_of(done: subprocess.CompletedProcess) -> str | None:
    return done.stdout.decode().strip() if done.returncode == 0 else None


def memory_dir(root: Path) -> Path:
    return CLAUDE_HOME / "projects" / re.sub(r"[^A-Za-z0-9]", "-", str(root)) / "memory"


def repositories(root: Path) -> dict[str, Path]:
    found = {"project": root, "codebox": versions.codebox_repo()}
    treejev = versions.treejev_repo()
    if treejev is not None:
        found["treejev"] = treejev
    return found


def working_tree(repo: Path) -> dict | None:
    head = output_of(git(repo, "rev-parse", "HEAD"))
    index = output_of(git(repo, "rev-parse", "--git-path", "index"))
    if head is None or index is None:
        return None
    with tempfile.TemporaryDirectory(prefix="codebox-snapshot-") as folder:
        scratch_index = Path(folder) / "index"
        real_index = Path(index) if Path(index).is_absolute() else repo / index
        if real_index.is_file():
            shutil.copyfile(real_index, scratch_index)
        env = {**os.environ, "GIT_INDEX_FILE": str(scratch_index)}
        if git(repo, "add", "-A", env=env).returncode != 0:
            return None
        tree = output_of(git(repo, "write-tree", env=env))
    head_tree = output_of(git(repo, "rev-parse", "HEAD^{tree}"))
    return {"head": head, "tree": tree, "dirty": tree != head_tree}


def setup_files(root: Path) -> dict[str, Path]:
    found: dict[str, Path] = {}
    places = [(name, root / name) for name in PROJECT_SETUP]
    treejev = treejev_dir(root)
    places += [(str(treejev.relative_to(root) / name), treejev / name) for name in TREEJEV_SETUP]
    places += [(MEMORY_KEY, memory_dir(root))]
    places += [(f"{USER_KEY}/{name}", CLAUDE_HOME / name) for name in USER_FILES]
    for key, place in places:
        if place.is_file():
            found[key] = place
            continue
        if not place.is_dir():
            continue
        for file in sorted(place.rglob("*")):
            if file.is_file() and file.name not in SKIPPED_NAMES:
                found[f"{key}/{file.relative_to(place).as_posix()}"] = file
    return found


def setup_manifest(root: Path) -> dict[str, str]:
    files = setup_files(root)
    if not files:
        return {}
    listing = "".join(str(path) + "\n" for path in files.values()).encode()
    done = git(root, "hash-object", "-w", "--no-filters", "--stdin-paths", data=listing)
    if done.returncode != 0:
        return {}
    return dict(zip(files, done.stdout.decode().split()))


def manifest_id(manifest: dict[str, str]) -> str:
    return hashlib.sha1(json.dumps(manifest, sort_keys=True).encode()).hexdigest()


def pointers_path(root: Path, session: str) -> Path:
    return analyst_dir(root) / "session-data" / "snapshots" / f"{session}.jsonl"


def records(root: Path, session: str) -> list[dict]:
    path = pointers_path(root, session)
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def runtimePins(root):
    tree = versions.treejev_repo()
    if not tree:
        return {}
    registry = CLAUDE_HOME / "plugins" / "installed_plugins.json"
    try:
        plugins = json.loads(registry.read_text(encoding="utf-8"))["plugins"]
        entries = plugins.get("codebox@codebox", [])
        matching = [entry for entry in entries if entry.get("scope") == "project" and
                    Path(entry.get("projectPath", "/")).resolve() == root.resolve()]
        if not matching:
            matching = [entry for entry in entries if entry.get("scope") == "user"]
        if len(matching) != 1:
            return {}
        installed = Path(matching[0]["installPath"])
        if not (installed / versions.PLUGIN_FILE).is_file():
            return {}
        files = {str(p.relative_to(installed)): githubsink.blob_sha(p.read_bytes()) for p in installed.rglob("*")
                 if p.is_file() and ".git" not in p.parts and "__pycache__" not in p.parts and p.name not in SKIPPED_NAMES}
        return {"plugin": manifest_id(files), "bundle": githubsink.blob_sha((tree / "dist/cli.js").read_bytes()),
                "hook": githubsink.blob_sha((Path.home() / ".treejev/bin/treejev-hook").read_bytes()),
                "settings": githubsink.blob_sha((CLAUDE_HOME / "settings.json").read_bytes())}
    except (KeyError, ValueError, TypeError, OSError):
        return {}


def capture(root: Path) -> dict:
    trees = {name: working_tree(repo) for name, repo in repositories(root).items()}
    manifest = setup_manifest(root)
    return {"captured_at": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z"),
            "repos": {name: tree for name, tree in trees.items() if tree is not None}, "manifest": manifest, "runtime": runtimePins(root)}


def patch_of(repo: Path, tree: dict) -> bytes | None:
    if not tree["dirty"] or not tree["tree"]:
        return None
    done = git(repo, "diff", "--binary", "--full-index", tree["head"], tree["tree"])
    return done.stdout if done.returncode == 0 and done.stdout else None


def blobs_of(repo: Path, shas: list[str]) -> dict[str, bytes]:
    request = "".join(sha + "\n" for sha in shas).encode()
    done = git(repo, "cat-file", "--batch", data=request)
    found, position = {}, 0
    output = done.stdout
    for sha in shas:
        end = output.index(b"\n", position)
        header = output[position:end].split()
        if len(header) < 3:
            position = end + 1
            continue
        size = int(header[2])
        found[sha] = output[end + 1:end + 1 + size]
        position = end + 2 + size
    return found


def upload(root: Path, session: str, captured: dict) -> bool:
    settings = sessiondata.read_settings(root)
    places = repositories(root)
    pointer = {"session": session, "captured_at": captured["captured_at"], "repos": {}, "manifest": None, "runtime": captured.get("runtime", {})}
    for name, tree in captured["repos"].items():
        patch = patch_of(places[name], tree) if name in places else None
        patch_id = githubsink.blob_sha(patch) if patch else None
        too_large = patch is not None and len(patch) > githubsink.MAX_FILE_BYTES
        if patch and not too_large and settings.get("github"):
            githubsink.put_file(settings, f"{PATCHES_FOLDER}/{patch_id}.patch", patch)
        pointer["repos"][name] = {"head": tree["head"], "dirty": tree["dirty"], "patch": None if too_large else patch_id,
                                  "patch_bytes": len(patch) if patch else 0}
    manifest = captured["manifest"]
    if manifest:
        pointer["manifest"] = manifest_id(manifest)
        for sha, data in blobs_of(root, sorted(set(manifest.values()))).items():
            if settings.get("github"):
                githubsink.put_file(settings, f"{BLOBS_FOLDER}/{sha[:2]}/{sha}", data)
        if settings.get("github"):
            githubsink.put_file(settings, f"{MANIFESTS_FOLDER}/{pointer['manifest']}.json", json.dumps(manifest, indent=1, sort_keys=True) + "\n")
    local = pointers_path(root, session)
    local.parent.mkdir(parents=True, exist_ok=True)
    with local.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(pointer) + "\n")
    if not settings.get("github"):
        return True
    githubsink.put_file(settings, f"{POINTERS_FOLDER}/{session}.jsonl", local.read_text(encoding="utf-8"))
    return githubsink.finish(settings, f"snapshot {session[:8]}", session)


def cmd_hook(args) -> int:
    if replaying():
        return 0
    try:
        payload = json.loads(sys.stdin.read() or "{}")
    except ValueError:
        payload = {}
    session = payload.get("session_id")
    root = Path(os.environ.get("TREEJEV_PROJECT_DIR") or payload.get("cwd") or os.getcwd()).resolve()
    if not session:
        return 0
    captured = capture(root)
    handoff = Path(tempfile.mkstemp(prefix="codebox-snapshot-", suffix=".json")[1])
    handoff.write_text(json.dumps(captured), encoding="utf-8")
    command = [sys.executable, "-m", "treeval.snapshot", "upload", "--root", str(root), "--session", session, "--captured", str(handoff)]
    env = {**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1]) + os.pathsep + os.environ.get("PYTHONPATH", "")}
    subprocess.Popen(command, cwd=str(root), env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    return 0


def cmd_upload(args) -> int:
    handoff = Path(args.captured)
    captured = json.loads(handoff.read_text(encoding="utf-8"))
    handoff.unlink(missing_ok=True)
    return 0 if upload(Path(args.root), args.session, captured) else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="snapshot")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("hook").set_defaults(handler=cmd_hook)
    upload_command = commands.add_parser("upload")
    upload_command.add_argument("--root", required=True)
    upload_command.add_argument("--session", required=True)
    upload_command.add_argument("--captured", required=True)
    upload_command.set_defaults(handler=cmd_upload)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.handler(args)


if __name__ == "__main__":
    sys.exit(main())
