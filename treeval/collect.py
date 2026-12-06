"""The collector: everything a session produces goes to the session-data hub, the private GitHub repository, without anyone asking.

TreeJev's flow calls `session-data stop` at every Stop. It returns at once and starts `run` in the background, so the
turn is never slowed and a network that is down never blocks anything. `run` does two things for the current session:

    per-prompt rows   one row per owner prompt (see promptrows.py) replaces the session's file under
                      `per-prompt/by-session/` in the hub and the merged table `per-prompt/prompts.jsonl` is rebuilt
                      from those files; a summary of the session replaces `session-summaries/<session>.json`. The labels on
                      the rows come from the ledger, which lives in the hub (ledger.py)
    files and folders each item in `artifacts` below goes to its place in the hub (transcript, subagent logs, TreeJev
                      turn records, analyst runs, delegate-build runs, delegation log, fingerprints, token collections)

Nothing is copied to a second place: githubsink.py records where each item is and writes one commit at the end of the run
(unchanged files skipped) and pushes it. An item that could not be committed is left for the next run (`sent.json`
remembers what was delivered). `backfill` builds the rows of every earlier session from what is saved. Where the hub is
is `[session_data]` in `.claude/research.toml`; a new kind of data is one more entry in `artifacts`.

    session-data stop                       at Stop, reading the hook payload on stdin
    session-data run [--transcript PATH]    collect now, in the foreground
    session-data backfill [--session ID] [--files]
    session-data github-init                create the private repository and its local bare repository
    session-data snapshot                   at UserPromptSubmit: save the state the prompt arrived in (snapshot.py)

Nothing is collected when CODEBOX_REPLAY is set, since a replayed session is an evaluation and not the owner's work.
"""

from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Iterator

from treeval import githubsink, ledger, promptrows, sessiondata, snapshot
from treeval.projectfolders import analyst_dir


CLAUDE_PROJECTS = Path.home() / ".claude" / "projects"
TREEJEV_SESSIONS = Path.home() / ".treejev" / "sessions"
SCRATCHPAD_ROOTS = (Path("/private/tmp"), Path("/tmp"))
ROWS_FOLDER = "per-prompt/by-session"
ROWS_TABLE = "per-prompt/prompts.jsonl"


def root_of() -> Path:
    return ledger.project_root(argparse.Namespace(root=None))


def state_dir(root: Path) -> Path:
    folder = analyst_dir(root) / "session-data"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def transcript_folder(root: Path, transcript: Path | None) -> Path:
    if transcript is not None:
        return transcript.parent
    return CLAUDE_PROJECTS / re.sub(r"[^A-Za-z0-9]", "-", str(root))


def treejev_dir_of(session: str) -> Path | None:
    return next(TREEJEV_SESSIONS.glob(f"*/{session}"), None)


def labels_of(values: dict) -> dict[str, dict]:
    return {row["unit"]: row for row in ledger.load(values["ledger"]) if row.get("kind") == "turn" and row.get("unit")}


def read_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def digest(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()


def deliver(settings: dict, sent: dict, relative: str, text: str, merge: tuple[str, str, str] | None = None) -> bool:
    if sent.get(relative) == digest(text):
        return True
    if not githubsink.put_file(settings, relative, text, merge):
        return False
    sent[relative] = digest(text)
    return True


def collect_session(root: Path, settings: dict, values: dict, transcript: Path, live: bool, sent: dict) -> list[str]:
    session = transcript.stem
    folder = state_dir(root)
    rows_path = folder / "per-prompt" / f"{session}.jsonl"
    previous = {row["id"]: row for row in map(json.loads, rows_path.read_text(encoding="utf-8").splitlines())} if rows_path.is_file() else {}
    rows, unlinked = promptrows.rows_of_session(transcript, root, labels_of(values), treejev_dir_of(session), previous, live)
    if not rows:
        return []
    text = "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows)
    summary = json.dumps(promptrows.summary_of(session, rows, unlinked), ensure_ascii=False, indent=2) + "\n"
    rows_path.parent.mkdir(parents=True, exist_ok=True)
    rows_path.write_text(text, encoding="utf-8")
    (folder / "summaries").mkdir(exist_ok=True)
    (folder / "summaries" / f"{session}.json").write_text(summary, encoding="utf-8")
    unsent = []
    if not deliver(settings, sent, f"{ROWS_FOLDER}/{session}.jsonl", text, (ROWS_FOLDER, "*.jsonl", ROWS_TABLE)):
        unsent.append(f"per-prompt rows of {session}")
    if not deliver(settings, sent, f"session-summaries/{session}.json", summary):
        unsent.append(f"summary of {session}")
    return unsent


def scratchpad_runs(session: str) -> Iterator[Path]:
    seen = set()
    for base in SCRATCHPAD_ROOTS:
        for run in sorted(base.glob(f"claude-*/*/{session}/scratchpad/analyst-*")):
            if run.resolve() not in seen:
                seen.add(run.resolve())
                yield run


def artifacts(root: Path, session: str | None, folder: Path | None) -> Iterator[tuple[str, Path, str, tuple[str, ...]]]:
    analyst = analyst_dir(root)
    yield "delegation log", analyst / "delegation.tsv", "delegation/delegation.tsv", ()
    yield "delegate-build runs", Path(os.environ.get("TMPDIR", "/tmp")) / "codebox-delegate", "delegation/runs", ("before",)
    yield "fingerprints", analyst / "evals" / "fingerprints", "eval/fingerprints", ()
    yield "token collections", analyst / "TokenUsage", "token-usage", ()
    if session is None:
        return
    treejev = treejev_dir_of(session)
    if treejev is not None:
        yield "treejev turn records", treejev, f"treejev-turn-records/{treejev.parent.name}/{session}", ()
    if folder is not None:
        yield "transcript", folder / f"{session}.jsonl", f"transcripts/{session}.jsonl", ()
        yield "subagent logs", folder / session, f"transcripts/{session}", ("memory",)
    for run in scratchpad_runs(session):
        yield f"analyst run {run.name}", run, f"analyst-runs/{session}/{run.name}", ()


def collect_files(root: Path, settings: dict, session: str | None, folder: Path | None) -> list[str]:
    return [name for name, local, relative, excludes in artifacts(root, session, folder)
            if local.exists() and not githubsink.copy_tree(settings, local, relative, excludes)]


def collect(root: Path, transcript: Path | None, live: bool, sessions: list[str] | None = None, files: bool = True) -> list[str]:
    values = ledger.settings(root)
    settings = sessiondata.read_settings(root)
    if not settings.get("github"):
        return []
    folder = transcript_folder(root, transcript)
    state = state_dir(root)
    sent = read_json(state / "sent.json", {})
    chosen = [folder / f"{session}.jsonl" for session in sessions] if sessions else [transcript] if transcript else sorted(folder.glob("*.jsonl"))
    unsent: list[str] = []
    for path in chosen:
        if path.is_file():
            unsent += collect_session(root, settings, values, path, live and path == transcript, sent)
    current = transcript.stem if transcript else None
    if files:
        for session in ([current] if current else [path.stem for path in chosen if path.is_file()]):
            unsent += collect_files(root, settings, session, folder)
    else:
        unsent += collect_files(root, settings, None, folder)
    if githubsink.finish(settings, f"session {current[:8]}" if current else "backfill", current):
        (state / "sent.json").write_text(json.dumps(sent), encoding="utf-8")
    else:
        unsent.append("commit and push")
    return unsent


def log_result(root: Path, unsent: list[str], seconds: float) -> None:
    line = f"{time.strftime('%Y-%m-%dT%H:%M:%S%z')} collected in {seconds:.1f}s; unsent: {', '.join(unsent) or 'none'}\n"
    (state_dir(root) / "collect.log").open("a", encoding="utf-8").write(line)


def run_locked(root: Path, transcript: Path | None, live: bool, sessions: list[str] | None = None, files: bool = True) -> int:
    with open(state_dir(root) / "collect.lock", "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return 0
        started = time.time()
        unsent = collect(root, transcript, live, sessions, files)
        log_result(root, unsent, time.time() - started)
    return 0


def cmd_stop(args) -> int:
    if snapshot.replaying():
        return 0
    try:
        payload = json.loads(sys.stdin.read() or "{}")
    except ValueError:
        payload = {}
    transcript = payload.get("transcript_path")
    if not transcript:
        return 0
    command = [sys.executable, "-m", "treeval.collect", "run", "--transcript", transcript, "--live"]
    env = {**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1]) + os.pathsep + os.environ.get("PYTHONPATH", "")}
    subprocess.Popen(command, cwd=str(root_of()), env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    return 0


def cmd_run(args) -> int:
    return run_locked(root_of(), Path(args.transcript) if args.transcript else None, args.live)


def cmd_backfill(args) -> int:
    return run_locked(root_of(), None, False, args.session or None, args.files)


def cmd_github_init(args) -> int:
    settings = sessiondata.read_settings(root_of())
    repository = githubsink.repository_of(settings)
    seen = subprocess.run(["gh", "repo", "view", repository, "--json", "isPrivate", "-q", ".isPrivate"], capture_output=True, text=True)
    if seen.returncode != 0:
        made = subprocess.run(["gh", "repo", "create", repository, "--private", "--description", "AI session data for SequenceTree: per-prompt table, transcripts, evals"])
        if made.returncode != 0:
            return 1
    elif seen.stdout.strip() != "true":
        print(f"github-init: {repository} exists and is not private; refusing to use it", file=sys.stderr)
        return 1
    return 0 if githubsink.ensure_clone(settings) is not None else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="session-data")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("stop").set_defaults(handler=cmd_stop)
    run = commands.add_parser("run")
    run.add_argument("--transcript")
    run.add_argument("--live", action="store_true")
    run.set_defaults(handler=cmd_run)
    backfill = commands.add_parser("backfill")
    backfill.add_argument("--session", action="append")
    backfill.add_argument("--files", action="store_true")
    backfill.set_defaults(handler=cmd_backfill)
    commands.add_parser("github-init").set_defaults(handler=cmd_github_init)
    commands.add_parser("snapshot").set_defaults(handler=snapshot.cmd_hook)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.handler(args)


if __name__ == "__main__":
    sys.exit(main())
