"""Formatting the lines an edit changed, so emitted code matches the file it lands in."""

import difflib
import os
import shutil
import subprocess

from ..workspace import ROOT

LLVM_BINS = ("/opt/homebrew/opt/llvm/bin", "/usr/local/opt/llvm/bin")


def clang_format():
    """The clang-format binary, preferring the Homebrew LLVM the compile database was written for."""
    for base in LLVM_BINS:
        candidate = os.path.join(base, "clang-format")
        if os.path.exists(candidate):
            return candidate
    return shutil.which("clang-format")


def changed_ranges(before, after):
    """The 1-based line spans of the new text that differ from the old, merged where they touch."""
    old = before.split("\n")
    new = after.split("\n")
    spans = []
    for tag, _, _, j1, j2 in difflib.SequenceMatcher(None, old, new, autojunk=False).get_opcodes():
        if tag == "equal":
            continue
        low = j1 + 1
        high = max(j2, j1 + 1)
        if spans and low <= spans[-1][1] + 1:
            spans[-1][1] = max(spans[-1][1], high)
            continue
        spans.append([low, high])
    return [(low, high) for low, high in spans]


def format_changed(rel, before, after):
    """(text, note) - `after` with only the lines it changed reformatted.

    The text comes back untouched, and the note says why, when clang-format is absent or rejects
    the file: an unformatted edit is worth keeping, an abandoned refactor is not."""
    spans = changed_ranges(before, after)
    if not spans:
        return after, None
    binary = clang_format()
    if binary is None:
        return after, ("clang-format not found - %s left unformatted, run 'brew install llvm'" % rel)
    cmd = [binary, "--assume-filename=" + os.path.join(ROOT, rel), "--style=file"]
    for low, high in spans:
        cmd.append("--lines=%d:%d" % (low, high))
    proc = subprocess.run(cmd, input=after, capture_output=True, text=True, cwd=ROOT)
    if proc.returncode != 0 or not proc.stdout:
        detail = proc.stderr.strip().split("\n")[0] if proc.stderr.strip() else "no output"
        return after, "clang-format declined %s (%s) - left unformatted" % (rel, detail)
    return proc.stdout, None
