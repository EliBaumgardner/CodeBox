"""Markdown review-table and TSV batch parsers for ledger ingestion."""

from __future__ import annotations

import re
from pathlib import Path

from treeval.ledger_store import CAUSES, VALIDITY, make_row


def split_cells(line: str) -> list[str]:
    return [cell.strip() for cell in re.split(r"(?<!\\)\|", line.strip().strip("|"))]


def markdown_tables(text: str) -> dict[str, list[dict]]:
    tables: dict[str, list[dict]] = {}
    heading, header = "", None
    for line in text.splitlines():
        if line.startswith("#"):
            heading, header = line.lstrip("#").strip().lower(), None
        elif line.startswith("|"):
            cells = split_cells(line)
            if header is None:
                header = [cell.lower() for cell in cells]
                tables.setdefault(heading, [])
            elif not all(set(cell) <= set("-: ") for cell in cells):
                tables[heading].append(dict(zip(header, cells)))
        else:
            header = None
    return tables


def column(row: dict, word: str) -> str:
    for key, value in row.items():
        if key.startswith(word):
            return value
    return ""


def first_word(cell: str) -> str:
    match = re.search(r"[A-Za-z][A-Za-z-]*", cell.replace("*", ""))
    return match.group(0).lower() if match else ""


def severity_of(cell: str) -> str:
    match = re.search(r"P[0-3]", cell.upper())
    return match.group(0) if match else ""


def cause_of(cell: str) -> str:
    word = first_word(cell)
    return word if word in CAUSES else ""


def review_rows(path: Path, root: Path, subject: str, session: str, known: set[str]) -> tuple[list[dict], list[str]]:
    text = path.read_text(encoding="utf-8")
    try:
        group = str(path.resolve().relative_to(root))
    except ValueError:
        group = str(path)
    rows, skipped = [], []
    verdict = re.search(r"^>\s*Verdict:\s*(.+)$", text, re.MULTILINE)
    if verdict and f"{group}#report" not in known:
        label = verdict.group(1).strip().rstrip(".").lower()
        if label in VALIDITY["report"]:
            rows.append(make_row("report", subject, label, unit=f"{group}#report", group=group, source="review", session=session))
    tables = markdown_tables(text)
    for heading, kind in (("claim ledger", "claim"), ("missed findings", "miss")):
        for entry in tables.get(heading, []):
            number = column(entry, "#")
            unit = f"{group}#{'m' if kind == 'miss' else ''}{number}"
            if not number or unit in known:
                continue
            label = "missed" if kind == "miss" else first_word(column(entry, "verdict"))
            if label not in VALIDITY[kind]:
                skipped.append(f"{unit}: verdict {column(entry, 'verdict')!r}")
                continue
            claim = column(entry, "claim") or column(entry, "finding")
            rows.append(make_row(kind, subject, label, unit=unit, group=group, source="review", session=session,
                                 severity=severity_of(column(entry, "severity")), cause=cause_of(column(entry, "cause")),
                                 evidence=column(entry, "where"), note=claim[:300]))
    return rows, skipped


def batch_rows(path: Path, subject: str, group: str, kind: str, session: str, question: str | None) -> list[dict]:
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        cells = line.split("\t")
        if not line.strip() or cells[0].strip().lower() == "label":
            continue
        cells += [""] * (7 - len(cells))
        label, unit, severity, cause, evidence, note, finding = (cell.strip() for cell in cells[:7])
        rows.append(make_row(kind, subject, label, unit=f"{group}#{unit}", group=group, source="review", session=session,
                             severity=severity_of(severity), cause=cause.lower(), evidence=evidence, note=note,
                             question=question, finding=finding))
    return rows
