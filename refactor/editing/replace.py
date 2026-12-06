"""Renaming by retyping: the names a rewritten selection respells, and the edits clangd returns
for each of them."""

import bisect
import os
import re

from ..workspace import EDIT_ROOTS, ROOT, Refusal, read
from ..reading.cxx_text import KEYWORDS, line_at, line_offsets
from .encapsulate import parse_location
from ..reading.index import Clangd, uri_of

TOKEN = re.compile(r"""
    //[^\n]*
    | /\*.*?\*/
    | "(?:\\.|[^"\\])*"
    | '(?:\\.|[^'\\])*'
    | [A-Za-z_]\w*
    | \d+\.?\w* | \.\d+\w*
    | <<= | >>= | ->\* | \.\.\.
    | :: | -> | \+\+ | -- | << | >> | && | \|\|
    | [-+*/%&|^!<>=]=
    | \S
""", re.VERBOSE | re.DOTALL)

NAME = re.compile(r"[A-Za-z_]\w*")


def tokenize(code):
    """Every token of a C++ fragment as (spelling, offset), whitespace dropped.

    Strings and comments come back whole rather than blanked, so a replacement that alters one is
    a token that differs and is refused, instead of passing as equal and being silently dropped."""
    return [(m.group(0), m.start()) for m in TOKEN.finditer(code)]


def name_changes(original, replacement):
    """The (old, new, offset) the replacement respells, in the order the selection first reads them.

    Everything that is not a name has to match, because only a name has a symbol behind it to
    rename: a replacement that changed a literal or an operator would be asking for a text edit,
    which is the thing this command exists not to do."""
    before, after = tokenize(original), tokenize(replacement)
    if len(before) != len(after):
        raise Refusal("the replacement reads as %d token(s) and the selection as %d - a "
                      "replacement respells names and changes nothing else"
                      % (len(after), len(before)))

    mapping, order = {}, []
    for (old, offset), (new, _) in zip(before, after):
        if old == new:
            continue
        if NAME.fullmatch(old) is None or NAME.fullmatch(new) is None:
            raise Refusal("the replacement writes '%s' where the selection has '%s' - a "
                          "replacement respells names and changes nothing else" % (new, old))
        if old in KEYWORDS:
            raise Refusal("'%s' is a keyword, not a name with a symbol to rename" % old)
        if old in mapping:
            if mapping[old] != new:
                raise Refusal("the replacement respells %s as both %s and %s"
                              % (old, mapping[old], new))
            continue
        taken = [held for held, spelt in mapping.items() if spelt == new]
        if taken:
            raise Refusal("the replacement respells both %s and %s as %s, which would merge two "
                          "variables into one" % (taken[0], old, new))
        mapping[old] = new
        order.append((old, new, offset))

    kept = {old for (old, _), (new, _) in zip(before, after) if old == new}
    partial = sorted(set(mapping) & kept)
    if partial:
        raise Refusal("the replacement respells %s in one place and leaves it as it was in "
                      "another - a name is renamed everywhere in the selection or nowhere"
                      % ", ".join(partial))
    if not order:
        raise Refusal("the replacement is the selection - there is nothing to rename")
    return order


def rename_edits(session, rel, offs, offset, old, new):
    """{file: [(start, stop, text)]} for every reference clangd rewrites, refused in clangd's own
    words when it will not.

    clangd answers for the symbol under the offset, so a name that only looks the same elsewhere
    is left alone and a declaration in another file is rewritten with the uses."""
    line = bisect.bisect_right(offs, offset) - 1
    answer = session.call("textDocument/rename",
                          {"textDocument": {"uri": uri_of(rel)},
                           "position": {"line": line, "character": offset - offs[line]},
                           "newName": new})
    if not answer or not answer.get("changes"):
        detail = "it returned no edits"
        if session.last_error:
            detail = session.last_error.get("message", detail)
        raise Refusal("clangd will not rename %s to %s - %s" % (old, new, detail))

    found = {}
    for uri, spans in answer["changes"].items():
        where = os.path.relpath(os.path.realpath(uri[len("file://"):]), os.path.realpath(ROOT))
        if where.startswith(os.pardir) or not where.startswith(tuple(root + os.sep for root in EDIT_ROOTS)):
            raise Refusal("renaming %s would rewrite %s, which is outside %s"
                          % (old, where, " and ".join(root + "/" for root in EDIT_ROOTS)))
        where_offs = line_offsets(read(where))
        for span in spans:
            opens, closes = span["range"]["start"], span["range"]["end"]
            start = where_offs[opens["line"]] + opens["character"]
            stop = where_offs[closes["line"]] + closes["character"]
            found.setdefault(where, []).append((start, stop, span["newText"]))
    return found


def selection_span(rel, text, offs, start, end, start_col, end_col):
    """The byte span of the file the location names, whole lines when it named no columns."""
    lines = text.split("\n")
    if end > len(lines):
        raise Refusal("the selection runs past the end of %s" % rel)
    if start_col is None:
        return offs[start - 1], offs[end] - 1
    if end == start and end_col < start_col:
        raise Refusal("end column precedes start column")
    first = offs[start - 1] + start_col - 1
    last = min(offs[end - 1] + end_col, offs[end - 1] + len(lines[end - 1]))
    return first, last


def check_one_symbol(rel, offs, tokens, base, old, spans):
    """Refuse when the selection spells one name over two symbols, so only some of what was
    retyped would be renamed."""
    covered = {start for start, _, _ in spans}
    for spelt, offset in tokens:
        if spelt != old or base + offset in covered:
            continue
        raise Refusal("%s at %s:%d is not the same %s as the one renamed - the selection spells "
                      "one name over two symbols, so select the one meant"
                      % (old, rel, line_at(offs, base + offset), old))


def merge_edits(held, found, old, spelt_by):
    """Add one rename's edits to the edits already collected, refusing an overlap rather than
    letting two renames rewrite the same text."""
    for where, spans in found.items():
        taken = held.setdefault(where, [])
        for start, stop, built in spans:
            for at, to, _ in taken:
                if start < to and at < stop:
                    raise Refusal("renaming %s and %s would both rewrite %s at %d"
                                  % (spelt_by[(where, at)], old, where, start))
            spelt_by[(where, start)] = old
            taken.append((start, stop, built))


def anchor_columns(line):
    """{column: character} for every token that starts after other text on the line, so
    indentation is never an anchor and a string literal is one token rather than many."""
    return {m.start(): m.group(0)[0] for m in TOKEN.finditer(line) if line[:m.start()].strip()}


def aligned_run(lines, row, column, character):
    """(first, last) rows around `row` where `character` starts a token at `column`, or None when
    the run is a single line or nothing in it reaches the column across two or more spaces."""
    def holds(at):
        return (0 <= at < len(lines) and lines[at].strip()
                and anchor_columns(lines[at]).get(column) == character)

    first, last = row, row
    while holds(first - 1):
        first -= 1
    while holds(last + 1):
        last += 1
    padded = any(lines[at][column - 2:column] == "  " for at in range(first, last + 1))
    if last == first or not padded:
        return None
    return first, last


def realign(before, after, spans):
    """`after` with every aligned column a respelling moved padded back into one column.

    A rename adds no lines, so line i of `after` is line i of `before` with names respelled. A
    column is aligned when one character starts a token at the same column on consecutive lines
    and one of them reaches it across two or more spaces: the `(` of a header's declaration group,
    the `=` of an assignment block, the names after a padded type. Each run holding a respelled
    line is padded again into one column, keeping the gap its longest line had before."""
    old, new = before.split("\n"), after.split("\n")
    if len(old) != len(new):
        return after
    offs = line_offsets(before)
    shifts = {}
    for start, stop, built in spans:
        row = bisect.bisect_right(offs, start) - 1
        shifts.setdefault(row, []).append((stop - offs[row], len(built) - (stop - start)))

    runs = set()
    for row in shifts:
        for column, character in anchor_columns(old[row]).items():
            run = aligned_run(old, row, column, character)
            if run is not None:
                runs.add((column, run[0], run[1]))

    for column, first, last in sorted(runs):
        rows = range(first, last + 1)
        at = {row: column + sum(delta for edge, delta in shifts.get(row, []) if edge <= column) for row in rows}
        reach = {row: len(new[row][:at[row]].rstrip()) for row in rows}
        gap = column - max(len(old[row][:column].rstrip()) for row in rows)
        target = max(reach.values()) + gap
        for row in rows:
            new[row] = new[row][:reach[row]] + " " * (target - reach[row]) + new[row][at[row]:]
            shifts.setdefault(row, []).append((column + 1, target - at[row]))
    return "\n".join(new)


def cmd_replace(location, replacement, opts):
    """Rename every name the replacement respells, everywhere the compiler says that name is read."""
    rel, start, end, start_col, end_col = parse_location(location)
    text = read(rel)
    offs = line_offsets(text)
    span_start, span_stop = selection_span(rel, text, offs, start, end, start_col, end_col)
    if span_stop <= span_start:
        raise Refusal("the selection is empty")

    tokens = tokenize(text[span_start:span_stop])
    changes = name_changes(text[span_start:span_stop], replacement)

    session = Clangd()
    held, spelt_by, sites = {}, {}, 0
    try:
        session.start()
        session.open(rel)
        session.await_index()
        for old, new, offset in changes:
            found = rename_edits(session, rel, offs, span_start + offset, old, new)
            check_one_symbol(rel, offs, tokens, span_start, old, found.get(rel, []))
            merge_edits(held, found, old, spelt_by)
            sites += sum(len(spans) for spans in found.values())
    finally:
        session.stop()

    edits = {}
    for where, spans in held.items():
        original = read(where)
        body = original
        for at, to, built in sorted(spans, reverse=True):
            body = body[:at] + built + body[to:]
        edits[where] = realign(original, body, spans)

    spelt = ", ".join("%s as %s" % (old, new) for old, new, _ in changes)
    return edits, "respelled %s (%d site(s) in %d file(s))" % (spelt, sites, len(edits))
