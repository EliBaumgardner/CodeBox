"""Claude session transcript loading, prefix slicing, forking, and turn-record extraction."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from treeval import githubsink, promptrows, snapshot

TRANSCRIPTS_FOLDER = "transcripts"
OUTPUT_CHARACTERS = 2000
TREEJEV_SESSIONS = Path.home() / ".treejev" / "sessions"


def mangled(path: Path) -> str:
    return snapshot.memory_dir(path).parent.name


def prefix_records(transcript: list[dict], index: int) -> list[dict] | None:
    window = next((window for window in promptrows.windows_of(transcript) if window["index"] == index), None)
    if window is None:
        return None
    wanted = window["record"].get("uuid")
    position = next((position for position, record in enumerate(transcript) if record.get("uuid") == wanted), None)
    return None if position is None else transcript[:position]


def transcript_of(settings: dict, root: Path, session: str) -> list[dict]:
    raw = githubsink.read_file(settings, f"{TRANSCRIPTS_FOLDER}/{session}.jsonl")
    if raw is None:
        local = snapshot.CLAUDE_HOME / "projects" / mangled(root) / f"{session}.jsonl"
        raw = local.read_bytes() if local.is_file() else b""
    records = []
    for line in raw.decode("utf-8", "replace").splitlines():
        try:
            records.append(json.loads(line))
        except ValueError:
            continue
    return records


def forked_transcript(records: list[dict], root: Path, worktree: Path, session: str) -> str:
    lines = []
    for record in records:
        moved = {**record, "sessionId": session}
        if isinstance(record.get("cwd"), str) and record["cwd"].startswith(str(root)):
            moved["cwd"] = str(worktree) + record["cwd"][len(str(root)):]
        lines.append(json.dumps(moved, ensure_ascii=False))
    return "".join(line + "\n" for line in lines)


def turn_messages(transcript_file: Path, prompt: str) -> str:
    if not transcript_file.is_file():
        return ""
    records = [json.loads(line) for line in transcript_file.read_text(encoding="utf-8").splitlines() if line.strip()]
    starts = [index for index, record in enumerate(records) if record.get("type") == "user" and (record.get("message") or {}).get("content") == prompt]
    if not starts:
        return ""
    texts = []
    for record in records[starts[-1] + 1:]:
        if record.get("type") != "assistant":
            continue
        for block in (record.get("message") or {}).get("content") or []:
            if isinstance(block, dict) and block.get("type") == "text" and block.get("text", "").strip():
                texts.append(block["text"].strip())
    return "\n\n---\n\n".join(texts)


def turn_record(session: str) -> dict | None:
    found = next(TREEJEV_SESSIONS.glob(f"*/{session}/turn.json"), None)
    if found is None:
        return None
    record = json.loads(found.read_text(encoding="utf-8"))
    shutil.rmtree(found.parent, ignore_errors=True)
    steps = record.get("steps") or {}
    return {"steps_failed": {name: str(step.get("reason") or "")[:OUTPUT_CHARACTERS] for name, step in steps.items() if step.get("status") == "failed"},
            "steps_blocked": [name for name, step in steps.items() if step.get("status") == "blocked"]}
