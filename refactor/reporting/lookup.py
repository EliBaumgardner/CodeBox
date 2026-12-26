"""Reading the tree by symbol rather than by text: every reference to a name, every function that
calls one, and the definition or class body a name stands for, answered by clangd and the scanner
instead of by grep and a line range."""

import collections
import os
import re

from ..workspace import SOURCES, Refusal, read, source_files
from ..reading.cxx_scan import scan_functions
from ..reading.cxx_text import mask, match_brace
from ..reading.index import ready_session, rel_of, uri_of

SYMBOL_KINDS = {5: "class", 6: "method", 7: "property", 8: "field", 9: "constructor",
                10: "enum", 12: "function", 13: "variable", 14: "constant", 22: "enumerator",
                23: "struct", 26: "type parameter"}
CALLABLE_KINDS = {6, 9, 12}
ASSIGNMENT = re.compile(r"\s*(?:\+\+|--|[-+*/%|&^]?=(?!=)|<<=|>>=)")
STEP_BEFORE = re.compile(r"(?:\+\+|--)\s*$")


def split_name(written):
    """(owner, name) of a symbol written as Name or Owner::Name, the owner empty for the first."""
    owner, _, name = written.rpartition("::")
    if not re.fullmatch(r"~?[A-Za-z_]\w*", name):
        raise Refusal("%s is not a name - write Name or Owner::Name" % written)
    return owner, name


def owned_by(symbol, owner):
    """Whether the symbol's container is the owner, allowing the container to be qualified
    further out than the owner was written."""
    container = symbol.get("containerName") or ""
    if not owner:
        return True
    return container == owner or container.endswith("::" + owner)


def resolve_symbols(session, written, kinds=None):
    """The symbols a written name picks out, refused when it picks out none."""
    owner, name = split_name(written)
    found = [s for s in session.symbols(name) if owned_by(s, owner)]
    if kinds is not None:
        found = [s for s in found if s.get("kind") in kinds]
    if not found:
        noun = "symbol"
        if kinds is not None:
            noun = "function"
        raise Refusal("clangd knows no %s named %s" % (noun, written))
    return found


def name_position(symbol):
    """(file, 0-based line, 0-based column) of the symbol's own name.

    clangd's symbol location spans the whole declaration, which for a function defined out of
    line starts at its return type rather than at its name, and a query there asks about the
    type. The name is the first whole-word match of it from the start of that span."""
    at = symbol["location"]
    rel = rel_of(at["uri"])
    lines = read(rel).split("\n")
    start = at["range"]["start"]
    end_line = at["range"]["end"]["line"]
    pattern = re.compile(r"\b%s\b" % re.escape(symbol["name"]))
    for line in range(start["line"], min(end_line, len(lines) - 1) + 1):
        offset = 0
        if line == start["line"]:
            offset = start["character"]
        found = pattern.search(mask(lines[line]), offset)
        if found:
            return rel, line, found.start()
    return rel, start["line"], start["character"]


def symbol_label(symbol):
    """How one symbol is headed in a report: its qualified name, its kind, and where it is
    declared."""
    container = symbol.get("containerName") or ""
    qualified = symbol["name"]
    if container:
        qualified = "%s::%s" % (container, qualified)
    at = symbol["location"]
    return "%s  (%s, declared %s:%d)" % (qualified, SYMBOL_KINDS.get(symbol.get("kind"), "symbol"),
                                        rel_of(at["uri"]), at["range"]["start"]["line"] + 1)


def use_of(line_text, column, name, is_declaration):
    """What one reference does with the name, read from the characters around it: declares it,
    calls it, writes it, or reads it."""
    if is_declaration:
        return "decl"
    after = line_text[column + len(name):]
    before = line_text[:column]
    if re.match(r"\s*(?:<[^;()]*>)?\s*\(", after):
        return "call"
    if ASSIGNMENT.match(after) or STEP_BEFORE.search(before):
        return "write"
    return "read"


def reference_rows(symbol, found):
    """{file: [(line, use, container, text)]} for one symbol's references, in file order.

    A function is declared wherever a reference sits in the scope that owns it - the class body,
    or the namespace for a free function - because every call sits inside some function. clangd
    names no scope at all for a declaration in a module unit's class body, so a reference with no
    scope is a declaration too."""
    declared = name_position(symbol)
    scope = symbol.get("containerName") or ""
    lines_of = {}
    rows = {}
    for item in found:
        rel = rel_of(item["uri"])
        if rel.startswith(os.pardir):
            continue
        if rel not in lines_of:
            lines_of[rel] = read(rel).split("\n")
        start = item["range"]["start"]
        text = lines_of[rel][start["line"]]
        is_declaration = (rel, start["line"], start["character"]) == declared
        if symbol.get("kind") in CALLABLE_KINDS:
            is_declaration = is_declaration or (item.get("containerName") or "") in ("", scope)
        use = use_of(text, start["character"], symbol["name"], is_declaration)
        rows.setdefault(rel, []).append((start["line"] + 1, use, item.get("containerName") or "",
                                         text.strip()))
    for rel in rows:
        rows[rel].sort()
    return rows


def print_rows(rows):
    """Print references grouped by file, each with its line, use, enclosing scope and text."""
    for rel in sorted(rows):
        print("  %s" % rel)
        for line, use, container, text in rows[rel]:
            scope = ""
            if container:
                scope = "  [%s]" % container
            print("    %5d  %-5s  %s%s" % (line, use, text, scope))


def cmd_refs(opts):
    """Every reference to the named symbol, with what each one does with it."""
    session = ready_session()
    try:
        symbols = resolve_symbols(session, opts.symbol)
        answers = []
        for symbol in symbols:
            answers.append((symbol, session.references_at(*name_position(symbol))))
    finally:
        session.stop()
    for index, (symbol, found) in enumerate(answers):
        if index > 0:
            print("")
        rows = reference_rows(symbol, found)
        total = sum(len(one) for one in rows.values())
        use_filter = getattr(opts, "use", None)
        if use_filter:
            rows = {rel: [row for row in one if row[1] == use_filter] for rel, one in rows.items()}
            rows = {rel: one for rel, one in rows.items() if one}
        shown = sum(len(one) for one in rows.values())
        print("refs  %s" % symbol_label(symbol))
        summary = "  %d reference(s) in %d file(s)" % (total, len(reference_rows(symbol, found)))
        if use_filter:
            summary = "%s, %d of them %s" % (summary, shown, use_filter)
        print(summary)
        print_rows(rows)
    return 0


def cmd_callers(opts):
    """Every function that calls the named one, with the lines it calls from."""
    session = ready_session()
    try:
        symbols = resolve_symbols(session, opts.symbol, CALLABLE_KINDS)
        answers = []
        for symbol in symbols:
            answers.append((symbol, session.incoming_calls(*name_position(symbol))))
    finally:
        session.stop()
    for index, (symbol, calls) in enumerate(answers):
        if index > 0:
            print("")
        print("callers  %s" % symbol_label(symbol))
        sites = sum(len(lines) for _, lines in calls)
        print("  %d call(s) from %d function(s)" % (sites, len(calls)))
        ordered = sorted(calls, key=lambda call: (rel_of(call[0]["uri"]), min(call[1] or [0])))
        for caller, lines in ordered:
            rel = rel_of(caller["uri"])
            text = read(rel).split("\n")
            name = caller["name"]
            if caller.get("detail"):
                name = "%s  %s" % (name, caller["detail"])
            print("  %s  %s" % (rel, name))
            for line in sorted(lines):
                print("    %5d  %s" % (line + 1, text[line].strip()))
    return 0


def call_key(item):
    """Where a call hierarchy item's name sits, which tells two functions apart however they
    are spelt."""
    start = item["selectionRange"]["start"]
    return (item["uri"], start["line"], start["character"])


def item_name(item):
    """A call hierarchy item's name, qualified by the scope clangd gives as its detail."""
    if item.get("detail"):
        return "%s::%s" % (item["detail"], item["name"])
    return item["name"]


def reach_from(session, symbols):
    """Every function a walk from the symbols can run, followed through clangd's outgoing calls
    and, at each call of a function under the source tree, through every override of it.

    Returns (reached, left): reached maps each function under the source tree to (item, the key
    of the function that first called it or None for a start, the 0-based line of that call or
    None, whether only an override reaches it); left maps where each function not followed sits
    - "in" a folder of the project such as JUCE or the tests, or "outside the project" - to how many
    there are. Only functions under the source tree are walked into, because the rest is not the
    program's code: a library's own calls, or a test double overriding a virtual."""
    tree = os.path.normpath(SOURCES)
    inside = tree + os.sep
    if tree == os.curdir:
        inside = ""
    reached = {}
    left = {}
    queue = collections.deque()
    for symbol in symbols:
        rel, line, column = name_position(symbol)
        session.open(rel)
        for item in session.call("textDocument/prepareCallHierarchy",
                                 {"textDocument": {"uri": uri_of(rel)},
                                  "position": {"line": line, "character": column}}) or []:
            reached[call_key(item)] = (item, None, None, False)
            queue.append(item)
    while queue:
        caller = queue.popleft()
        for callee, lines in session.outgoing_calls(caller):
            first_line = min(lines or [0])
            landings = [(callee, False)]
            callee_rel = rel_of(callee["uri"])
            if callee_rel.startswith(inside) and not callee_rel.startswith(os.pardir):
                landings += [(found, True) for found in session.overrides(callee)]
            for item, through_override in landings:
                key = call_key(item)
                rel = rel_of(item["uri"])
                if key in reached or key in left:
                    continue
                if not rel.startswith(inside) or rel.startswith(os.pardir):
                    place = "outside the project"
                    if not rel.startswith(os.pardir):
                        place = "in " + rel.split("/")[0]
                    left[key] = place
                    continue
                reached[key] = (item, call_key(caller), first_line, through_override)
                queue.append(item)
    counts = collections.Counter(left.values())
    return reached, dict(counts)


def chain_to(reached, key):
    """The functions from a start of the walk down to the one at key, each with the line of the
    call that leads to the next."""
    chain = []
    while key is not None:
        item, parent, line, through_override = reached[key]
        chain.append((item, line, through_override))
        key = parent
    chain.reverse()
    return chain


def cmd_reach(opts):
    """Every function of the source tree the named one can run, with the call that first reaches
    each; with --to, the chain of calls by which it reaches the other, or that it does not."""
    session = ready_session()
    try:
        symbols = resolve_symbols(session, opts.symbol, CALLABLE_KINDS)
        reached, left = reach_from(session, symbols)
    finally:
        session.stop()
    print("reach  %s" % "; ".join(symbol_label(symbol) for symbol in symbols))
    starts = sum(1 for entry in reached.values() if entry[1] is None)
    found = len(reached) - starts
    by_override = sum(1 for entry in reached.values() if entry[3])
    print("  %d function(s) under %s/ reached, %d of them only through an override of a virtual"
          % (found, SOURCES.rstrip("/"), by_override))
    if left:
        print("  not walked into: %s" % ", ".join("%d %s" % (count, place)
                                                 for place, count in sorted(left.items())))
    print("  not seen: calls through a function pointer, a std::function or a stored callback")
    target = getattr(opts, "to", None)
    if target:
        owner, name = split_name(target)
        matches = [key for key, entry in reached.items()
                   if entry[0]["name"] == name and (not owner or (entry[0].get("detail") or "") == owner
                                                    or (entry[0].get("detail") or "").endswith("::" + owner))]
        if not matches:
            print("  %s is not reached" % target)
            return 0
        for key in sorted(matches):
            print("  chain to %s" % item_name(reached[key][0]))
            for item, line, through_override in chain_to(reached, key):
                rel = rel_of(item["uri"])
                how = ""
                if through_override:
                    how = "  (override)"
                at = item["selectionRange"]["start"]["line"] + 1
                print("    %s:%d  %s%s" % (rel, at, item_name(item), how))
        return 0
    rows = []
    for key, (item, parent, line, through_override) in reached.items():
        if parent is None:
            continue
        caller = reached[parent][0]
        how = ""
        if through_override:
            how = "  (override)"
        rows.append((rel_of(item["uri"]), item["selectionRange"]["start"]["line"] + 1,
                     item_name(item), item_name(caller), rel_of(caller["uri"]), line + 1, how))
    for rel, at, name, caller, caller_rel, call_line, how in sorted(rows):
        print("  %s:%d  %s%s  <- %s  %s:%d" % (rel, at, name, how, caller, caller_rel, call_line))
    return 0


def print_numbered(rel, low, high):
    """Print lines low..high of a file with their numbers, the way a reader cites them."""
    lines = read(rel).split("\n")
    for number in range(low, min(high, len(lines)) + 1):
        print("%6d  %s" % (number, lines[number - 1]))


def class_spans(name):
    """(file, first line, last line) of every braced class or struct body named `name`."""
    spans = []
    for rel in source_files():
        text = read(rel)
        masked = mask(text)
        for m in re.finditer(r"^[ \t]*(?:template\s*<[^>]*>\s*)?(?:class|struct)\s+"
                             + re.escape(name) + r"\b[^;{]*\{", masked, re.M):
            close = match_brace(masked, m.end() - 1)
            first = masked.count("\n", 0, m.start()) + 1
            last = masked.count("\n", 0, close) + 1
            spans.append((rel, first, last))
    return spans


def cmd_show(opts):
    """Print the definition a name stands for: a function's body, or a class's declaration."""
    owner, name = split_name(opts.symbol)
    funcs = scan_functions(source_files())
    matches = [f for f in funcs if f.name == name and (not owner or f.owner == owner)]
    classes = []
    if not owner:
        classes = class_spans(name)
    if not matches and not classes:
        raise Refusal("no function or class named %s is defined under %s/" % (opts.symbol, SOURCES))
    shown = 0
    for rel, low, high in classes:
        if shown:
            print("")
        print("%s:%d-%d  class %s" % (rel, low, high, name))
        print_numbered(rel, low, high)
        shown += 1
    for f in sorted(matches, key=lambda one: (one.file, one.start)):
        if shown:
            print("")
        qualified = f.name
        if f.owner:
            qualified = "%s::%s" % (f.owner, f.name)
        print("%s:%d-%d  %s" % (f.file, f.start, f.end, qualified))
        print_numbered(f.file, f.start, f.end)
        shown += 1
    return 0
