"""Ledger schema, configuration, and JSONL / GitHub-sink row storage."""

from __future__ import annotations

import datetime
import json
import os
import tempfile
import tomllib
import uuid
from pathlib import Path

from treeval import githubsink, sessiondata
from treeval.projectfolders import analyst_dir

REPLAY_ENV = "CODEBOX_REPLAY"
REPLAY_LEDGER_ENV = "CODEBOX_REPLAY_LEDGER"

DEFAULTS = {
    "ledger": ".analyst/evals/ledger.jsonl",
    "directive_precision": 0.7,
    "block_precision": 0.9,
    "min_n": 20,
    "postfix_days": 14,
    "judge_sample": 2,
    "realign": True,
    "grading": True,
}

VALIDITY = {
    "claim": {"confirmed": True, "corrected": True, "stale": True, "refuted": False, "unverified": None},
    "miss": {"missed": False},
    "report": {"accept": True, "accept with corrections": True, "major revision": False, "reject": False},
    "step": {"accepted": True, "revised": False, "rejected": False},
    "judge": {"upheld": True, "overturned": False},
    "outcome": {"held": True, "post-fixed": False, "re-edited": None},
    "turn": {"1": True, "0": False},
    "replay": {"fixed": True, "held": True, "repeated": False, "broke": False},
    "decision": {},
    "alignment": {"open": None, "waived": None},
    "align-event": {"reverted": None},
    "conclusion": {"kept": None, "changed": None, "overruled": None},
}

REALIGNED_ROLES = ("analyst", "worker", "builder", "coordinator", "orchestrator")
FAILURE_KINDS = ("claim", "miss", "step", "judge", "outcome", "turn")
RATE_KIND = {"analyst": "claim", "worker": "claim", "position": "claim", "builder": "step", "coordinator": "judge", "tree": "decision",
             "orchestrator": "turn"}
RATE_WORD = {"claim": "valid", "step": "accepted", "judge": "refutations upheld", "decision": "right", "turn": "right first try"}
CAUSES = ("context", "misread", "coverage", "invented", "scope", "reasoning", "tooling", "noise")
SEVERE = ("P0", "P1")
LIST_LIMIT = 12


def project_root(args) -> Path:
    return Path(args.root or os.environ.get("TREEJEV_PROJECT_DIR") or os.getcwd()).resolve()


def settings(root: Path) -> dict:
    values = dict(DEFAULTS)
    values["ledger"] = str(analyst_dir(root).relative_to(root) / "evals" / "ledger.jsonl")
    for name in ("research.toml", "research.local.toml"):
        path = root / ".claude" / name
        if path.is_file():
            data = tomllib.loads(path.read_text(encoding="utf-8"))
            ledger = data.get("pipeline", {}).get("eval_ledger")
            if ledger:
                values["ledger"] = ledger
            values.update({key: value for key, value in data.get("evals", {}).items() if key in DEFAULTS})
    values["ledger"] = str(root / values["ledger"])
    values["root"] = root
    return values


def stamp() -> str:
    return datetime.datetime.now().astimezone().isoformat(timespec="microseconds")


def when(row: dict) -> datetime.datetime:
    return datetime.datetime.fromisoformat(row["date"])


def current_session() -> str:
    return os.environ.get("CLAUDE_CODE_SESSION_ID") or os.environ.get("TREEJEV_SESSION") or ""


def role(subject: str) -> str:
    return subject.split(":", 1)[0]


def make_row(kind: str, subject: str, label: str, **fields) -> dict:
    label = label.strip().lower()
    if kind not in VALIDITY:
        raise ValueError(f"unknown kind {kind!r}; one of {', '.join(VALIDITY)}")
    if VALIDITY[kind] and label not in VALIDITY[kind]:
        raise ValueError(f"{kind} label {label!r} is not one of {', '.join(VALIDITY[kind])}")
    if kind == "decision" and not fields.get("predicted"):
        raise ValueError("a decision row needs --predicted, the action the tree reached")
    cause = fields.get("cause")
    if cause and cause not in CAUSES:
        raise ValueError(f"cause {cause!r} is not one of {', '.join(CAUSES)}")
    row = {"id": "r" + uuid.uuid4().hex[:8], "date": stamp(), "session": fields.pop("session", None) or current_session(),
           "kind": kind, "subject": subject, "label": label}
    row.update({key: value for key, value in fields.items() if value not in (None, "", [])})
    return row


def append(path: str, rows: list[dict]) -> None:
    hub = sessiondata.hub_of(path)
    if os.environ.get(REPLAY_ENV):
        hub = None
        path = os.environ.get(REPLAY_LEDGER_ENV) or os.path.join(tempfile.gettempdir(), "codebox-replay-ledger.jsonl")
    if hub is not None:
        if not githubsink.send_rows(rows, hub):
            raise OSError("the session-data repository did not take the ledger rows")
        return
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")


def load(path: str) -> list[dict]:
    hub = sessiondata.hub_of(path)
    rows = []
    if hub is not None:
        rows = githubsink.read_rows(hub)
    elif os.path.isfile(path):
        with open(path, encoding="utf-8") as handle:
            for line in handle:
                if line.strip():
                    rows.append(json.loads(line))
    superseded = {row["supersedes"] for row in rows if row.get("supersedes")}
    return [row for row in rows if row["id"] not in superseded]
