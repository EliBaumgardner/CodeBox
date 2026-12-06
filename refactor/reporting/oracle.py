"""Asking clang whether it would extract the same range, as a second opinion on the ranges this
tool refuses.

clang-refactor's extract action is marked work-in-progress and derives no parameters at all - it
emits a nullary static function and leaves the captured locals dangling - so it is worth nothing
as an oracle for a signature. What it does answer, and answer from the AST, is whether a range is
a coherent thing to lift at all, which is the half of the question a refusal turns on."""

import os
import re
import subprocess

from ..workspace import ROOT, Refusal, read
from .smell import compile_database, sdk_arguments
from .tidy import llvm_tool

LIFTED = re.compile(r"^\s*static\s+(.+?)\s+([A-Za-z_]\w*)\s*\((.*?)\)\s*\{", re.M)


class Verdict:
    """What clang made of the range: whether it would extract it, and what it emitted if so."""

    def __init__(self, accepted, signature, detail):
        self.accepted = accepted
        self.signature = signature
        self.detail = detail


def selection(rel, start, end):
    """The <file>:<line>:<col>-<line>:<col> clang-refactor wants, spanning whole lines."""
    lines = read(rel).split("\n")
    first = lines[start - 1]
    last = lines[end - 1]
    low = len(first) - len(first.lstrip()) + 1
    return "%s:%d:%d-%d:%d" % (os.path.join(ROOT, rel), start, low, end, len(last) + 1)


def consult(rel, start, end, newname):
    """clang's verdict on lifting those lines, or the refusal that names what stopped the ask."""
    binary = llvm_tool("clang-refactor")
    builddir = compile_database()
    cmd = [binary, "extract", "-p", builddir]
    for word in sdk_arguments():
        cmd.append(word)
    cmd += ["--selection=" + selection(rel, start, end), "--name=" + newname,
            os.path.join(ROOT, rel)]
    proc = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)
    text = proc.stdout
    found = LIFTED.search(text)
    if found is not None:
        return Verdict(True, "%s %s(%s)" % (found.group(1), found.group(2), found.group(3)), "")
    blocker = ""
    for line in proc.stderr.split("\n"):
        if "error:" in line:
            blocker = line.split("error:", 1)[1].strip()
            break
    return Verdict(False, None, blocker or "clang-refactor emitted no extraction")


def report(rel, start, end, newname):
    """Print clang's second opinion, saying plainly what it does and does not settle."""
    try:
        verdict = consult(rel, start, end, newname)
    except Refusal as err:
        print("refactor: oracle unavailable - %s" % err)
        return
    if verdict.accepted:
        print("refactor: oracle · clang-refactor would extract these lines, as %s"
              % verdict.signature)
        print("refactor: oracle · it derives no parameters, so only the range is corroborated")
        return
    print("refactor: oracle · clang-refactor would not extract these lines - %s" % verdict.detail)
