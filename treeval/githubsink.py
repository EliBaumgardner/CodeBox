"""The `github` sink: the session-data hub kept in a private GitHub repository, with no second copy of the data on this machine.

    [session_data]
    github       = "EliBaumgardner/SequenceTree-ai-data"
    github_clone = "~/.sessiondata/SequenceTree-ai-data.git"      (optional; this is the default)

The local repository is a bare, shallow, blobless clone (`--depth=1 --filter=blob:none`): the last commit and its trees,
about half a megabyte, with no history and no file contents; `read_blobs` fetches only the contents it is asked for. It
exists only while a run needs it: `finish` deletes it once GitHub holds every local commit, so the data never
accumulates on this machine, and the next run clones it again in under a second. The lock and the push stamp sit beside
it in `~/.sessiondata`, so they outlive the clone. A sink call only records which file
(or text) goes to `<project>/<relative>` (a folder that holds a git repository of its own is not session data and is skipped); nothing is read or copied yet. `finish`, called once at the end of each collector
run, reads each recorded file from where it already lives, skips every file whose content is what the last commit already
holds, and writes the rest into one commit with `git fast-import`, then pushes. Nothing is redacted. A commit
that cannot be pushed stays in the repository, which is then kept, and goes out with the next push, so a missing network
loses nothing. Every reader and writer takes the lock before it opens the clone, so a collector run and a ledger append
never write at once and no reader finds the clone deleted under it. `read_rows` is how the eval
ledger is read: the ledger lives in the repository (`<project>/eval/ledger.jsonl`) and nowhere on this machine.
`read_file` reads any other file of the project's part of the hub (the per-prompt table, a transcript, a snapshot).
`remove_folder` takes a folder out of the hub in the next commit (its files stay in the history).

Commit messages have one format, built here and nowhere else:

    <label>: <area> +<added> ~<changed>[ -<removed>], ...                 subject; at most three areas, then "and N more"
                                                                         (areas: eval, per-prompt, session-summaries,
                                                                         transcripts, treejev-turn-records, analyst-runs,
                                                                         delegation, token-usage, docs)
    <blank line>
    session: <session id>                                                only when the run was for one session
    areas:                                                               one line per area with its file counts

`<label>` is `session <first 8 characters of the id>` for a Stop, `backfill` for a run over earlier sessions and `eval` for
ledger rows filed between Stops.
"""

from __future__ import annotations

import fcntl
import fnmatch
import hashlib
import json
import shutil
import subprocess
import time
from pathlib import Path


DEFAULT_CLONE_FOLDER = Path.home() / ".sessiondata"
GIT_SECONDS = 120
PUSH_SECONDS = 1800
LOCK_SECONDS = 180
MAX_FILE_BYTES = 95 * 1024 * 1024
PUSH_INTERVAL_SECONDS = 12
SUBJECT_AREAS = 3
AREAS = ("eval", "per-prompt", "session-summaries", "snapshots", "config", "replay", "transcripts", "treejev-turn-records", "analyst-runs", "delegation",
         "token-usage", "docs")
BRANCH = "refs/heads/main"
REMOTE_BRANCH = "refs/remotes/origin/main"
SAFE_PATH_CHARACTERS = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789._/@+=,-")
STAMP = "sessiondata-pushed"
LOCK = "sessiondata.lock"

pending: dict[str, Path | bytes | None] = {}
merges: list[tuple[str, str, str]] = []
removals: list[str] = []


def repository_of(settings: dict) -> str | None:
    return settings.get("github")


def clone_of(settings: dict) -> Path:
    configured = settings.get("github_clone")
    if configured:
        return Path(configured).expanduser()
    return DEFAULT_CLONE_FOLDER / f"{repository_of(settings).split('/')[-1]}.git"


def git(clone: Path, *args: str, seconds: int = GIT_SECONDS, stdin: bytes | None = None) -> subprocess.CompletedProcess:
    command = ["git", "-C", str(clone), *args]
    try:
        return subprocess.run(command, input=stdin, capture_output=True, timeout=seconds)
    except (OSError, subprocess.TimeoutExpired) as error:
        return subprocess.CompletedProcess(command, 1, b"", str(error).encode())


def ensure_clone(settings: dict) -> Path | None:
    if not repository_of(settings):
        return None
    clone = clone_of(settings)
    if (clone / "HEAD").is_file():
        return clone
    clone.parent.mkdir(parents=True, exist_ok=True)
    try:
        done = subprocess.run(["gh", "repo", "clone", repository_of(settings), str(clone), "--", "--bare", "--depth=1", "--filter=blob:none"],
                              capture_output=True, timeout=PUSH_SECONDS)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if done.returncode != 0:
        return None
    git(clone, "config", "remote.origin.fetch", "+refs/heads/*:refs/remotes/origin/*")
    git(clone, "fetch", "-q", "origin")
    return clone


class Locked:
    def __init__(self, clone: Path):
        self.path = clone.parent / LOCK

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.handle = open(self.path, "w")
        deadline = time.time() + LOCK_SECONDS
        while True:
            try:
                fcntl.flock(self.handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return self
            except OSError:
                if time.time() > deadline:
                    self.handle.close()
                    raise
                time.sleep(0.5)

    def __exit__(self, *exc):
        self.handle.close()


def repo_path(settings: dict, relative: str) -> str:
    return f"{settings['project']}/{relative}"


def put_file(settings: dict, relative: str, text: str | bytes, merge: tuple[str, str, str] | None = None) -> bool:
    pending[repo_path(settings, relative)] = text if isinstance(text, bytes) else text.encode("utf-8")
    if merge:
        merges.append(tuple(repo_path(settings, part) if index != 1 else part for index, part in enumerate(merge)))
    return True


def copy_tree(settings: dict, local: Path, relative: str, excludes: tuple[str, ...] = ()) -> bool:
    if local.is_file():
        pending[repo_path(settings, relative)] = local
        return True
    nested = [found.parent for found in local.rglob(".git")]
    for file in local.rglob("*"):
        inside = file.relative_to(local).parts
        skipped = any(name in inside for name in excludes) or file.name == ".DS_Store" or any(folder in file.parents for folder in nested)
        if file.is_file() and not skipped:
            pending[repo_path(settings, relative) + "/" + "/".join(inside)] = file
    return True


def remove_folder(settings: dict, relative: str) -> bool:
    removals.append(repo_path(settings, relative))
    return True


def tree_of(clone: Path) -> dict[str, str]:
    listing = git(clone, "ls-tree", "-r", "-z", BRANCH).stdout.decode("utf-8", "surrogateescape")
    tree = {}
    for entry in listing.split("\0"):
        if "\t" in entry:
            header, path = entry.split("\t", 1)
            tree[path] = header.split()[2]
    return tree


def read_blobs(clone: Path, shas: list[str]) -> dict[str, bytes]:
    if not shas:
        return {}
    present = set(git(clone, "cat-file", "--batch-check=%(objectname)", "--batch-all-objects", "--unordered").stdout.decode().split())
    missing = sorted(set(shas) - present)
    if missing:
        git(clone, "-c", "fetch.negotiationAlgorithm=noop", "fetch", "-q", "--no-tags", "--no-write-fetch-head", "--recurse-submodules=no",
            "--filter=blob:none", "--stdin", "origin", stdin="".join(sha + "\n" for sha in missing).encode(), seconds=PUSH_SECONDS)
    request = "".join(sha + "\n" for sha in shas).encode()
    output = subprocess.run(["git", "-C", str(clone), "cat-file", "--batch"], input=request, capture_output=True, timeout=GIT_SECONDS).stdout
    blobs, position = {}, 0
    for sha in shas:
        end = output.index(b"\n", position)
        size = int(output[position:end].split()[2])
        blobs[sha] = output[end + 1:end + 1 + size]
        position = end + 2 + size
    return blobs


def merged_tables(clone: Path, tree: dict[str, str]) -> None:
    for folder, pattern, table in merges:
        names = sorted({path for path in list(tree) + list(pending) if path.startswith(folder + "/") and fnmatch.fnmatch(path.rsplit("/", 1)[-1], pattern)})
        stored = read_blobs(clone, [tree[name] for name in names if name not in pending and name in tree])
        parts = []
        for name in names:
            source = pending.get(name)
            parts.append(source if isinstance(source, bytes) else source.read_bytes() if source is not None else stored[tree[name]])
        pending[table] = b"".join(parts)
    merges.clear()


def content_of(source: Path | bytes) -> bytes | None:
    try:
        raw = source if isinstance(source, bytes) else source.read_bytes()
    except OSError:
        return None
    if len(raw) > MAX_FILE_BYTES:
        return None
    return raw


def blob_sha(data: bytes) -> str:
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def area_of(path: str) -> str:
    parts = path.split("/")
    return parts[1] if len(parts) > 2 else "docs"


def describe(label: str, changes: list[tuple[str, str]], session: str | None) -> str:
    counts: dict[str, list[int]] = {}
    for status, path in changes:
        entry = counts.setdefault(area_of(path), [0, 0, 0])
        entry["AMD".index(status)] += 1
    ordered = sorted(counts, key=lambda area: (AREAS.index(area) if area in AREAS else len(AREAS), area))
    named = [f"{area} +{counts[area][0]} ~{counts[area][1]}" + (f" -{counts[area][2]}" if counts[area][2] else "") for area in ordered]
    subject = f"{label}: {', '.join(named[:SUBJECT_AREAS])}" + (f" and {len(named) - SUBJECT_AREAS} more" if len(named) > SUBJECT_AREAS else "")
    body = [f"session: {session}"] if session else []
    body += ["areas:"] + [f"  {area}: +{counts[area][0]} ~{counts[area][1]}" + (f" -{counts[area][2]}" if counts[area][2] else "") for area in ordered]
    return subject + "\n\n" + "\n".join(body) + "\n"


def fast_import_path(path: str) -> str:
    if all(character in SAFE_PATH_CHARACTERS for character in path):
        return path
    quoted = "".join(chr(byte) if 32 <= byte < 127 and chr(byte) not in '"\\' else f"\\{byte:03o}" for byte in path.encode("utf-8", "surrogateescape"))
    return f'"{quoted}"'


def identity(clone: Path) -> str:
    name = git(clone, "config", "--get", "user.name").stdout.decode().strip() or "session-data"
    email = git(clone, "config", "--get", "user.email").stdout.decode().strip() or "session-data@localhost"
    return f"{name} <{email}>"


def write_commit(clone: Path, message: str, changed: list[str], files: dict[str, Path | bytes]) -> bool:
    parent = git(clone, "rev-parse", "-q", "--verify", BRANCH).stdout.decode().strip()
    encoded = message.encode("utf-8")
    process = subprocess.Popen(["git", "-C", str(clone), "fast-import", "--quiet"], stdin=subprocess.PIPE)
    process.stdin.write(f"commit {BRANCH}\ncommitter {identity(clone)} {int(time.time())} +0000\ndata {len(encoded)}\n".encode() + encoded + b"\n")
    if parent:
        process.stdin.write(f"from {parent}\n".encode())
    for path in changed:
        if files[path] is None:
            process.stdin.write(f"D {fast_import_path(path)}\n".encode())
            continue
        data = content_of(files[path])
        process.stdin.write(f"M 100644 inline {fast_import_path(path)}\ndata {len(data)}\n".encode() + data + b"\n")
    process.stdin.close()
    return process.wait() == 0


def ahead_of_remote(clone: Path) -> bool:
    count = git(clone, "rev-list", "--count", f"{REMOTE_BRANCH}..{BRANCH}")
    return count.returncode != 0 or int(count.stdout.strip() or 0) > 0


def throttle(clone: Path) -> None:
    try:
        wait = float((clone.parent / STAMP).read_text()) + PUSH_INTERVAL_SECONDS - time.time()
    except (OSError, ValueError):
        wait = 0
    if wait > 0:
        time.sleep(wait)


def push(clone: Path) -> bool:
    if not ahead_of_remote(clone):
        return True
    throttle(clone)
    done = git(clone, "-c", "http.postBuffer=524288000", "push", "-q", "origin", f"{BRANCH}:{BRANCH}", seconds=PUSH_SECONDS)
    (clone.parent / STAMP).write_text(str(time.time()))
    return done.returncode == 0


def commit_files(settings: dict, clone: Path, files: dict[str, Path | bytes], label: str, session: str | None, push_now: bool) -> bool:
    tree = tree_of(clone)
    changes, changed = [], []
    for path in sorted(files):
        if files[path] is None:
            if path in tree:
                changes.append(("D", path))
                changed.append(path)
            continue
        data = content_of(files[path])
        if data is None or tree.get(path) == blob_sha(data):
            continue
        changes.append(("M" if path in tree else "A", path))
        changed.append(path)
    if changed and not write_commit(clone, describe(label, changes, session), changed, files):
        return False
    return push(clone) if push_now else True


def send_rows(rows: list[dict], settings: dict) -> bool:
    if not repository_of(settings):
        return False
    path = repo_path(settings, "eval/ledger.jsonl")
    try:
        with Locked(clone_of(settings)):
            clone = ensure_clone(settings)
            if clone is None:
                return False
            sha = tree_of(clone).get(path)
            earlier = read_blobs(clone, [sha])[sha] if sha else b""
            added = "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows).encode("utf-8")
            return commit_files(settings, clone, {path: earlier + added}, "eval", None, False)
    except OSError:
        return False


def read_rows(settings: dict) -> list[dict]:
    raw = read_file(settings, "eval/ledger.jsonl") or b""
    return [json.loads(line) for line in raw.decode("utf-8").splitlines() if line.strip()]


def read_file(settings: dict, relative: str) -> bytes | None:
    if not repository_of(settings):
        raise OSError("the session-data repository is not available")
    with Locked(clone_of(settings)):
        clone = ensure_clone(settings)
        if clone is None:
            raise OSError("the session-data repository is not available")
        sha = tree_of(clone).get(repo_path(settings, relative))
        if sha is None:
            return None
        return read_blobs(clone, [sha])[sha]


def finish(settings: dict, label: str, session: str | None = None) -> bool:
    if not repository_of(settings):
        return False
    try:
        with Locked(clone_of(settings)):
            clone = ensure_clone(settings)
            if clone is None:
                return False
            tree = tree_of(clone)
            merged_tables(clone, tree)
            for folder in removals:
                pending.update({path: None for path in tree if path.startswith(folder + "/")})
            files = dict(pending)
            done = commit_files(settings, clone, files, label, session, True)
            if done and not ahead_of_remote(clone):
                shutil.rmtree(clone)
    except OSError:
        return False
    pending.clear()
    removals.clear()
    return done
