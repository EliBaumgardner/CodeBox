"""Statistical summaries, Wilson intervals, confidence floors, and alignment state computation."""

from __future__ import annotations

import math

from treeval.ledger_store import (
    FAILURE_KINDS,
    RATE_KIND,
    RATE_WORD,
    REALIGNED_ROLES,
    SEVERE,
    VALIDITY,
    role,
    when,
)


def validity(row: dict):
    if row["kind"] == "decision":
        return row["label"] == row.get("predicted")
    return VALIDITY[row["kind"]].get(row["label"])


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if n == 0:
        return 0.0, 1.0
    p = k / n
    denominator = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denominator
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denominator
    return max(0.0, centre - half), min(1.0, centre + half)


def tally(rows: list[dict]) -> tuple[int, int]:
    judged = [value for value in (validity(row) for row in rows) if value is not None]
    return sum(judged), len(judged)


def rate_text(k: int, n: int) -> str:
    if n == 0:
        return "0 of 0"
    low, high = wilson(k, n)
    return f"{k} of {n} [{low:.0%}-{high:.0%}]"


def rate_rows(rows: list[dict], subject: str) -> list[dict]:
    kind = RATE_KIND.get(role(subject))
    return [row for row in rows if row["subject"] == subject and row["kind"] == kind and row.get("source") != "replay"]


def failures(rows: list[dict]) -> list[dict]:
    return [row for row in rows
            if role(row["subject"]) in REALIGNED_ROLES and row["kind"] in FAILURE_KINDS and validity(row) is False]


def alignments(rows: list[dict]) -> list[dict]:
    return [row for row in rows if row["kind"] == "alignment"]


def unaligned(rows: list[dict]) -> list[dict]:
    reverted = {row.get("alignment") for row in rows if row["kind"] == "align-event" and row["label"] == "reverted"}
    covered = {failure for alignment in alignments(rows) if alignment["id"] not in reverted
               for failure in alignment.get("failures", [])}
    return [row for row in failures(rows) if row["id"] not in covered]


def recall(rows: list[dict], subject: str, severities=None) -> tuple[int, int]:
    def counted(row):
        return severities is None or row.get("severity") in severities
    found = sum(1 for row in rows if row["subject"] == subject and row["kind"] == "claim" and validity(row) and counted(row))
    missed = sum(1 for row in rows if row["subject"] == subject and row["kind"] == "miss" and counted(row))
    return found, found + missed


def alignment_status(alignment: dict, rows: list[dict], values: dict) -> dict:
    subject = alignment["subject"]
    targeted = set(alignment.get("failures", [])) & {row["id"] for row in rows}
    replays = [row for row in rows if row["kind"] == "replay" and row.get("alignment") == alignment["id"]]
    events = [row for row in rows if row["kind"] == "align-event" and row.get("alignment") == alignment["id"]]
    opened = when(alignment)
    recurred = [row for row in failures(rows)
                if row["subject"] == subject and row.get("cause") == alignment.get("cause")
                and row["id"] not in targeted and when(row) > opened]
    status = {"id": alignment["id"], "subject": subject, "cause": alignment.get("cause", ""),
              "opened": alignment["date"], "change": alignment.get("change", ""), "targeted": len(targeted),
              "fixed": len({row.get("unit") for row in replays if row["label"] == "fixed"} & targeted),
              "broke": sum(1 for row in replays if validity(row) is False), "recurred": len(recurred),
              "baseline": alignment.get("baseline", {"k": 0, "n": 0}), "online": {"k": 0, "n": 0}}
    if alignment["label"] == "waived":
        status["state"] = "waived"
        return status
    if any(row["label"] == "reverted" for row in events):
        status["state"] = "reverted"
        return status
    if not replays:
        status["state"] = "open"
        return status
    if status["broke"]:
        status["state"] = "replay-failed"
        return status
    if status["fixed"] < len(targeted):
        status["state"] = "replaying"
        return status
    replayed = max(when(row) for row in replays)
    after = [row for row in rate_rows(rows, subject) if when(row) > replayed]
    k, n = tally(after)
    status["online"] = {"k": k, "n": n}
    base = status["baseline"]
    if n < values["min_n"]:
        status["state"] = "replayed"
        return status
    low, high = wilson(k, n)
    if not base["n"]:
        status["state"] = "measured"
    elif low > base["k"] / base["n"]:
        status["state"] = "improved"
    elif high < base["k"] / base["n"]:
        status["state"] = "regressed"
    else:
        status["state"] = "unchanged"
    return status


def subject_summary(rows: list[dict], subject: str) -> dict:
    kind = RATE_KIND.get(role(subject))
    summary = {"subject": subject}
    if kind:
        summary["rate"] = tally(rate_rows(rows, subject))
        summary["word"] = RATE_WORD[kind]
    if kind == "claim":
        summary["exact"] = sum(1 for row in rate_rows(rows, subject) if row["label"] in ("confirmed", "stale"))
        summary["misses"] = sum(1 for row in rows if row["subject"] == subject and row["kind"] == "miss")
        summary["recall"] = recall(rows, subject)
        summary["severeRecall"] = recall(rows, subject, SEVERE)
        summary["unverified"] = sum(1 for row in rows if row["subject"] == subject and row["kind"] == "claim" and validity(row) is None)
        valid = summary["rate"][0]
        cost = sum(float(row.get("cost") or 0) for row in rows if row["subject"] == subject)
        if valid and cost:
            summary["costPerValid"] = cost / valid
    outcomes = [row for row in rows if row["subject"] == subject and row["kind"] == "outcome"]
    if outcomes:
        summary["outcomes"] = {label: sum(1 for row in outcomes if row["label"] == label) for label in VALIDITY["outcome"]}
    reports = [row for row in rows if row["subject"] == subject and row["kind"] == "report"]
    if reports:
        summary["reports"] = {label: sum(1 for row in reports if row["label"] == label) for label in VALIDITY["report"]}
    conclusions = [row for row in rows if row["subject"] == subject and row["kind"] == "conclusion"]
    if conclusions:
        summary["conclusions"] = {label: sum(1 for row in conclusions if row["label"] == label) for label in VALIDITY["conclusion"]}
    return summary


def summary_line(summary: dict) -> str:
    parts = []
    if "rate" in summary:
        parts.append(f"{summary['subject']} {rate_text(*summary['rate'])} {summary['word']}")
    else:
        parts.append(summary["subject"])
    if "exact" in summary:
        parts.append(f"{summary['exact']} exact")
    severe = summary.get("severeRecall")
    if summary.get("misses") and severe and severe[1]:
        parts.append(f"P0/P1 recall {severe[0]} of {severe[1]}")
    outcomes = summary.get("outcomes")
    if outcomes:
        parts.append(", ".join(f"{count} {label}" for label, count in outcomes.items() if count))
    conclusions = summary.get("conclusions")
    if conclusions:
        parts.append("conclusions " + ", ".join(f"{count} {label}" for label, count in conclusions.items() if count))
    return ", ".join(parts)


def subjects(rows: list[dict]) -> list[str]:
    return sorted({row["subject"] for row in rows if row["kind"] not in ("alignment", "align-event", "replay")})


def overlap(rows: list[dict], question: str | None) -> list[str]:
    by_question: dict[str, dict[str, set[str]]] = {}
    for row in rows:
        if row["kind"] == "claim" and validity(row) and row.get("question") and row.get("finding"):
            if question is None or row["question"] == question:
                by_question.setdefault(row["question"], {}).setdefault(row["subject"], set()).add(row["finding"])
    lines = []
    for name, finders in sorted(by_question.items()):
        if len(finders) < 2:
            continue
        everything = set().union(*finders.values())
        for subject, found in sorted(finders.items()):
            others = set().union(*(other for key, other in finders.items() if key != subject))
            lines.append(f"{name}: {subject} found {len(found)} of {len(everything)} valid findings, {len(found - others)} that no other finder did")
    return lines


def floors(rows: list[dict], subject: str, values: dict) -> list[str]:
    decisions = [row for row in rows if row["subject"] == subject and row["kind"] == "decision" and row.get("confidence") is not None]
    lines = []
    for predicted in sorted({row["predicted"] for row in decisions}):
        chosen = [row for row in decisions if row["predicted"] == predicted]
        found = {}
        for floor in sorted({float(row["confidence"]) for row in chosen}):
            above = [row for row in chosen if float(row["confidence"]) >= floor]
            k, n = tally(above)
            for name in ("directive", "block"):
                bar = values[f"{name}_precision"]
                if name not in found and n >= values["min_n"] and k / n >= bar:
                    found[name] = f"{floor:.2f} ({rate_text(k, n)})"
        k, n = tally(chosen)
        if n < values["min_n"]:
            lines.append(f"{subject} -> {predicted}: {n} labelled of the {values['min_n']} a floor needs ({rate_text(k, n)} right)")
            continue
        directive = found.get("directive", "not reached")
        block = found.get("block", "not reached")
        lines.append(f"{subject} -> {predicted}: {rate_text(k, n)} right; directive floor {directive}; block floor {block}")
    if not decisions:
        lines.append(f"{subject}: no labelled decisions with a confidence")
    return lines


def failure_line(row: dict) -> str:
    detail = " ".join(part for part in (row.get("severity", ""), row.get("cause", ""), row.get("unit", "")) if part)
    return f"{row['id']} {row['subject']} {row['kind']} {row['label']} {detail}".strip()


def status_line(status: dict, values: dict) -> str:
    base = status["baseline"]
    online = status["online"]
    text = f"{status['id']} {status['subject']} ({status['cause'] or 'no cause'}): {status['state']}"
    if status["state"] in ("open", "replaying", "replay-failed", "replayed", "measured", "improved", "unchanged", "regressed"):
        text += f"; replay fixed {status['fixed']} of {status['targeted']}"
        if status["broke"]:
            text += f", {status['broke']} broke"
    if online["n"] or status["state"] == "replayed":
        text += f"; online {rate_text(online['k'], online['n'])} of {values['min_n']} needed vs baseline {rate_text(base['k'], base['n'])}"
    if status["recurred"]:
        text += f"; recurred {status['recurred']}"
    return text
