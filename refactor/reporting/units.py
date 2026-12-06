"""The units a TreeJev tree runs over (`treejev run <tree> --units-file`): one per match of a pattern,
each carrying what a reader would look up before judging it - the function the match sits in, the
class that owns it, whether constructing that class runs the match, what its constructors call
directly, and the constructors themselves. The facts are measured here so the tree spends its questions on meaning alone."""

import json
import os
import re

from ..workspace import SOURCES, Refusal, gated_files, read, source_files
from ..reading.cxx_blocks import opens_lambda
from ..reading.cxx_scan import scan_functions
from ..reading.cxx_text import KEYWORDS, line_offsets, mask, match_brace
from .turn import added_lines, session_id

BODY_LINES = 120

CLASS_OPENING = re.compile(r"^[ \t]*(?:template\s*<[^>]*>\s*)?(?:class|struct)\s+([A-Za-z_]\w*)\b[^;{]*\{", re.M)


def scoped_files(paths):
    """The .cpp and .h files under the paths given, from every gated root, or the whole source tree
    when none are."""
    if not paths:
        return source_files()
    every = gated_files()
    roots = [os.path.normpath(p) for p in paths]
    found = [rel for rel in every if any(rel == root or rel.startswith(root + os.sep) for root in roots)]
    if not found:
        raise Refusal("no .cpp or .h file under %s" % ", ".join(paths))
    return found


def pattern_matches(pattern, files):
    """(file, line, column, text) of every line whose code, with strings and comments blanked, matches."""
    try:
        compiled = re.compile(pattern)
    except re.error as err:
        raise Refusal("the pattern does not compile: %s" % err)
    found = []
    for rel in files:
        text = read(rel)
        lines = text.split("\n")
        for number, code in enumerate(mask(text).split("\n"), start=1):
            hit = compiled.search(code)
            if hit:
                found.append((rel, number, hit.start(), lines[number - 1].strip()))
    return found


def class_at(rel, line):
    """The innermost class or struct whose braces hold the line, or "" when none does."""
    masked = mask(read(rel))
    owner = ""
    narrowest = None
    for m in CLASS_OPENING.finditer(masked):
        first = masked.count("\n", 0, m.start()) + 1
        last = masked.count("\n", 0, match_brace(masked, m.end() - 1)) + 1
        if first <= line <= last and (narrowest is None or last - first < narrowest):
            owner = m.group(1)
            narrowest = last - first
    return owner


def function_text(func):
    """A function's definition with its line numbers, cut at BODY_LINES."""
    lines = read(func.file).split("\n")
    last = min(func.end, func.start + BODY_LINES - 1)
    shown = ["%d  %s" % (n, lines[n - 1]) for n in range(func.start, last + 1)]
    if last < func.end:
        shown.append("[%d more lines]" % (func.end - last))
    return "\n".join(shown)


def in_lambda(masked, offset):
    """Whether any brace still open at this offset opens a lambda body, so the code there runs
    when the lambda is called rather than where it is written."""
    opened = []
    for i, c in enumerate(masked[:offset]):
        if c == "{":
            opened.append(i)
        elif c == "}" and opened:
            opened.pop()
    return any(opens_lambda(masked, brace) for brace in opened)


def offset_of(masked, line):
    """The offset at which a 1-based line starts."""
    return line_offsets(masked)[line - 1]


def direct_calls(func):
    """The names a function calls directly - not from inside a lambda, which runs later."""
    masked = mask(read(func.file))
    start = offset_of(masked, func.start + 1)
    end = offset_of(masked, func.end)
    called = set()
    for m in re.finditer(r"\b([A-Za-z_]\w*)\s*\(", masked[start:end]):
        if m.group(1) not in KEYWORDS and not in_lambda(masked, start + m.start()):
            called.add(m.group(1))
    return called


def construction_path(target, owned):
    """The chain of the class's own functions by which one of its constructors calls `target`
    directly, as "Owner::Owner -> Owner::a -> Owner::target", or "" when no constructor does."""
    names = {f.name for f in owned}
    bodies = {}
    for f in owned:
        bodies.setdefault(f.name, set()).update(direct_calls(f) & names)
    starts = [f.name for f in owned if f.kind == "ctor" and not f.name.startswith("~")]
    queue = [[name] for name in starts]
    seen = set(starts)
    while queue:
        path = queue.pop(0)
        if path[-1] == target.name and target.kind != "ctor":
            return " -> ".join("%s::%s" % (target.owner, step) for step in path)
        for callee in sorted(bodies.get(path[-1], ())):
            if callee not in seen:
                seen.add(callee)
                queue.append(path + [callee])
    return ""


def reach(func, owned, inside_lambda):
    """Whether constructing the owner runs the match, in words: no when the match sits in a
    lambda or no constructor calls its function directly, yes with how when one does."""
    if inside_lambda:
        return "no - the match sits inside a lambda, which runs when it is called"
    if func is None:
        return "no - the match is in a member initializer outside any function"
    if func.kind == "ctor" and not func.name.startswith("~"):
        return "yes - the match is in the constructor body itself"
    path = construction_path(func, owned)
    if path:
        return "yes - a constructor calls it directly: " + path
    return "no - no constructor of the owner calls %s directly" % func.name


def unit_for(rel, line, column, text, funcs, by_owner):
    """One unit: the match and everything a judge of it needs from the code around it."""
    enclosing = [f for f in funcs if f.file == rel and f.start <= line <= f.end]
    unit = {"id": "%s:%d" % (rel, line), "file": rel, "line": line, "matchLine": text}
    if enclosing:
        func = min(enclosing, key=lambda f: f.end - f.start)
        owner = func.owner
        unit["function"] = func.name
        unit["functionKind"] = func.kind
        unit["functionBody"] = function_text(func)
    else:
        func = None
        owner = class_at(rel, line)
        unit["function"] = "none"
        unit["functionKind"] = "member initializer"
        lines = read(rel).split("\n")
        unit["functionBody"] = "\n".join("%d  %s" % (n, lines[n - 1]) for n in range(max(1, line - 8), min(len(lines), line + 8) + 1))
    masked = mask(read(rel))
    owned = by_owner.get(owner, [])
    constructors = [f for f in owned if f.kind == "ctor" and not f.name.startswith("~")]
    called = set()
    for f in constructors:
        called |= direct_calls(f)
    unit["owner"] = owner or "none"
    unit["reach"] = reach(func, owned, in_lambda(masked, offset_of(masked, line) + column))
    unit["constructorCalls"] = ", ".join(sorted(called)) or "none"
    unit["constructors"] = "\n\n".join(function_text(f) for f in constructors) or "none"
    return unit


def touched(rel, line, added, funcs, by_owner):
    """Whether the turn's added lines reach a match: the line itself, the function it sits in, or a
    constructor of the class that owns it - an edit to any of them can change the verdict."""
    if (rel, line) in added:
        return True
    enclosing = [f for f in funcs if f.file == rel and f.start <= line <= f.end]
    owner = class_at(rel, line)
    if enclosing:
        owner = min(enclosing, key=lambda f: f.end - f.start).owner
    spans = enclosing + [f for f in by_owner.get(owner, []) if f.kind == "ctor" and not f.name.startswith("~")]
    return any((f.file, n) in added for f in spans for n in range(f.start, f.end + 1))


def cmd_units(opts):
    """Print one JSON unit per match of the pattern, ready for treejev run --units-file. With
    --diff, only the matches this turn's added lines reach, and an empty list when there are none."""
    files = scoped_files(opts.paths)
    found = pattern_matches(opts.pattern, files)
    added = set()
    if opts.diff:
        added = added_lines(session_id(opts.session))
        if not found or not added:
            print("[]")
            return 0
    if not found:
        raise Refusal("nothing under %s matches %s" % (", ".join(opts.paths) or SOURCES, opts.pattern))
    funcs = scan_functions(source_files())
    by_owner = {}
    for f in funcs:
        if f.owner:
            by_owner.setdefault(f.owner, []).append(f)
    if opts.diff:
        found = [match for match in found if touched(match[0], match[1], added, funcs, by_owner)]
    units = [unit_for(rel, line, column, text, funcs, by_owner) for rel, line, column, text in found]
    print(json.dumps(units, indent=2))
    return 0
