#!/usr/bin/env python3
"""Refuse Claude's own edit to a file that an approved plan's delegated step owns, until that step
has gone through delegate-step.sh or has been declined with a reason.

A plan is a proposal in .claude/context/Proposals/Unimplemented/ or a feature plan in
.claude/context/Features/TechnicalImplementation/ whose Status is not Draft or Implemented. A step
is delegated when its section carries a `Writer: delegate` line, and it owns the files on its
`Files:` line. A file that a `Writer: claude` step of the same plan also lists is never refused,
and nothing under Tests/ is, since Claude writes the tests. The step is released once the
delegation log has a run or declined row for it (`delegate-step.sh` records the brief's `Step:`
line; `delegate-step.sh --decline <step> "<reason>"` records a decline).

Run as a PreToolUse check owed by the turn tree's implement action: the hook payload arrives on
standard input. It exits 2 with the reason on standard error to refuse, and 0 silently otherwise.
Inside a delegated run (CODEBOX_DELEGATE set) it allows everything."""

import csv
import glob
import json
import os
import re
import shlex
import sys
import tomllib

PLAN_FOLDERS = (".claude/context/Proposals/Unimplemented", ".claude/context/Features/TechnicalImplementation")
INACTIVE = ("draft", "implemented")
WRITERS = re.compile(r"\brefactor\.(edit|rewrite|encap|decap|replace|constexpr|const_exper|order|tidy|undo)\b")
SOURCE_PATH = re.compile(r"[\w./-]+\.(?:cpp|cc|cxx|h|hpp|mm)\b")
STATUS = re.compile(r"^>\s*Status:\s*(.+)$", re.MULTILINE)
STEP = re.compile(r"^###\s+Step\s+(\d+)\b", re.MULTILINE)
WRITER = re.compile(r"^\s*[-*]?\s*\**Writer:?\**:?\s*`?(delegate|claude)`?", re.MULTILINE | re.IGNORECASE)
FILES = re.compile(r"^\s*[-*]?\s*\**Files:?\**:?\s*(.+)$", re.MULTILINE | re.IGNORECASE)


def project_root(payload):
    """The project the hook runs for."""
    return os.environ.get("CLAUDE_PROJECT_DIR") or payload.get("cwd") or os.getcwd()


def delegation_log(root):
    """The delegation log named under [pipeline] in research.toml and its local overlay."""
    path = ".analyst/delegation.tsv"
    if os.path.isdir(os.path.join(root, "tooling", "analyst")):
        path = "tooling/analyst/delegation.tsv"
    for name in (".claude/research.toml", ".claude/research.local.toml"):
        layer = os.path.join(root, name)
        if os.path.isfile(layer):
            with open(layer, "rb") as handle:
                path = tomllib.load(handle).get("pipeline", {}).get("delegation_log", path)
    return os.path.join(root, path)


def released_steps(root):
    """Steps the log already has a run or a decline for."""
    path = delegation_log(root)
    if not os.path.isfile(path):
        return set()
    with open(path, newline="") as handle:
        rows = csv.DictReader(handle, delimiter="\t")
        return {row["step"] for row in rows if row.get("step") and row.get("kind") in ("run", "declined")}


def plan_steps(root):
    """Every step of every active plan as (step id, writer, files)."""
    steps = []
    for folder in PLAN_FOLDERS:
        for path in sorted(glob.glob(os.path.join(root, folder, "*.md"))):
            with open(path) as handle:
                text = handle.read()
            status = STATUS.search(text)
            if status is None or status.group(1).strip().lower().startswith(INACTIVE):
                continue
            plan = os.path.splitext(os.path.basename(path))[0]
            heads = list(STEP.finditer(text))
            for index, head in enumerate(heads):
                end = len(text)
                if index + 1 < len(heads):
                    end = heads[index + 1].start()
                section = text[head.end():end]
                writer = WRITER.search(section)
                listed = FILES.search(section)
                if writer is None or listed is None:
                    continue
                files = {item.strip("`*., ") for item in re.split(r"[,\s]+", listed.group(1)) if item.strip("`*., ")}
                steps.append((plan + "#" + head.group(1), writer.group(1).lower(), files))
    return steps


def relative(root, path):
    """A path as the plan writes it: relative to the project root."""
    if os.path.isabs(path):
        return os.path.relpath(path, root)
    return os.path.normpath(path)


def targets(root, payload):
    """The files this tool call would write."""
    tool = payload.get("tool_name", "")
    arguments = payload.get("tool_input") or {}
    if tool in ("Edit", "Write", "MultiEdit"):
        return {relative(root, arguments.get("file_path", ""))}
    command = arguments.get("command", "")
    if tool != "Bash" or not WRITERS.search(command):
        return set()
    found = {relative(root, match) for match in SOURCE_PATH.findall(command)}
    try:
        words = shlex.split(command, posix=True)
    except ValueError:
        words = command.split()
    for word in words:
        batch = os.path.join(root, os.path.expandvars(word))
        if os.path.isfile(batch) and not SOURCE_PATH.fullmatch(word):
            with open(batch, errors="replace") as handle:
                found.update(relative(root, line[4:].strip()) for line in handle if line.startswith("@@@ "))
    return found


def main():
    if os.environ.get("CODEBOX_DELEGATE"):
        return 0
    payload = json.load(sys.stdin)
    root = project_root(payload)
    wanted = {path for path in targets(root, payload) if path and not path.startswith("Tests/")}
    if not wanted:
        return 0
    steps = plan_steps(root)
    released = released_steps(root)
    claude_files = {}
    for step, writer, files in steps:
        if writer == "claude":
            claude_files.setdefault(step.split("#")[0], set()).update(files)
    refused = []
    for step, writer, files in steps:
        if writer != "delegate" or step in released:
            continue
        owned = (files & wanted) - claude_files.get(step.split("#")[0], set())
        if owned:
            refused.append((step, sorted(owned)))
    if not refused:
        return 0
    lines = [f"{', '.join(owned)} belongs to step {step}, which the plan gives to the delegated writer (Writer: delegate)." for step, owned in refused]
    lines.append("Write the step's tests and show them failing, write its brief with a first line `Step: <step>`, and run "
                 "`delegate-step.sh <brief>`; once it has run you review and fix its diff yourself. "
                 "If the step cannot be delegated after all, record why with "
                 "`delegate-step.sh --decline <step> \"<reason>\"` and then build it yourself.")
    print("\n".join(lines), file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
