"""Whether lines just written repeat code the tree already holds, reported beside the edit that
wrote them, so reuse is considered while the code is fresh rather than when someone next asks.

It reads repeating_subjects from find.py directly instead of parsing refactor.find's report, and
keeps only the segments that touch a line added this turn in the files it was asked about. The
report is information, not an instruction to extract: the Key Design Rules forbid lifting small
repeated segments into functions of their own."""

import argparse
import json
import os
import sys

from ..workspace import ROOT, SOURCES, current_session, source_files
from .find import TOKENS, repeating_subjects
from .turn import added_lines

MINIMUM_LINES = 5
SHOWN_LINES = 3


def repeats_touching(files, session, minimum):
    """The repeated segments of at least `minimum` lines with a copy on a line the turn added in
    one of `files`."""
    wanted = set(files)
    added = {spot for spot in added_lines(session) if spot[0] in wanted}
    if not added:
        return []
    kept = []
    for subject in repeating_subjects(source_files(), likeness=TOKENS):
        if subject.row.lines < minimum:
            continue
        touched = any((rel, line) in added
                      for rel, low, high in subject.row.copies for line in range(low, high + 1))
        if touched:
            kept.append(subject)
    return kept


def written_report(found, minimum):
    """The findings as a short note, or an empty string when there are none."""
    if not found:
        return ""
    out = ["repeat-check: %d segment(s) of %d+ identical lines touch code added this turn."
           % (len(found), minimum),
           "Check whether the new lines should reuse what already exists. Do not lift a small "
           "repeated segment into a new function for this - the Key Design Rules forbid it."]
    for subject in sorted(found, key=lambda one: (-one.row.lines, one.file, one.line)):
        copies = ", ".join("%s:%d-%d" % copy for copy in subject.row.copies)
        out.append("  %d lines x%d  %s" % (subject.row.lines, subject.row.count, copies))
        for text in subject.row.body[:SHOWN_LINES]:
            out.append("      | %s" % text)
    return "\n".join(out)


def source_target(path):
    """The project-relative Source/ C++ file a hook payload names, or None for anything else."""
    if not path:
        return None
    if not os.path.isabs(path):
        path = os.path.join(ROOT, path)
    rel = os.path.relpath(os.path.realpath(path), os.path.realpath(ROOT))
    if rel.startswith(SOURCES + os.sep) and rel.endswith((".cpp", ".h")):
        return rel
    return None


def main():
    """Run as a PostToolUse hook reading its payload from stdin, or over files named with
    --files for refactor.edit and for a person."""
    ap = argparse.ArgumentParser(prog="repeat-check")
    ap.add_argument("--hook", choices=("post-tool",), default=None)
    ap.add_argument("--files", nargs="*", default=[])
    ap.add_argument("--min-lines", type=int, default=MINIMUM_LINES)
    opts = ap.parse_args()

    session = current_session() or "none"
    files = [rel for rel in (source_target(one) for one in opts.files) if rel]
    if opts.hook == "post-tool":
        try:
            payload = json.load(sys.stdin)
        except ValueError:
            return 0
        session = payload.get("session_id") or session
        target = source_target(payload.get("tool_input", {}).get("file_path", ""))
        if target is None:
            return 0
        files = [target]

    report = written_report(repeats_touching(files, session, opts.min_lines), opts.min_lines)
    if not report:
        return 0
    if opts.hook == "post-tool":
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "PostToolUse",
                                                 "additionalContext": report}}))
        return 0
    print(report)
    return 0


if __name__ == "__main__":
    sys.exit(main())
