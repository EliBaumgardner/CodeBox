"""Where a function over the length limit could be split: runs of its own top-level statements,
cut at the blank lines that already group them, long enough to bring it under the limit and shaped
the way refactor.encap will accept.

readability.sh used to name a lift only when one braced block was 30 lines on its own and said
"the split has to be chosen by hand" otherwise. A long function made of short paragraphs - which is
most of them - now gets candidates too. They are candidates: --verify asks refactor.encap to dry-run
each one, and whether a run is a real concept rather than an arbitrary slice stays a judgement."""

import os
import re
import subprocess

from ..workspace import ROOT, TOOL, Refusal, read, source_files
from ..reading.cxx_scan import scan_functions
from ..reading.cxx_text import KEYWORDS, mask

MAXIMUM_LINES = 80
MINIMUM_SPLIT = 30
SHOWN = 3
VERIFY_LIMIT = 10
CONTINUES_AFTER_BRACE = ("else", "while", "catch", ";", ",", ")")
DECLARATION = re.compile(r"^\s*(?:(?:const|constexpr|static|auto)\s+)*[A-Za-z_][\w:<>,\*&\s]*?[\s\*&]"
                         r"([A-Za-z_]\w*)\s*(?:=|\{|;|\()")


class Statement:
    """One statement at the function body's top level: its first and last line, and its text."""

    def __init__(self, first, last, text):
        self.first = first
        self.last = last
        self.text = text


class Candidate:
    """A run of statements that could be lifted: its lines, how long it is, and how long the
    function is left once one call stands in its place."""

    def __init__(self, first, last, remaining):
        self.first = first
        self.last = last
        self.lines = last - first + 1
        self.remaining = remaining


def body_bounds(text, masked, func):
    """(offset after the opening brace, offset of the closing brace) of a scanned definition."""
    offs = [0]
    for line in text.split("\n"):
        offs.append(offs[-1] + len(line) + 1)
    opened = masked.index("{", offs[func.start - 1])
    depth = 0
    for index in range(opened, len(masked)):
        if masked[index] == "{":
            depth += 1
        elif masked[index] == "}":
            depth -= 1
            if depth == 0:
                return opened + 1, index
    raise Refusal("the body of %s never closes" % func.name)


def next_word(masked, index):
    """The first word or punctuation mark after an offset, skipping whitespace."""
    found = re.match(r"\s*([A-Za-z_]\w*|\S)", masked[index:])
    if found is None:
        return ""
    return found.group(1)


def top_level_statements(text, masked, low, high):
    """The statements between two offsets at brace depth zero, each ending at a semicolon outside
    every bracket or at a closing brace that nothing continues."""
    statements = []
    depth = 0
    start = None
    for index in range(low, high):
        ch = masked[index]
        if start is None:
            if ch.isspace():
                continue
            start = index
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
        ended = depth == 0 and ch == ";"
        if depth == 0 and ch == "}" and next_word(masked, index + 1) not in CONTINUES_AFTER_BRACE:
            ended = True
        if ended:
            first = masked.count("\n", 0, start) + 1
            last = masked.count("\n", 0, index) + 1
            statements.append(Statement(first, last, text[start:index + 1]))
            start = None
    return statements


def paragraphs(statements, lines):
    """The statements grouped where a blank line already separates them."""
    groups = []
    for statement in statements:
        between = lines[groups[-1][-1].last:statement.first - 1] if groups else []
        if groups and not any(not line.strip() for line in between):
            groups[-1].append(statement)
        else:
            groups.append([statement])
    return groups


def declared_names(statement):
    """The local a top-level statement declares, when it declares one."""
    found = DECLARATION.match(mask(statement.text))
    if found is None or found.group(1) in KEYWORDS:
        return []
    head = mask(statement.text).split("=")[0]
    if re.match(r"\s*(return|if|for|while|switch|else|do|case)\b", head):
        return []
    return [found.group(1)]


def refused_by_encap(run, after):
    """Why the run cannot be lifted as it stands, read from its text, or None when nothing
    stops it: a return inside it crosses the boundary, a local it declares is never read - a
    guard whose scope is its lifetime - or more than one local it declares stays in use after it."""
    text = "\n".join(statement.text for statement in run)
    if re.search(r"\breturn\b", mask(text)):
        return "a return crosses the boundary"
    for index, statement in enumerate(run):
        rest = "\n".join(one.text for one in run[index + 1:]) + "\n" + after
        for name in declared_names(statement):
            if not re.search(r"\b%s\b" % re.escape(name), mask(rest)):
                return "%s is never read - a guard whose lifetime the lift would shorten" % name
    live = [name for statement in run for name in declared_names(statement)
            if re.search(r"\b%s\b" % re.escape(name), mask(after))]
    if len(live) > 1:
        return "%s stay in use after it" % " and ".join(live)
    return None


def candidates(func, maximum=MAXIMUM_LINES, minimum=MINIMUM_SPLIT):
    """The runs of whole paragraphs between `minimum` and `maximum` lines long that nothing in
    their text rules out - those that bring the function to `maximum` lines or under first,
    shortest first. A longer run would only move the length into the function it creates."""
    text = read(func.file)
    masked = mask(text)
    lines = text.split("\n")
    low, high = body_bounds(text, masked, func)
    groups = paragraphs(top_level_statements(text, masked, low, high), lines)
    length = func.end - func.start + 1
    found = []
    for first in range(len(groups)):
        for last in range(first, len(groups)):
            run = [statement for group in groups[first:last + 1] for statement in group]
            span_first, span_last = run[0].first, run[-1].last
            span = span_last - span_first + 1
            if span < minimum or span > maximum or span >= length - 2:
                continue
            after = "\n".join(statement.text for group in groups[last + 1:] for statement in group)
            if refused_by_encap(run, after) is not None:
                continue
            found.append(Candidate(span_first, span_last, length - span + 1))
    found.sort(key=lambda one: (one.remaining > maximum, one.lines, one.first))
    return found


def encap_accepts(func, candidate):
    """Whether refactor.encap, dry-run on the candidate, would perform the extraction."""
    proc = subprocess.run([os.path.join(TOOL, "refactor.py"), "encap",
                           "%s:%d-%d" % (func.file, candidate.first, candidate.last),
                           "splitCandidate", "--dry-run", "--no-build"],
                          cwd=ROOT, capture_output=True, text=True)
    return proc.returncode == 0


def functions_named(written):
    """The scanned definitions an Owner::name, a name, or a file:line picks out."""
    funcs = scan_functions(source_files())
    located = re.fullmatch(r"(.+\.(?:cpp|h)):(\d+)", written)
    if located:
        rel, line = located.group(1), int(located.group(2))
        return [f for f in funcs if f.file == rel and f.start <= line <= f.end]
    owner, _, name = written.rpartition("::")
    return [f for f in funcs if f.name == name and (not owner or f.owner == owner)]


def cmd_split(opts):
    """Print the split candidates for each function the argument names."""
    funcs = functions_named(opts.target)
    if not funcs:
        raise Refusal("no function definition matches %s" % opts.target)
    for index, func in enumerate(funcs):
        if index:
            print("")
        length = func.end - func.start + 1
        qualified = func.name
        if func.owner:
            qualified = "%s::%s" % (func.owner, func.name)
        found = candidates(func)
        if opts.porcelain:
            for one in found[:1]:
                print("C\t%s\t%d\t%d\t%d\t%d" % (func.file, one.first, one.last, one.lines,
                                                 one.remaining))
            continue
        print("split  %s  %s:%d  %d lines (limit %d)" % (qualified, func.file, func.start, length,
                                                         MAXIMUM_LINES))
        shown = []
        tried = 0
        for one in found:
            if len(shown) == SHOWN or tried == VERIFY_LIMIT:
                break
            if any(one.first <= other.last and other.first <= one.last for other in shown):
                continue
            if opts.fast:
                shown.append(one)
                continue
            tried += 1
            if encap_accepts(func, one):
                shown.append(one)
        if not shown:
            reason = "no run of whole statements %d-%d lines long is free of a crossing return, " \
                     "an unread guard and a second live local" % (MINIMUM_SPLIT, MAXIMUM_LINES)
            if tried:
                reason = "refactor.encap refused all %d run(s) that passed the text checks" % tried
            print("  %s - the split has to be chosen by hand" % reason)
            continue
        for one in shown:
            verdict = "  (encap dry-run accepts)"
            if opts.fast:
                verdict = "  (unverified)"
            print("  refactor.encap %s:%d-%d <name>   (%d lines, leaves %d)%s"
                  % (func.file, one.first, one.last, one.lines, one.remaining, verdict))
    return 0
