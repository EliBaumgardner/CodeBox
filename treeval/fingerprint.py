"""Git-diff and turn fingerprinting plus post-fix outcome tracking."""

from __future__ import annotations

import datetime
import json
import re
import subprocess
from pathlib import Path

from treeval.ledger_store import append, make_row, stamp

FINGERPRINT_MIN_LENGTH = 16


def fingerprint_dir(values: dict) -> Path:
    return Path(values["ledger"]).parent / "fingerprints"


def added_lines(lines: list[str]) -> list[str]:
    kept = []
    for line in lines:
        text = line.strip()
        if len(text) >= FINGERPRINT_MIN_LENGTH and text not in kept:
            kept.append(text)
    return kept


def write_fingerprint(values: dict, key: str, subject: str, files: list[str], lines: list[str]) -> Path | None:
    kept = added_lines(lines)
    if not kept:
        return None
    folder = fingerprint_dir(values)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{key}.json"
    path.write_text(json.dumps({"key": key, "subject": subject, "date": stamp(), "files": sorted(set(files)), "lines": kept}), encoding="utf-8")
    return path


def run_fingerprint(values: dict, key: str, subject: str, before: Path, sources: str) -> Path | None:
    result = subprocess.run(["git", "diff", "--no-index", "-U0", "--", str(before / sources), sources],
                            cwd=values["root"], capture_output=True, text=True)
    files, lines = [], []
    for line in result.stdout.splitlines():
        if line.startswith("+++ "):
            name = line[4:].removeprefix("b/")
            if name != "/dev/null":
                files.append(name)
        elif line.startswith("+"):
            lines.append(line[1:])
    return write_fingerprint(values, key, subject, files, lines)


def written_this_turn(transcript: str, root: Path) -> set[str] | None:
    try:
        entries = [json.loads(line) for line in Path(transcript).read_text(encoding="utf-8").splitlines() if line.strip()]
    except (OSError, ValueError):
        return None
    prompts = [index for index, entry in enumerate(entries)
               if entry.get("type") == "user" and isinstance(entry.get("message", {}).get("content"), str)]
    start = prompts[-1] if prompts else 0
    pattern = re.compile(r"Source/[\w./-]+")
    written: set[str] = set()
    for entry in entries[start:]:
        if entry.get("type") != "assistant" or entry.get("isSidechain"):
            continue
        for block in entry.get("message", {}).get("content", []) or []:
            if not isinstance(block, dict) or block.get("type") != "tool_use":
                continue
            tool_input = block.get("input", {})
            if block.get("name") in ("Edit", "Write", "MultiEdit"):
                path = str(tool_input.get("file_path", "")).removeprefix(str(root) + "/")
                if path.startswith("Source/"):
                    written.add(path)
            elif block.get("name") == "Bash" and re.search(r"refactor\.\w+", tool_input.get("command", "")):
                command = tool_input.get("command", "")
                written.update(pattern.findall(command))
                for word in command.split():
                    candidate = Path(word.strip("'\""))
                    if candidate.is_file() and candidate.stat().st_size < 1_000_000:
                        written.update(pattern.findall(candidate.read_text(encoding="utf-8", errors="replace")))
    return written


def turn_fingerprint(values: dict, turn_file: str, session: str, written: set[str] | None) -> Path | None:
    try:
        turn = json.loads(Path(turn_file).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    turn_values = turn.get("values", {})
    mode = turn_values.get("mode", "")
    if mode not in ("code", "deep"):
        return None
    scope = Path(__file__).resolve().parents[1] / "bin" / "turn-scope.sh"
    result = subprocess.run([str(scope), "--added", session], cwd=values["root"], capture_output=True, text=True)
    by_file: dict[str, list[int]] = {}
    for entry in result.stdout.splitlines():
        name, _, number = entry.rpartition(":")
        if name.startswith("Source/") and number.isdigit() and (written is None or name in written):
            by_file.setdefault(name, []).append(int(number))
    lines = []
    for name, numbers in by_file.items():
        path = values["root"] / name
        if path.is_file():
            text = path.read_text(encoding="utf-8", errors="replace").splitlines()
            lines.extend(text[number - 1] for number in numbers if 0 < number <= len(text))
    size = turn_values.get("size") or "unsized"
    key = f"turn-{session}-{turn.get('turn', 0)}"
    return write_fingerprint(values, key, f"route:{mode}/{size}", list(by_file), lines)


def removed_by_commits(root: Path, since: datetime.datetime, until: datetime.datetime, files: list[str]) -> dict[str, set[str]]:
    result = subprocess.run(["git", "log", f"--since={since.isoformat()}", f"--until={until.isoformat()}", "-p", "-U0",
                             "--format=commit %h", "--", *files], cwd=root, capture_output=True, text=True)
    removed: dict[str, set[str]] = {}
    commit = ""
    for line in result.stdout.splitlines():
        if line.startswith("commit "):
            commit = line[7:].strip()
        elif line.startswith("-") and not line.startswith("---"):
            removed.setdefault(line[1:].strip(), set()).add(commit)
    return removed


def record_outcomes(values: dict, rows: list[dict]) -> list[dict]:
    folder = fingerprint_dir(values)
    if not folder.is_dir():
        return []
    done = {row.get("unit") for row in rows if row["kind"] == "outcome"}
    window = datetime.timedelta(days=values["postfix_days"])
    now = datetime.datetime.now().astimezone()
    written = []
    for path in sorted(folder.glob("*.json")):
        key = path.stem
        if key in done:
            continue
        mark = json.loads(path.read_text(encoding="utf-8"))
        start = datetime.datetime.fromisoformat(mark["date"])
        if start + window > now:
            continue
        removed = removed_by_commits(values["root"], start, start + window, mark["files"])
        commits = sorted({commit for line in mark["lines"] for commit in removed.get(line, ())})
        label = "re-edited" if commits else "held"
        written.append(make_row("outcome", mark["subject"], label, unit=key, source="outcome", session="outcomes",
                                evidence=" ".join(commits), note=f"{len(mark['lines'])} added lines checked over {values['postfix_days']} days"))
    if written:
        append(values["ledger"], written)
    return written


def outcomes_due_today(values: dict) -> bool:
    marker = Path(values["ledger"]).parent / ".outcomes-checked"
    today = datetime.date.today().isoformat()
    if marker.is_file() and marker.read_text(encoding="utf-8").strip() == today:
        return False
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text(today, encoding="utf-8")
    return True
