"""One row per owner prompt, rebuilt from the saved session data, and one summary per session.

Sources, all written by Claude Code and TreeJev: the session transcript (`<session>.jsonl`), its subagent logs
(`<session>/subagents/agent-<id>.jsonl` with `.meta.json`), TreeJev's turn records (`turn.json`, `history/*.json`) and the
`turn` rows of the eval ledger. The same code builds the rows live at Stop and from past sessions, so a row says which
(`origin`) and lists in `missing` every field its data could not give. A row holds:

    id, session, index, started_at, ended_at, prompt, prompt_source, response, response_ms (Claude Code's own turn
    duration), wall_ms (prompt to last record), claude_code (version), models (calls per model), tokens (input, output,
    thinking, cache_read, cache_write, cache_write_5m, cache_write_1h, calls), subagents (one entry each: agent id, type,
    description, models, tokens, wall_ms), treejev (turn number, failed and blocked steps), label (0/1, note, source),
    versions (see versions.py), snapshot (the pointer record snapshot.py saved when the prompt arrived: each repository's
    head, dirty flag and patch id, and the agent-setup manifest id; null when none was saved), origin, missing

A label is looked up under the TreeJev turn (`turn-<session>-<turn>`) and, for a row with no TreeJev turn, under the row
itself (`prompt-<row id>`, which `label-turn backfill` files).

What counts as an owner prompt: a user record that is not a tool result, not marked meta or a compaction summary, not a
system-sourced notification, hook feedback or interruption notice, and not the echo of a built-in command (`/clear`,
`/model`). The echo of a skill command (`/codebox:review ...`) is a prompt: it is followed by the skill's text as a meta
record, which a built-in command's echo is not, and its row text is the command with its arguments. A streamed response arrives as several
records sharing one message id; the last usage of each id is the one counted.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from datetime import datetime
from pathlib import Path

from treeval import snapshot, versions


COMMAND_PREFIXES = ("<command-name>", "<command-message>")
NOT_PROMPT_PREFIXES = ("<local-command", "<task-notification>", "<agent-message", "[Request interrupted", "Caveat:", "Stop hook feedback:",
                       "[SYSTEM NOTIFICATION", "This session is being continued") + COMMAND_PREFIXES
AGENT_TOOLS = ("Agent", "Task")
SYNTHETIC_MODEL = "<synthetic>"
MATCH_CHARACTERS = 300
SNAPSHOT_SECONDS = 60
TOKEN_KEYS = ("input", "output", "thinking", "cache_read", "cache_write", "cache_write_5m", "cache_write_1h", "calls")


def read_records(path: Path) -> list[dict]:
    records = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            records.append(json.loads(line))
        except ValueError:
            continue
    return records


def seconds(stamp: str | None) -> float | None:
    if not stamp:
        return None
    return datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp()


def prompt_text(record: dict) -> str:
    content = record.get("message", {}).get("content")
    if isinstance(content, str):
        return content
    if not isinstance(content, list) or any(block.get("type") == "tool_result" for block in content if isinstance(block, dict)):
        return ""
    parts = [block.get("text", "") if block.get("type") == "text" else "[image]" for block in content
             if isinstance(block, dict) and block.get("type") in ("text", "image")]
    return "\n".join(parts)


def is_owner_prompt(record: dict) -> bool:
    if record.get("type") != "user" or record.get("isMeta") or record.get("isCompactSummary") or record.get("isSidechain"):
        return False
    if record.get("promptSource") == "system":
        return False
    text = prompt_text(record).strip()
    return bool(text) and not text.startswith(NOT_PROMPT_PREFIXES)


def usage_of(message: dict) -> dict:
    usage = message.get("usage") or {}
    split = usage.get("cache_creation") or {}
    return {"input": usage.get("input_tokens") or 0, "output": usage.get("output_tokens") or 0,
            "thinking": (usage.get("output_tokens_details") or {}).get("thinking_tokens"),
            "cache_read": usage.get("cache_read_input_tokens") or 0, "cache_write": usage.get("cache_creation_input_tokens") or 0,
            "cache_write_5m": split.get("ephemeral_5m_input_tokens") or 0, "cache_write_1h": split.get("ephemeral_1h_input_tokens") or 0}


def totals_of(calls: dict[str, tuple[str, dict]]) -> tuple[dict, Counter]:
    totals = {key: 0 for key in TOKEN_KEYS}
    models: Counter = Counter()
    for model, usage in calls.values():
        models[model] += 1
        totals["calls"] += 1
        for key, value in usage.items():
            totals[key] += value or 0
    if calls and all(usage["thinking"] is None for _, usage in calls.values()):
        totals["thinking"] = None
    return totals, models


def note_calls(calls: dict, record: dict) -> None:
    message = record.get("message", {})
    model = message.get("model")
    if record.get("type") != "assistant" or not message.get("usage") or model in (None, SYNTHETIC_MODEL):
        return
    calls[message.get("id") or record.get("uuid")] = (model, usage_of(message))


def agent_calls_in(record: dict) -> dict[str, dict]:
    found = {}
    for block in record.get("message", {}).get("content") or []:
        if isinstance(block, dict) and block.get("type") == "tool_use" and block.get("name") in AGENT_TOOLS:
            given = block.get("input") or {}
            found[block["id"]] = {"type": given.get("subagent_type"), "description": given.get("description"), "model": given.get("model")}
    return found


def new_window(record: dict, index: int) -> dict:
    return {"record": record, "index": index, "calls": {}, "texts": [], "seen": set(), "duration": [], "agents": {}, "last": record.get("timestamp")}


def command_text(record: dict) -> str:
    content = record.get("message", {}).get("content") or ""
    name = re.search(r"<command-name>([^<]*)</command-name>", content)
    arguments = re.search(r"<command-args>(.*?)</command-args>", content, re.S)
    return " ".join(part.strip() for part in (name.group(1) if name else "", arguments.group(1) if arguments else "") if part.strip())


def is_skill_command(record: dict, following: dict | None) -> bool:
    content = record.get("message", {}).get("content")
    if record.get("type") != "user" or record.get("isMeta") or not isinstance(content, str) or not content.strip().startswith(COMMAND_PREFIXES):
        return False
    if following is None or following.get("type") != "user" or not following.get("isMeta"):
        return False
    return not prompt_text(following).startswith(("<local-command", "Caveat:"))


def windows_of(records: list[dict]) -> list[dict]:
    windows: list[dict] = []
    for position, record in enumerate(records):
        if is_skill_command(record, records[position + 1] if position + 1 < len(records) else None):
            windows.append(new_window(record | {"message": {**record["message"], "content": command_text(record)}}, len(windows) + 1))
            continue
        if is_owner_prompt(record):
            windows.append(new_window(record, len(windows) + 1))
            continue
        if not windows:
            continue
        window = windows[-1]
        window["last"] = record.get("timestamp") or window["last"]
        if record.get("type") == "system" and record.get("subtype") == "turn_duration":
            window["duration"].append(record.get("durationMs") or 0)
        if record.get("type") == "assistant" and not record.get("isSidechain"):
            note_calls(window["calls"], record)
            window["agents"].update(agent_calls_in(record))
            if record.get("uuid") not in window["seen"]:
                window["seen"].add(record.get("uuid"))
                window["texts"] += [block["text"] for block in record.get("message", {}).get("content") or []
                                    if isinstance(block, dict) and block.get("type") == "text"]
    return windows


def subagents_of(session_dir: Path) -> dict[str, dict]:
    found = {}
    for meta_path in sorted((session_dir / "subagents").glob("agent-*.meta.json")):
        agent_id = meta_path.name[len("agent-"):-len(".meta.json")]
        log = meta_path.with_name(f"agent-{agent_id}.jsonl")
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except ValueError:
            meta = {}
        records = read_records(log) if log.exists() else []
        calls: dict = {}
        for record in records:
            note_calls(calls, record)
        tokens, models = totals_of(calls)
        stamps = [seconds(record.get("timestamp")) for record in records if record.get("timestamp")]
        found[meta.get("toolUseId") or agent_id] = {
            "agent_id": agent_id, "type": meta.get("agentType"), "description": meta.get("description"), "models": dict(models),
            "tokens": tokens, "wall_ms": int((max(stamps) - min(stamps)) * 1000) if stamps else None}
    return found


def turn_records(treejev_dir: Path | None) -> list[dict]:
    if treejev_dir is None or not treejev_dir.is_dir():
        return []
    paths = sorted((treejev_dir / "history").glob("*.json")) + [treejev_dir / "turn.json"]
    records = []
    for path in paths:
        try:
            records.append(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            continue
    return records


def matching_turn(window: dict, turns: list[dict]) -> dict | None:
    wanted = prompt_text(window["record"]).strip()[:MATCH_CHARACTERS]
    started = seconds(window["record"].get("timestamp"))
    same = [turn for turn in turns if (turn.get("prompt") or "").strip()[:MATCH_CHARACTERS] == wanted and turn.get("startedAt")]
    if not same or started is None:
        return None
    return min(same, key=lambda turn: abs(seconds(turn["startedAt"]) - started))


def treejev_part(turn: dict) -> dict:
    steps = turn.get("steps") or {}
    return {"turn": turn.get("turn"), "steps_failed": [name for name, step in steps.items() if step.get("status") == "failed"],
            "steps_blocked": [name for name, step in steps.items() if step.get("status") == "blocked"]}


def label_part(session: str, turn: int | None, row_id: str, labels: dict[str, dict]) -> dict | None:
    row = labels.get(f"turn-{session}-{turn}") if turn is not None else None
    if row is None:
        row = labels.get(f"prompt-{row_id}")
    if row is None:
        return None
    return {"value": int(row["label"]), "note": row.get("note"), "source": row.get("source"), "row_id": row["id"]}


def matching_snapshot(started: float | None, snapshots: list[dict]) -> dict | None:
    if started is None:
        return None
    near = [pointer for pointer in snapshots if abs(seconds(pointer["captured_at"]) - started) <= SNAPSHOT_SECONDS]
    if not near:
        return None
    return min(near, key=lambda pointer: abs(seconds(pointer["captured_at"]) - started))


def row_of(window: dict, session: str, claude_code: str | None, subagents: dict, turns: list[dict], labels: dict,
           project_root: Path, previous: dict | None, live: bool, snapshots: list[dict]) -> dict:
    record = window["record"]
    tokens, models = totals_of(window["calls"])
    started, ended = seconds(record.get("timestamp")), seconds(window["last"])
    turn = matching_turn(window, turns)
    treejev = treejev_part(turn) if turn else None
    label = label_part(session, treejev["turn"] if treejev else None, f"{session}-{window['index']}", labels)
    linked = [subagents[tool_id] | {"description": subagents[tool_id]["description"] or call["description"]}
              for tool_id, call in window["agents"].items() if tool_id in subagents]
    fixed = previous or {}
    origin = fixed.get("origin") or ("live" if live else "backfill")
    stamp = record.get("timestamp")
    kept_versions = fixed.get("versions") or (versions.capture(project_root) if origin == "live" else versions.capture(project_root, at=stamp))
    if "codebox" in kept_versions and kept_versions["codebox"] is None and stamp:
        history = versions.capture(project_root, at=stamp)
        kept_versions = kept_versions | {"codebox": history["codebox"], "codebox_plugin": kept_versions.get("codebox_plugin") or history["codebox_plugin"]}
    pointer = fixed.get("snapshot") or matching_snapshot(started, snapshots)
    missing = [name for name, absent in (("thinking_tokens", tokens["thinking"] is None), ("response_ms", not window["duration"]),
                                         ("treejev_turn", treejev is None), ("label", label is None),
                                         ("flow_and_trees", kept_versions.get("flow_and_trees") is None), ("snapshot", pointer is None)) if absent]
    return {"id": f"{session}-{window['index']}", "session": session, "index": window["index"], "started_at": stamp,
            "ended_at": window["last"], "prompt": prompt_text(record), "prompt_source": record.get("promptSource"),
            "response": "\n\n".join(window["texts"]), "response_ms": sum(window["duration"]) or None,
            "wall_ms": int((ended - started) * 1000) if started is not None and ended is not None else None,
            "claude_code": claude_code, "models": dict(models), "tokens": tokens, "subagents": linked, "treejev": treejev, "label": label,
            "versions": kept_versions, "snapshot": pointer, "origin": origin, "missing": missing}


def rows_of_session(path: Path, project_root: Path, labels: dict[str, dict], treejev_dir: Path | None = None,
                    previous: dict[str, dict] | None = None, live: bool = False) -> tuple[list[dict], list[dict]]:
    session = path.stem
    records = read_records(path)
    windows = windows_of(records)
    subagents = subagents_of(path.with_suffix(""))
    turns = turn_records(treejev_dir)
    claude_code = next((record.get("version") for record in records if record.get("version")), None)
    snapshots = snapshot.records(project_root, session)
    rows = [row_of(window, session, claude_code, subagents, turns, labels, project_root, (previous or {}).get(f"{session}-{window['index']}"),
                   live and window is windows[-1], snapshots) for window in windows]
    claimed = {tool_id for window in windows for tool_id in window["agents"]}
    return rows, [agent for tool_id, agent in subagents.items() if tool_id not in claimed]


def summary_of(session: str, rows: list[dict], unlinked: list[dict]) -> dict:
    tokens = {key: sum(row["tokens"][key] or 0 for row in rows) for key in TOKEN_KEYS}
    agent_tokens = {key: sum(agent["tokens"][key] or 0 for row in rows for agent in row["subagents"]) + sum(agent["tokens"][key] or 0 for agent in unlinked) for key in TOKEN_KEYS}
    models: Counter = Counter()
    agent_models: Counter = Counter()
    for row in rows:
        models.update(row["models"])
        for agent in row["subagents"]:
            agent_models.update(agent["models"])
    for agent in unlinked:
        agent_models.update(agent["models"])
    labels = Counter(str(row["label"]["value"]) if row["label"] else "none" for row in rows)
    agents = [agent for row in rows for agent in row["subagents"]] + unlinked
    return {"session": session, "prompts": len(rows), "started_at": rows[0]["started_at"] if rows else None,
            "ended_at": rows[-1]["ended_at"] if rows else None, "response_ms": sum(row["response_ms"] or 0 for row in rows),
            "tokens": tokens, "models": dict(models), "subagent_count": len(agents), "subagent_unlinked": len(unlinked),
            "subagent_types": dict(Counter(agent["type"] for agent in agents)), "subagent_tokens": agent_tokens,
            "subagent_models": dict(agent_models), "labels": dict(labels),
            "versions": sorted({(row["versions"].get("codebox_plugin") or "none", row["versions"].get("treejev") or "none") for row in rows}),
            "origins": dict(Counter(row["origin"] for row in rows))}
