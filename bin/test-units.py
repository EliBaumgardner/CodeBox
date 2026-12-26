#!/usr/bin/env python3
"""Print one JSON unit per Catch2 test case, ready for `treejev run --units-file`, so a tree can
judge what each test protects.

Run from a repository's root as `test-units.py [--diff] [--session ID] [paths...]`. The paths are
files or folders, `Tests` when none is given. With `--diff` only the test cases this turn wrote are
printed: those whose TEST_CASE line is among the lines turn-scope.sh reports as added for the
session. A unit carries what a judge needs without opening the file: the test's name and tags, its
body with line numbers, its assertion lines, the statements that are not declarations or
assertions, and the headers the file includes."""

import json
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from refactor.workspace import cxx_suffixes

HERE = os.path.dirname(os.path.abspath(__file__))
CASE = re.compile(r'^(TEST_CASE|TEMPLATE_TEST_CASE|SCENARIO)\s*\(\s*"((?:[^"\\]|\\.)*)"\s*(?:,\s*"([^"]*)")?')
ASSERTION = re.compile(r'^\s*(CHECK|REQUIRE|CHECK_FALSE|REQUIRE_FALSE|CHECK_THAT|REQUIRE_THAT|CHECK_NOTHROW|REQUIRE_NOTHROW|CHECK_THROWS\w*|REQUIRE_THROWS\w*|STATIC_REQUIRE\w*|STATIC_CHECK\w*|FAIL\w*|SUCCEED)\s*\(')
INCLUDE = re.compile(r'^\s*(?:#include|import)\s+[<"]?([^>";]+?)[>"]?\s*;?\s*$')
TEST_HEADERS = ("catch2/", "Support/", "JuceKit/", "std")
BODY_LIMIT = 160


def test_files(paths):
    """Every C++ file under the given files and folders."""
    found = []
    for path in paths:
        if os.path.isfile(path):
            found.append(path)
            continue
        for folder, _, names in os.walk(path):
            found.extend(os.path.join(folder, name) for name in names if name.endswith(cxx_suffixes()))
    return sorted(found)


def added_lines(session):
    """{(file, line)} of every line the turn added, as turn-scope.sh measures it."""
    proc = subprocess.run([os.path.join(HERE, "turn-scope.sh"), "--added", session], capture_output=True, text=True)
    found = set()
    for row in proc.stdout.split("\n"):
        rel, _, line = row.rpartition(":")
        if rel and line.isdigit():
            found.add((rel, int(line)))
    return found


def case_end(lines, first):
    """The index of the line that closes the test case opened at lines[first]."""
    for index in range(first + 1, len(lines)):
        if lines[index].startswith("}"):
            return index
    return len(lines) - 1


def statement_lines(body):
    """The body's lines that are neither blank, a brace, nor an assertion."""
    kept = []
    for number, row in body:
        text = row.strip()
        if not text or text in ("{", "}", "};") or ASSERTION.match(row):
            continue
        kept.append((number, row))
    return kept


def numbered(rows):
    """Lines printed as `number  text`."""
    return "\n".join("%d  %s" % (number, row) for number, row in rows)


def units_of(rel):
    """One unit per test case in a file."""
    with open(rel, encoding="utf-8") as handle:
        lines = handle.read().split("\n")
    headers = [m.group(1) for m in (INCLUDE.match(row) for row in lines) if m]
    under_test = [header for header in headers if not header.startswith(TEST_HEADERS)]
    units = []
    for index, row in enumerate(lines):
        match = CASE.match(row)
        if not match:
            continue
        last = case_end(lines, index)
        body = [(number + 1, lines[number]) for number in range(index, last + 1)]
        assertions = [(number, text) for number, text in body if ASSERTION.match(text)]
        shown = body[:BODY_LIMIT]
        units.append({
            "id": "%s:%d" % (rel, index + 1),
            "file": rel,
            "line": index + 1,
            "name": match.group(2),
            "tags": match.group(3) or "none",
            "body": numbered(shown),
            "assertions": numbered(assertions) or "none",
            "assertionCount": str(len(assertions)),
            "statements": numbered(statement_lines(body[1:])) or "none",
            "headers": ", ".join(under_test) or "none",
        })
    return units


def main(arguments):
    diff = "--diff" in arguments
    session = os.environ.get("TREEJEV_SESSION") or os.environ.get("CLAUDE_CODE_SESSION_ID") or "none"
    paths = []
    skip = False
    for position, word in enumerate(arguments):
        if skip:
            skip = False
            continue
        if word == "--session":
            session = arguments[position + 1]
            skip = True
        elif word != "--diff":
            paths.append(word)
    paths = [path for path in (paths or ["Tests"]) if os.path.exists(path)]
    units = []
    for rel in test_files(paths):
        units.extend(units_of(rel))
    if diff:
        added = added_lines(session)
        units = [unit for unit in units if (unit["file"], unit["line"]) in added]
    print(json.dumps(units, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
