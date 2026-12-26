"""The success label of a response: 1 when the orchestrator succeeded on the first try, 0 when it did not.

The judgement is the orchestrator's own, made when the owner's next message arrives, because only then is the
owner's reaction known. TreeJev's flow calls this module in three places, and each call is one subcommand:

    ask    at UserPromptSubmit: if the owner's previous request has no label, print the instruction to judge
           it with the `turn_label` tree and file the result
    check  at Stop: exit 2 with the same instruction while that label is still missing
    file   after the tree answers: append the label as a `turn` row to the eval ledger
    backfill  label past prompts that have none: a headless Claude judge (headless.py) answers the `turn_label` tree's
           four questions from the request, the response and the owner's next message, the tree turns the answers into
           1 or 0, and the rows are filed with source `backfill`. `--validate` judges prompts that already have a label
           instead and prints how often the judge agrees, filing nothing; run it before trusting a backfill

A label is one row (`kind: turn`, label `1` or `0`, unit `turn-<session>-<turn>`, `note` holding the reason).
A row for a turn that already has one is refused unless `--refile` replaces the orchestrator's own earlier label or
`--source owner` overrides any; either supersedes the earlier row, and a refile never replaces the owner's label.
The row is committed to the session-data repository (`ledger.append`, `[session_data]` in `.claude/research.toml`).
Prompts that are system notifications rather than the owner's words are neither labelled nor used as the
owner's reaction. A backfilled row with no TreeJev turn is filed under `prompt-<row id>`. `ask` and `check` do nothing
inside a replay (CODEBOX_REPLAY), whose prompts are not the owner's, and when the independent grading setting in [evals] is false.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import os
import sys
from pathlib import Path

from treeval import githubsink, headless, ledger, runner, sessiondata


NOTIFICATION_MARKERS = ("<task-notification>", "[SYSTEM NOTIFICATION", "<agent-message")
SUBJECT = "orchestrator:claude"
EXCERPT_CHARACTERS = 300
REASON_CHARACTERS = 120
JUDGE_REQUEST_CHARACTERS = 4000
JUDGE_RESPONSE_CHARACTERS = 6000
JUDGE_REACTION_CHARACTERS = 2000
JUDGE_FACTS = ("ownerCorrected", "selfRedid", "gateFailed", "requestMet")
PROMPT_TABLE = "per-prompt/prompts.jsonl"
LABEL_TREE = "turn_label"
LABEL_OF_ACTION = {"label1": "1", "label0": "0"}
JUDGE_PROMPT = """You are labelling one past exchange between a software owner and Claude, an AI coding agent, for an
evaluation dataset. Judge only from the text below.

REQUEST (the owner's words):
{request}

CLAUDE'S RESPONSE (its final text to the owner):
{response}

GATE RECORD: {gates}

THE OWNER'S NEXT MESSAGE (their reaction):
{reaction}

Answer four questions, each "yes" or "no":
- ownerCorrected: does the owner's next message correct, redo, object to or name a mistake in the response?
- selfRedid: within the response, did Claude have to repair or retract its own work after presenting it?
- gateFailed: was a gate, test or tool error left failing at the end of the response?
- requestMet: did the response do what the owner asked, in the owner's words?

Reply with one JSON object and nothing else:
{{"ownerCorrected": "yes|no", "selfRedid": "yes|no", "gateFailed": "yes|no", "requestMet": "yes|no", "reason": "<one line naming the evidence>"}}"""


def from_owner(prompt: str) -> bool:
    text = prompt.strip()
    return bool(text) and not text.startswith(NOTIFICATION_MARKERS)


def unit_of(session: str, turn: int) -> str:
    return f"turn-{session}-{turn}"


def read_record(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def pending(turn_file: str) -> dict | None:
    current = read_record(Path(turn_file))
    if not from_owner(current.get("prompt", "")):
        return None
    for path in sorted((Path(turn_file).parent / "history").glob("*.json"), reverse=True):
        record = read_record(path)
        if not from_owner(record.get("prompt", "")):
            continue
        return None if label_row(record["sessionId"], record["turn"]) else record
    return None


def label_row(session: str, turn: int) -> dict | None:
    values = ledger.settings(ledger.project_root(argparse.Namespace(root=None)))
    unit = unit_of(session, turn)
    for row in ledger.load(values["ledger"]):
        if row.get("kind") == "turn" and row.get("unit") == unit:
            return row
    return None


def gate_facts(record: dict) -> str:
    failed = [f"{step} ({detail.get('reason', '')[:REASON_CHARACTERS]})" for step, detail in record.get("steps", {}).items() if detail.get("status") == "failed"]
    blocked = [step for step, detail in record.get("steps", {}).items() if detail.get("status") == "blocked"]
    return f"steps that failed: {'; '.join(failed) or 'none'}. Steps that blocked: {', '.join(blocked) or 'none'}.{stop_fact(record)}"


def stop_fact(record: dict) -> str:
    if "events" not in record:
        return ""
    if any(event.get("event") == "Stop" for event in record["events"]):
        return " It reached a Stop (cutShort: no)."
    return " It never reached a Stop, so the turn was cut before it ended by an interrupt, a usage limit or a compaction (cutShort: yes)."


def instruction(record: dict, new_prompt: str) -> str:
    session, turn = record["sessionId"], record["turn"]
    return (
        f"[label-turn] The owner's request in turn {turn} has no success label yet. Before anything else, judge your response to it "
        f"from the owner's new message and the record below, then file the label.\n"
        f"Request, turn {turn}: {record['prompt'][:EXCERPT_CHARACTERS]}\n"
        f"Its record: {gate_facts(record)}\n"
        f"Owner's new message: {new_prompt[:EXCERPT_CHARACTERS]}\n"
        f"Run the turn_label tree (mcp__treejev__treejev_evaluate with tree_id turn_label) with the state its globalState describes, "
        f"then file the label it names: label-turn file {turn} <1|0> --session {session} \"<the evidence, in one or two short sentences>\". "
        f"1 means you succeeded on the first try, 0 means you did not. A 0 also takes --cause, the cause that fits what failed: "
        f"{', '.join(ledger.CAUSES)}; noise when the owner interrupted the turn or a usage limit or compaction cut it. For a known failure mechanism add --finding with its stable key."
    )


def switched_off() -> bool:
    if os.environ.get(ledger.REPLAY_ENV):
        return True
    root = ledger.project_root(argparse.Namespace(root=None))
    return not ledger.settings(root)["grading"]


def turnEvidence(session, turn, earlier):
    fallback = {}
    if earlier:
        fallback = {k: earlier[k] for k in ("started_at", "exposures") if k in earlier}
    current = os.environ.get("TREEJEV_TURN_FILE")
    if not current:
        return fallback
    history = Path(current).parent / "history" / f"{turn:06d}.json"
    for path in (history, Path(current)):
        try:
            record = read_record(path)
        except (OSError, ValueError):
            continue
        if record.get("sessionId") != session or record.get("turn") != turn:
            continue
        exposures = {"tree:" + run["treeId"] for run in record.get("treeRuns", []) if run.get("treeId") and
                     run.get("outcome", "").startswith("Final Action: ")}
        for step, detail in record.get("steps", {}).items():
            if detail.get("status") in ("completed", "blocked", "failed"):
                exposures.add("step:" + step)
        return {"started_at": record.get("startedAt"), "exposures": sorted(exposures)}
    return fallback


def cmd_ask(args) -> int:
    if switched_off():
        return 0
    turn_file = os.environ["TREEJEV_TURN_FILE"]
    record = pending(turn_file)
    if record is not None:
        print(instruction(record, read_record(Path(turn_file)).get("prompt", "")))
    return 0


def cmd_check(args) -> int:
    if switched_off():
        return 0
    turn_file = os.environ["TREEJEV_TURN_FILE"]
    record = pending(turn_file)
    if record is None:
        return 0
    print(instruction(record, read_record(Path(turn_file)).get("prompt", "")), file=sys.stderr)
    return 2


def cmd_file(args) -> int:
    session = args.session or ledger.current_session()
    values = ledger.settings(ledger.project_root(args))
    if ledger.VALIDITY["turn"][args.label] is False and not args.cause:
        print(f"label-turn: a label 0 needs --cause, one of {', '.join(ledger.CAUSES)}, so /codebox:realign can group it", file=sys.stderr)
        return 2
    earlier = label_row(session, args.turn)
    if earlier is not None and args.source != "owner" and not args.refile:
        print(f"label-turn: turn {args.turn} already has label {earlier['label']} (row {earlier['id']}); --refile replaces your own label, an owner override uses --source owner", file=sys.stderr)
        return 1
    if earlier is not None and args.source != "owner" and earlier.get("source") == "owner":
        print(f"label-turn: turn {args.turn} has the owner's label {earlier['label']} (row {earlier['id']}); only the owner replaces it", file=sys.stderr)
        return 1
    row = ledger.make_row("turn", SUBJECT, args.label, unit=unit_of(session, args.turn), source=args.source, session=session,
                          cause=args.cause, note=args.reason, finding=args.finding, supersedes=earlier["id"] if earlier else None,
                          **turnEvidence(session, args.turn, earlier))
    ledger.append(values["ledger"], [row])
    print(row["id"])
    return 0


def prompt_rows(root: Path) -> list[dict]:
    raw = githubsink.read_file(sessiondata.read_settings(root), PROMPT_TABLE) or b""
    return [json.loads(line) for line in raw.decode("utf-8").splitlines() if line.strip()]


def with_reactions(rows: list[dict]) -> list[tuple[dict, dict]]:
    by_session: dict[str, list[dict]] = {}
    for row in rows:
        by_session.setdefault(row["session"], []).append(row)
    pairs = []
    for session_rows in by_session.values():
        owned = [row for row in sorted(session_rows, key=lambda row: row["index"]) if from_owner(row.get("prompt") or "")]
        pairs += list(zip(owned, owned[1:]))
    return pairs


def label_unit(row: dict) -> str:
    turn = (row.get("treejev") or {}).get("turn")
    if turn is not None:
        return unit_of(row["session"], turn)
    return f"prompt-{row['id']}"


def judge_prompt(row: dict, reaction: dict) -> str:
    treejev = row.get("treejev") or {}
    gates = f"steps that failed: {', '.join(treejev.get('steps_failed') or []) or 'none'}; steps that blocked: {', '.join(treejev.get('steps_blocked') or []) or 'none'}"
    if not treejev:
        gates = "no record"
    return JUDGE_PROMPT.format(request=(row.get("prompt") or "")[:JUDGE_REQUEST_CHARACTERS], response=(row.get("response") or "")[-JUDGE_RESPONSE_CHARACTERS:],
                               gates=gates, reaction=(reaction.get("prompt") or "")[:JUDGE_REACTION_CHARACTERS])


def judged_facts(pairs: list[tuple[dict, dict]], model: str, workers: int) -> list[tuple[dict, dict]]:
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        verdicts = list(pool.map(lambda pair: headless.judge(judge_prompt(*pair), model), pairs))
    return [(row, verdict) for (row, _), verdict in zip(pairs, verdicts)]


def labels_by_tree(judged: list[tuple[dict, dict]], root: Path, workers: int) -> dict[str, str]:
    answered = [(row, verdict["answer"]) for row, verdict in judged if verdict["answer"] and all(fact in verdict["answer"] for fact in JUDGE_FACTS)]
    tree_rows = [{"id": row["id"], "label": "", "state": {fact: str(answer[fact]).strip().lower() for fact in JUDGE_FACTS}} for row, answer in answered]
    results = runner.run_rows(tree_rows, LABEL_TREE, str(root), workers=workers)
    return {result["id"]: LABEL_OF_ACTION[result["predicted"]] for result in results if result["predicted"] in LABEL_OF_ACTION}


def cmd_backfill(args) -> int:
    root = ledger.project_root(args)
    values = ledger.settings(root)
    rows = prompt_rows(root)
    labelled = {row["unit"]: row for row in ledger.load(values["ledger"]) if row.get("kind") == "turn" and row.get("unit")}
    pairs = [(row, reaction) for row, reaction in with_reactions(rows) if (label_unit(row) in labelled) == args.validate]
    pairs = pairs[:args.limit] if args.limit else pairs
    judged = judged_facts(pairs, args.model, args.workers)
    labels = labels_by_tree(judged, root, args.workers)
    cost = sum(verdict["cost_usd"] for _, verdict in judged)
    failed = [row["id"] for row, verdict in judged if row["id"] not in labels]
    reasons = {row["id"]: (verdict["answer"] or {}).get("reason", "") for row, verdict in judged}
    if args.validate:
        compared = [(row, labels[row["id"]], labelled[label_unit(row)]["label"]) for row, _ in judged if row["id"] in labels]
        agree = sum(1 for _, judged_label, filed in compared if judged_label == filed)
        low, high = ledger.wilson(agree, len(compared))
        print(f"backfill --validate: judge agrees with the filed label on {agree} of {len(compared)} ({low:.0%}-{high:.0%} at 95%); "
              f"{len(failed)} not judged; cost ${cost:.2f}")
        for row, judged_label, filed in compared:
            if judged_label != filed:
                print(f"  {row['id']}: judge {judged_label}, filed {filed}: {reasons[row['id']][:REASON_CHARACTERS]}")
        return 0
    filed_rows = [ledger.make_row("turn", SUBJECT, labels[row["id"]], unit=label_unit(row), source="backfill", session=row["session"],
                                  note=f"{args.model}: {reasons[row['id']][:REASON_CHARACTERS]}") for row, _ in judged if row["id"] in labels]
    if filed_rows and not args.dry_run:
        ledger.append(values["ledger"], filed_rows)
    ones = sum(1 for row in filed_rows if row["label"] == "1")
    verb = "would file" if args.dry_run else "filed"
    print(f"backfill: {verb} {len(filed_rows)} labels ({ones} label 1, {len(filed_rows) - ones} label 0); {len(failed)} not judged; cost ${cost:.2f}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="label-turn")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("ask").set_defaults(handler=cmd_ask)
    commands.add_parser("check").set_defaults(handler=cmd_check)
    file = commands.add_parser("file")
    file.add_argument("turn", type=int)
    file.add_argument("label", choices=list(ledger.VALIDITY["turn"]))
    file.add_argument("reason")
    file.add_argument("--session")
    file.add_argument("--source", default="self", choices=["self", "owner"])
    file.add_argument("--cause", default=None, choices=ledger.CAUSES)
    file.add_argument("--finding")
    file.add_argument("--refile", action="store_true")
    file.add_argument("--root")
    file.set_defaults(handler=cmd_file)
    backfill = commands.add_parser("backfill")
    backfill.add_argument("--validate", action="store_true")
    backfill.add_argument("--limit", type=int, default=0)
    backfill.add_argument("--model", default="sonnet")
    backfill.add_argument("--workers", type=int, default=4)
    backfill.add_argument("--dry-run", action="store_true")
    backfill.add_argument("--root")
    backfill.set_defaults(handler=cmd_backfill)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.handler(args)


if __name__ == "__main__":
    sys.exit(main())
