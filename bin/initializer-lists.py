#!/usr/bin/env python3
"""Check the layout of constructor member initializer lists, or print the refactor.edit batch that
lays them out.

A list of two or more initializers puts each on its own line: the first after the `: ` on a line
indented four columns past the constructor's signature, every other one two columns further in,
under the first, with its comma at the end of the line before. Every initializer's ( or { stands in
one column, one past the longest name, so the arguments start together. A base-class initializer
takes part in the column unless its name is more than BASE_SLACK characters longer than the longest
member's; it then keeps its ( against its name and the members align among themselves. An
initializer whose arguments span lines is reported and left alone, since it belongs in the body.

    initializer-lists.py [--touched <file>] <files...>     one line per list out of layout
    initializer-lists.py --batch <files...>                 the refactor.edit batch that fixes them

--touched names a file of `path:line` entries; only the lists holding one of them are reported."""

import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from refactor.reading.cxx_text import line_at, line_offsets, mask, match_paren

BASE_SLACK = 10
STEP_INDENT = 4
NOT_CONSTRUCTORS = {"if", "for", "while", "switch", "catch", "return", "sizeof", "decltype", "alignof", "noexcept"}
NAME_BEFORE = re.compile(r"((?:[A-Za-z_]\w*::)*~?[A-Za-z_]\w*)\s*$")
ITEM_NAME = re.compile(r"\s*((?:[A-Za-z_]\w*::)*[A-Za-z_]\w*(?:<[^(){};]*>)?)(\s*)([({])")


def matching(masked, start):
    if masked[start] == "(":
        return match_paren(masked, start)
    depth = 0
    for i in range(start, len(masked)):
        if masked[i] == "{":
            depth += 1
        elif masked[i] == "}":
            depth -= 1
            if depth == 0:
                return i
    return -1


def previous_code(masked, pos):
    i = pos - 1
    while i >= 0 and masked[i].isspace():
        i -= 1
    return i


def parse_items(masked, colon):
    """The initializers after one `:`, each as (name start, name end, opener, closer), or None when
    the text after the colon is not an initializer list ending at a body brace."""
    items = []
    pos = colon + 1
    while True:
        hit = ITEM_NAME.match(masked, pos)
        if not hit:
            return None
        opener = hit.start(3)
        closer = matching(masked, opener)
        if closer < 0:
            return None
        items.append((hit.start(1), hit.end(1), opener, closer))
        pos = closer + 1
        while pos < len(masked) and masked[pos].isspace():
            pos += 1
        if pos < len(masked) and masked[pos] == ",":
            pos += 1
            continue
        if pos < len(masked) and masked[pos] == "{":
            return items
        return None


def initializer_lists(text):
    """Every constructor initializer list in one file: owner, signature line, colon and items."""
    masked = mask(text)
    found = []
    for colon in [m.start() for m in re.finditer(r"(?<!:):(?!:)", masked)]:
        close = previous_code(masked, colon)
        if close < 0:
            continue
        head = masked[:close + 1]
        while head.endswith("noexcept"):
            head = head[:-len("noexcept")].rstrip()
        if not head.endswith(")"):
            continue
        depth, open_paren = 0, -1
        for i in range(len(head) - 1, -1, -1):
            if head[i] == ")":
                depth += 1
            elif head[i] == "(":
                depth -= 1
                if depth == 0:
                    open_paren = i
                    break
        if open_paren < 0:
            continue
        name = NAME_BEFORE.search(masked[:open_paren])
        if not name or name.group(1).split("::")[-1] in NOT_CONSTRUCTORS:
            continue
        items = parse_items(masked, colon)
        if not items:
            continue
        found.append({"owner": name.group(1), "nameStart": name.start(1), "colon": colon, "items": items})
    return found


def is_base(name):
    return "::" in name or name[:1].isupper()


def layout(text, offs, found):
    """The text the list should read as, from the signature's last line through the last
    initializer, or None when an initializer spans lines."""
    lines = text.split("\n")
    signature_line = line_at(offs, found["nameStart"])
    indent = len(lines[signature_line - 1]) - len(lines[signature_line - 1].lstrip())
    colon_indent = " " * (indent + STEP_INDENT)
    names, arguments = [], []
    for start, end, opener, closer in found["items"]:
        if line_at(offs, opener) != line_at(offs, closer):
            return None
        names.append(text[start:end])
        arguments.append(text[opener:closer + 1])
    members = [n for n in names if not is_base(n)]
    widest_member = max((len(n) for n in members), default=0)
    aligned = [n for n in names if not is_base(n) or not members or len(n) <= widest_member + BASE_SLACK]
    column = max(len(n) for n in aligned)
    rows = []
    for index, (name, argument) in enumerate(zip(names, arguments)):
        lead = colon_indent + ": "
        if index > 0:
            lead = colon_indent + "  "
        padding = ""
        if name in aligned:
            padding = " " * (column - len(name))
        rows.append(lead + name + padding + argument)
    return ",\n".join(rows)


def current(text, offs, found):
    """The list as the file holds it: from the start of the colon's line, or from the colon itself
    when the signature shares that line, through the last initializer."""
    start = offs[line_at(offs, found["colon"]) - 1]
    close = found["items"][-1][3] + 1
    if text[start:found["colon"]].strip():
        return previous_code(mask(text), found["colon"]) + 1, close, "\n"
    return start, close, ""


def problems(text, offs, found):
    expected = layout(text, offs, found)
    if expected is None:
        return "an initializer's arguments span lines - assign it in the constructor body", None
    start, close, joint = current(text, offs, found)
    held = text[start:close]
    if held == expected and joint == "":
        return None, None
    return "is not one initializer per line with every ( in one column", (start, close, joint + expected)


def touched_lines(path):
    if not path:
        return None
    entries = set()
    with open(path) as handle:
        for line in handle:
            parts = line.strip().rsplit(":", 1)
            if len(parts) == 2 and parts[1].isdigit():
                entries.add((parts[0], int(parts[1])))
    return entries


def main(argv):
    batch = "--batch" in argv
    touched_path = None
    files = []
    words = iter(argv)
    for word in words:
        if word == "--batch":
            continue
        if word == "--touched":
            touched_path = next(words, None)
            continue
        files.append(word)
    touched = touched_lines(touched_path)
    out = []
    for path in files:
        with open(path) as handle:
            text = handle.read()
        offs = line_offsets(text)
        pairs = []
        for found in initializer_lists(text):
            if len(found["items"]) < 2:
                continue
            first = line_at(offs, found["nameStart"])
            last = line_at(offs, found["items"][-1][3])
            if touched is not None and not any((path, n) in touched for n in range(first, last + 1)):
                continue
            reason, fix = problems(text, offs, found)
            if reason is None:
                continue
            if not batch:
                out.append("  %s:%d  %s's initializer list %s" % (path, line_at(offs, found["colon"]), found["owner"], reason))
                continue
            if fix is not None:
                start, close, replacement = fix
                line_start = offs[line_at(offs, start) - 1]
                pairs.append((text[line_start:close], text[line_start:start] + replacement))
        if batch and pairs:
            out.append("@@@ " + path)
            for old, new in pairs:
                out.extend(["<<<", old, "===", new, ">>>"])
    if out:
        print("\n".join(out))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
