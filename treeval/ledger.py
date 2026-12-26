"""The evaluation ledger CLI and alignment workflows.

Storage, statistics, fingerprinting, and review-table parsing live in dedicated modules
(`ledger_store`, `ledger_stats`, `fingerprint`, `review_parser`) and are re-exported here
for backwards compatibility."""

from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import random
import re
import sys
from pathlib import Path

from treeval import claims, githubsink, score, sessiondata
from treeval.fingerprint import (
    FINGERPRINT_MIN_LENGTH,
    added_lines,
    fingerprint_dir,
    outcomes_due_today,
    record_outcomes,
    removed_by_commits,
    run_fingerprint,
    turn_fingerprint,
    write_fingerprint,
    written_this_turn,
)
from treeval.ledger_stats import (
    alignment_status,
    alignments,
    failure_line,
    failures,
    floors,
    overlap,
    replaySource,
    scopedRows,
    rate_text,
    recall,
    status_line,
    subject_summary,
    subjects,
    summary_line,
    tally,
    unaligned,
    validity,
    wilson,
)
from treeval.ledger_store import (
    CAUSES,
    DEFAULTS,
    FAILURE_KINDS,
    LIST_LIMIT,
    RATE_KIND,
    RATE_WORD,
    REALIGNED_ROLES,
    REPLAY_ENV,
    REPLAY_LEDGER_ENV,
    SEVERE,
    VALIDITY,
    append,
    current_session,
    load,
    make_row,
    project_root,
    role,
    settings,
    stamp,
    when,
)
from treeval.review_parser import (
    batch_rows,
    cause_of,
    column,
    first_word,
    markdown_tables,
    review_rows,
    severity_of,
    split_cells,
)


def cmd_add(args, values) -> int:
    if args.kind == "replay":
        print("ledger: use align replay to link a verified case", file=sys.stderr)
        return 2
    row = make_row(args.kind, args.subject, args.label, unit=args.unit, group=args.group, predicted=args.predicted,
                   severity=severity_of(args.severity or ""), cause=args.cause, confidence=args.confidence, cost=args.cost,
                   source=args.source, evidence=args.evidence, note=args.note, supersedes=args.supersedes,
                   alignment=args.alignment, session=args.session, question=args.question, finding=args.finding, started_at=args.started_at, exposures=args.exposure)
    append(values["ledger"], [row])
    print(row["id"])
    return 0


def cmd_review(args, values) -> int:
    rows = load(values["ledger"])
    known = {row.get("unit") for row in rows}
    written, skipped = review_rows(Path(args.file), values["root"], args.subject, args.session or current_session(), known)
    append(values["ledger"], written)
    counts = {}
    for row in written:
        counts[row["label"]] = counts.get(row["label"], 0) + 1
    print(f"ledger: {len(written)} rows from {args.file}: " + (", ".join(f"{count} {label}" for label, count in sorted(counts.items())) or "none new"))
    for line in skipped:
        print(f"ledger: skipped {line}", file=sys.stderr)
    return 0


def cmd_batch(args, values) -> int:
    written = batch_rows(Path(args.file), args.subject, args.group, args.kind, args.session or current_session(), args.question)
    findings = Path(args.group)
    wrong = []
    if findings.is_file():
        listed = claims.claim_lines(findings.read_text(encoding="utf-8"))
        for row in written:
            number = row["unit"].rsplit("#", 1)[-1]
            place, _, line = (row.get("evidence") or "").rpartition(":")
            if not place or not number.isdigit():
                continue
            index = int(number) - 1
            if index < 0 or index >= len(listed) or f"{Path(place).name}:{line}" not in listed[index]:
                wrong.append(f"#{number} {row['evidence']}")
    if wrong:
        print(f"ledger: nothing filed; these claim numbers do not name that place in {findings}: {'; '.join(wrong)}", file=sys.stderr)
        return 2
    append(values["ledger"], written)
    k, n = tally(written)
    print(f"ledger: {len(written)} rows for {args.subject}, {k} of {n} valid")
    return 0


def cmd_judge(args, values) -> int:
    rows = load(values["ledger"])
    claim = next((row for row in rows if row["id"] == args.claim), None)
    if claim is None or claim["kind"] != "claim":
        print(f"ledger: no claim row {args.claim}", file=sys.stderr)
        return 2
    written = [make_row("judge", args.subject, args.verdict, unit=claim["id"], group=claim.get("group"), source="judge",
                        cause=args.cause, note=args.note, evidence=claim.get("evidence"))]
    if args.verdict == "overturned":
        corrected = {key: value for key, value in claim.items() if key not in ("id", "session", "label", "cause")}
        corrected.update({"supersedes": claim["id"], "source": "judge", "note": f"judge overturned the refutation: {args.note or ''}".strip()})
        written.append(make_row("claim", corrected.pop("subject"), "confirmed", **{k: v for k, v in corrected.items() if k != "kind"}))
    append(values["ledger"], written)
    print(" ".join(row["id"] for row in written))
    return 0


def cmd_sample(args, values) -> int:
    rows = load(values["ledger"])
    judged = {row.get("unit") for row in rows if row["kind"] == "judge"}
    pool = [row for row in rows if row["kind"] == "claim" and row["label"] == "refuted" and row["id"] not in judged
            and (not args.group or row.get("group") == args.group)]
    count = args.n if args.n is not None else values["judge_sample"]
    for row in random.sample(pool, min(count, len(pool))):
        print(json.dumps({key: row.get(key) for key in ("id", "subject", "unit", "evidence", "note")}, ensure_ascii=False))
    return 0


def cmd_report(args, values) -> int:
    rows = load(values["ledger"])
    if args.since:
        cutoff = datetime.datetime.fromisoformat(args.since).astimezone()
        rows = [row for row in rows if when(row) >= cutoff]
    chosen = [subject for subject in subjects(rows) if not args.subject or subject.startswith(args.subject)]
    if not chosen:
        print(f"ledger: no rows in {values['ledger']}")
    for subject in chosen:
        summary = subject_summary(rows, subject)
        print(summary_line(summary))
        if "recall" in summary and summary["misses"]:
            print(f"  recall {summary['recall'][0]} of {summary['recall'][1]} (lower bound: only what a review found)"
                  f"; unverified {summary['unverified']}")
        elif "recall" in summary:
            print(f"  recall not measured: no review recorded Missed Findings; unverified {summary['unverified']}")
        if "costPerValid" in summary:
            print(f"  cost per valid finding ${summary['costPerValid']:.2f}")
        if "reports" in summary:
            print("  reports: " + ", ".join(f"{count} {label}" for label, count in summary["reports"].items() if count))
        if role(subject) == "tree":
            results = [{"id": row["id"], "label": row["label"], "predicted": row["predicted"], "confidence": row.get("confidence")}
                       for row in rows if row["subject"] == subject and row["kind"] == "decision"]
            for label, info in score.score(results)["per_label"].items():
                precision = "-" if info["precision"] is None else f"{info['tp']} of {info['tp'] + info['fp']}"
                print(f"  {label}: precision {precision}, recall {info['tp']} of {info['support']}")
    pending = unaligned(rows)
    if pending:
        print(f"unaligned failures: {len(pending)}")
    return 0


def cmd_floors(args, values) -> int:
    rows = load(values["ledger"])
    trees = [subject for subject in subjects(rows) if role(subject) == "tree" and (not args.tree or subject == f"tree:{args.tree}")]
    if not trees:
        print("ledger: no labelled tree decisions")
    for subject in trees:
        for line in floors(rows, subject, values):
            print(line)
    return 0


def cmd_overlap(args, values) -> int:
    lines = overlap(load(values["ledger"]), args.question)
    for line in lines:
        print(line)
    if not lines:
        print("ledger: no question has valid findings keyed by more than one finder")
    return 0


def cmd_failures(args, values) -> int:
    rows = load(values["ledger"])
    chosen = unaligned(rows) if args.unaligned else failures(rows)
    for row in chosen:
        if not args.subject or row["subject"].startswith(args.subject):
            evidence = row.get("evidence") or row.get("note")
            print(failure_line(row) + (f"  {evidence}" if evidence else ""))
    return 0


def cmd_state(args, values) -> int:
    if not values["realign"]:
        return 0
    rows = load(values["ledger"])
    session = args.session or current_session()
    fresh = [row for row in unaligned(rows) if row.get("session") == session]
    due = [status for status in (alignment_status(alignment, rows, values) for alignment in alignments(rows) if alignment.get("session") == session)
           if status["state"] in ("open", "replaying", "replay-failed")]
    if not fresh and not due:
        return 0
    groups: dict[tuple[str, str], list[str]] = {}
    for row in fresh:
        key = (row["subject"], row.get("cause") or "no cause")
        groups.setdefault(key, []).append(row["id"])
    fresh_list = "; ".join(f"{subject} {cause}: {len(ids)} ({', '.join(ids)})" for (subject, cause), ids in sorted(groups.items()))
    due_list = "; ".join(status_line(status, values) for status in due)
    print(json.dumps({"fresh": "yes" if fresh else "no", "freshCount": str(len(fresh)), "freshList": fresh_list,
                      "due": "yes" if due else "no", "dueList": due_list,
                      "treeEval": str(Path(__file__).resolve().parents[1] / "bin" / "tree-eval")}))
    return 0


def write_realign_switch(root: Path, enabled: bool) -> Path:
    path = root / ".claude" / "research.local.toml"
    text = path.read_text(encoding="utf-8") if path.is_file() else ""
    line = f"realign = {'true' if enabled else 'false'}"
    table = re.search(r"(?ms)^\[evals\][ \t]*\n(.*?)(?=^\[|\Z)", text)
    if table is None:
        text = text + ("\n" if text and not text.endswith("\n\n") else "") + f"[evals]\n{line}\n"
    elif re.search(r"(?m)^realign\s*=", table.group(1)):
        body = re.sub(r"(?m)^realign\s*=.*$", line, table.group(1))
        text = text[:table.start(1)] + body + text[table.end(1):]
    else:
        body = table.group(1).rstrip("\n")
        text = text[:table.start(1)] + (body + "\n" if body else "") + line + "\n" + text[table.end(1):]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def cmd_realign(args, values) -> int:
    if args.state:
        write_realign_switch(values["root"], args.state == "on")
        values = settings(values["root"])
    print(f"realign: {'on' if values['realign'] else 'off'}")
    return 0


def cmd_line(args, values) -> int:
    session = args.session or current_session()
    if args.turn_file:
        written = None
        if not sys.stdin.isatty():
            try:
                payload = json.loads(sys.stdin.read() or "{}")
            except ValueError:
                payload = {}
            if payload.get("transcript_path"):
                written = written_this_turn(payload["transcript_path"], values["root"]) or set()
        turn_fingerprint(values, args.turn_file, session, written)
    rows = load(values["ledger"])
    if outcomes_due_today(values):
        record_outcomes(values, rows)
        rows = load(values["ledger"])
    touched = sorted({row["subject"] for row in rows if row.get("session") == session and row["kind"] in FAILURE_KINDS + ("decision", "report")})
    parts = [summary_line(subject_summary(rows, subject)) for subject in touched]
    statuses = [alignment_status(alignment, rows, values) for alignment in alignments(rows)]
    live = [status for status in statuses if status["state"] not in ("waived", "reverted", "improved", "inconclusive", "measured")]
    for status in live:
        if status["state"] in ("regressed", "replay-failed"):
            parts.append(f"realign {status['id']} {status['state']}")
    if live:
        parts.append(f"{len(live)} alignments under evaluation")
    pending = unaligned(rows) if values["realign"] else []
    if pending:
        parts.append(f"{len(pending)} failures unaligned")
    to_judge = [row for row in rows if row["kind"] == "outcome" and row["label"] == "re-edited" and role(row["subject"]) == "builder"]
    if to_judge:
        parts.append(f"{len(to_judge)} builder re-edits to judge")
    if parts:
        print(json.dumps({"systemMessage": "Evals: " + " | ".join(parts)}))
    return 0


def cmd_fingerprint(args, values) -> int:
    path = run_fingerprint(values, args.key, args.subject, Path(args.before), args.sources)
    print(f"ledger: fingerprint {path}" if path else "ledger: nothing added to fingerprint")
    return 0


def cmd_outcomes(args, values) -> int:
    written = record_outcomes(values, load(values["ledger"]))
    for row in written:
        print(f"{row['id']} {row['subject']} {row['unit']} {row['label']} {row.get('evidence', '')}".strip())
    if not written:
        print("ledger: no fingerprint has finished its window")
    return 0


def cmd_align_open(args, values) -> int:
    rows = load(values["ledger"])
    pending = {row["id"]: row for row in unaligned(rows)}
    if args.failures == "all":
        chosen = [row["id"] for row in pending.values() if row["subject"] == args.subject and (row.get("cause") or "") == (args.cause or "")]
    else:
        chosen = [item.strip() for item in args.failures.split(",") if item.strip()]
    unknown = [item for item in chosen if item not in pending]
    if unknown or not chosen:
        print(f"ledger: not unaligned failures: {', '.join(unknown) or 'none chosen'}", file=sys.stderr)
        return 2
    if any(pending[key]["subject"] != args.subject for key in chosen):
        print("ledger: failures must belong to this subject", file=sys.stderr)
        return 2
    eligible = scopedRows(rows, args.subject, args.mechanism)
    k, n = tally([row for start, row in eligible])
    label = "waived" if args.waive else "open"
    row = make_row("alignment", args.subject, label, cause=args.cause, failures=chosen, mechanism=args.mechanism, finding=args.finding, change=args.change or args.waive,
                   files=[item for item in (args.files or "").split(",") if item], replay=args.replay, baseline={"k": k, "n": n})
    append(values["ledger"], [row])
    print(f"{row['id']} {label}: {len(chosen)} failures, baseline {rate_text(k, n)}")
    return 0


def replayEvidence(path, case):
    if not path:
        return None
    try:
        data = Path(path).read_bytes()
        records = [json.loads(line) for line in data.splitlines() if line.strip()]
    except (OSError, ValueError):
        return None
    keys = {case["id"]}
    if case.get("unit"):
        keys.add(case["unit"])
    matches = [r for r in records if isinstance(r, dict) and isinstance(r.get("unit"), str) and r["unit"] in keys]
    if not matches or any(r.get("pass") is not True or r.get("error") or r.get("ok") is False for r in matches):
        return None
    return hashlib.sha256(data).hexdigest()


def cmd_align_replay(args, values) -> int:
    rows = load(values["ledger"])
    alignment = next((row for row in alignments(rows) if row["id"] == args.alignment), None)
    if alignment is None:
        print(f"ledger: no alignment {args.alignment}", file=sys.stderr)
        return 2
    targeted = args.unit in alignment.get("failures", [])
    if args.result in ("fixed", "repeated") and not targeted:
        print(f"ledger: {args.result} is recorded on one of {alignment['id']}'s failures ({', '.join(alignment.get('failures', []))}), and {args.unit} is not one", file=sys.stderr)
        return 2
    if args.result in ("held", "broke") and targeted:
        print(f"ledger: {args.result} is recorded on a case the worker got right, and {args.unit} is one of {alignment['id']}'s failures; name a passing row instead", file=sys.stderr)
        return 2
    case = next((r for r in rows if r["id"] == args.unit), None)
    if not replaySource(alignment, case, args.result):
        print("ledger: replay needs an existing original case of the right subject and outcome", file=sys.stderr)
        return 2
    if args.result in ("held", "broke") and case.get("unit") and any(
            r["id"] in alignment["failures"] and r.get("unit") == case["unit"] for r in rows):
        print("ledger: the protected success must be a distinct unit", file=sys.stderr)
        return 2
    digest = None
    if args.result in ("held", "fixed"):
        digest = replayEvidence(args.evidence, case)
        if not digest:
            print("ledger: --evidence needs passing JSONL results for this unit", file=sys.stderr)
            return 2
    row = make_row("replay", alignment["subject"], args.result, alignment=alignment["id"], unit=args.unit,
                   source="replay", note=args.note, evidence=args.evidence, evidence_sha256=digest)
    append(values["ledger"], [row])
    print(status_line(alignment_status(alignment, load(values["ledger"]), values), values))
    return 0


def cmd_align_revert(args, values) -> int:
    rows = load(values["ledger"])
    alignment = next((row for row in alignments(rows) if row["id"] == args.alignment), None)
    if alignment is None:
        print(f"ledger: no alignment {args.alignment}", file=sys.stderr)
        return 2
    append(values["ledger"], [make_row("align-event", alignment["subject"], "reverted", alignment=alignment["id"], note=args.note)])
    print(f"{alignment['id']} reverted")
    return 0


def cmd_align_status(args, values) -> int:
    rows = load(values["ledger"])
    chosen = [row for row in alignments(rows) if not args.alignment or row["id"] == args.alignment]
    if not chosen:
        print("ledger: no alignments")
    for alignment in chosen:
        status = alignment_status(alignment, rows, values)
        if args.json:
            print(json.dumps(status))
        else:
            print(status_line(status, values))
            print(f"  change: {status['change']}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="tree-eval")
    parser.add_argument("--root", default=None)
    groups = parser.add_subparsers(dest="group", required=True)

    ledger = groups.add_parser("ledger").add_subparsers(dest="command", required=True)

    add = ledger.add_parser("add")
    add.add_argument("--kind", required=True, choices=[kind for kind in VALIDITY if kind not in ("alignment", "align-event")])
    add.add_argument("--subject", required=True)
    add.add_argument("--label", required=True)
    for name in ("unit", "group", "predicted", "severity", "source", "evidence", "note", "supersedes", "alignment", "session",
                 "question", "finding"):
        add.add_argument(f"--{name}", default=None)
    add.add_argument("--started-at")
    add.add_argument("--exposure", action="append")
    add.add_argument("--cause", default=None, choices=CAUSES)
    add.add_argument("--confidence", type=float, default=None)
    add.add_argument("--cost", type=float, default=None)
    add.set_defaults(handler=cmd_add)

    review = ledger.add_parser("review")
    review.add_argument("file")
    review.add_argument("--subject", required=True)
    review.add_argument("--session", default=None)
    review.set_defaults(handler=cmd_review)

    batch = ledger.add_parser("batch")
    batch.add_argument("file")
    batch.add_argument("--subject", required=True)
    batch.add_argument("--group", required=True)
    batch.add_argument("--kind", default="claim", choices=["claim", "miss", "decision"])
    batch.add_argument("--session", default=None)
    batch.add_argument("--question", default=None)
    batch.set_defaults(handler=cmd_batch)

    shared = ledger.add_parser("overlap")
    shared.add_argument("--question", default=None)
    shared.set_defaults(handler=cmd_overlap)

    judge = ledger.add_parser("judge")
    judge.add_argument("claim")
    judge.add_argument("verdict", choices=["upheld", "overturned"])
    judge.add_argument("--subject", default="coordinator:claude")
    judge.add_argument("--cause", default=None, choices=CAUSES)
    judge.add_argument("--note", default=None)
    judge.set_defaults(handler=cmd_judge)

    sample = ledger.add_parser("sample")
    sample.add_argument("--group", default=None)
    sample.add_argument("--n", type=int, default=None)
    sample.set_defaults(handler=cmd_sample)

    report = ledger.add_parser("report")
    report.add_argument("--subject", default=None)
    report.add_argument("--since", default=None)
    report.set_defaults(handler=cmd_report)

    floor = ledger.add_parser("floors")
    floor.add_argument("--tree", default=None)
    floor.set_defaults(handler=cmd_floors)

    failure = ledger.add_parser("failures")
    failure.add_argument("--unaligned", action="store_true")
    failure.add_argument("--subject", default=None)
    failure.set_defaults(handler=cmd_failures)

    state = ledger.add_parser("state")
    state.add_argument("--session", default=None)
    state.set_defaults(handler=cmd_state)

    line = ledger.add_parser("line")
    line.add_argument("--session", default=None)
    line.add_argument("--turn-file", default=None)
    line.set_defaults(handler=cmd_line)

    fingerprint = ledger.add_parser("fingerprint")
    fingerprint.add_argument("--key", required=True)
    fingerprint.add_argument("--subject", required=True)
    fingerprint.add_argument("--before", required=True)
    fingerprint.add_argument("--sources", default="Source")
    fingerprint.set_defaults(handler=cmd_fingerprint)

    outcome = ledger.add_parser("outcomes")
    outcome.set_defaults(handler=cmd_outcomes)

    switch = groups.add_parser("realign")
    switch.add_argument("state", nargs="?", choices=["on", "off"])
    switch.set_defaults(handler=cmd_realign)

    align = groups.add_parser("align").add_subparsers(dest="command", required=True)

    opening = align.add_parser("open")
    opening.add_argument("--subject", required=True)
    opening.add_argument("--failures", required=True)
    opening.add_argument("--cause", default=None, choices=CAUSES)
    opening.add_argument("--change", default=None)
    opening.add_argument("--files", default=None)
    opening.add_argument("--mechanism")
    opening.add_argument("--finding")
    opening.add_argument("--replay", default=None)
    opening.add_argument("--waive", default=None)
    opening.set_defaults(handler=cmd_align_open)

    replay = align.add_parser("replay")
    replay.add_argument("alignment")
    replay.add_argument("unit")
    replay.add_argument("result", choices=list(VALIDITY["replay"]))
    replay.add_argument("--evidence")
    replay.add_argument("--note", default=None)
    replay.set_defaults(handler=cmd_align_replay)

    revert = align.add_parser("revert")
    revert.add_argument("alignment")
    revert.add_argument("--note", default=None)
    revert.set_defaults(handler=cmd_align_revert)

    status = align.add_parser("status")
    status.add_argument("alignment", nargs="?", default=None)
    status.add_argument("--json", action="store_true")
    status.set_defaults(handler=cmd_align_status)

    return parser


def main(argv: list[str]) -> int:
    args = build_parser().parse_args(argv)
    values = settings(project_root(args))
    try:
        return args.handler(args, values)
    except ValueError as error:
        print(f"ledger: {error}", file=sys.stderr)
        return 2
