"""Changing a function's parameter list and every call of it together: adding a parameter with the
argument each call passes, removing one the body never reads, or reordering them - with clangd
naming the declaration, the definition and every call, so a same-named function elsewhere is never
touched and a use that is not a call stops the change rather than being skipped."""

import os
import re

from ..workspace import EDIT_ROOTS, SOURCES, Refusal, read, source_files
from ..reading.cxx_scan import scan_functions
from ..reading.cxx_text import mask, match_brace, match_paren, line_offsets, simple_arg
from ..reading.index import ready_session, rel_of, uri_of


class ListSite:
    """One parenthesised list the change rewrites: a declaration's or definition's parameters, or
    a call's arguments, with the offsets of each item and of the brackets around them."""

    def __init__(self, rel, text, masked, name_offset, name, is_parameter_list):
        self.rel = rel
        self.name_offset = name_offset
        name_end = name_offset + len(name)
        after = re.match(r"\s*\(", masked[name_end:])
        if after is None:
            line = masked.count("\n", 0, name_offset) + 1
            raise Refusal("%s:%d uses the function other than by a call or a declaration - its "
                          "address is taken or it is named without being called" % (rel, line))
        self.open = name_end + after.end() - 1
        self.close = match_paren(masked, self.open)
        self.items = item_spans(masked, self.open + 1, self.close, is_parameter_list)
        self.texts = [text[start:end] for start, end in self.items]
        self.where = "%s:%d" % (rel, masked.count("\n", 0, name_offset) + 1)


def item_spans(masked, low, high, angles):
    """[(start, end)] of each comma-separated item between two offsets, trimmed of whitespace,
    splitting only on commas outside every bracket.

    Angle brackets count as brackets only in a parameter list, where a < always opens a template
    argument list; in a call's arguments it is far more often a comparison."""
    opening = "([{"
    closing = ")]}"
    if angles:
        opening += "<"
        closing += ">"
    spans = []
    depth = 0
    start = low
    for index in range(low, high + 1):
        ch = ","
        if index < high:
            ch = masked[index]
        if ch in opening:
            depth += 1
        elif ch in closing:
            depth = max(0, depth - 1)
        elif ch == "," and depth == 0:
            piece = masked[start:index]
            if piece.strip():
                lead = len(piece) - len(piece.lstrip())
                trail = len(piece.rstrip())
                spans.append((start + lead, start + trail))
            start = index + 1
    return spans


def has_default(parameter):
    """Whether a parameter carries a default argument."""
    return bool(re.search(r"=(?!=)", mask(parameter)))


def parameter_name(parameter):
    """The name a parameter declares, or None when it is unnamed."""
    head = re.split(r"=(?!=)", mask(parameter))[0]
    head = re.sub(r"\[[^\]]*\]\s*$", "", head.strip())
    found = re.search(r"([A-Za-z_]\w*)\s*$", head)
    if found is None:
        return None
    word = found.group(1)
    if len(head.split()) < 2 and not re.search(r"[&\*]", head):
        return None
    return word


class Target:
    """The one definition the command names, its declaration's scope, and the body it has."""

    def __init__(self, written):
        funcs = scan_functions(source_files())
        owner, _, name = written.rpartition("::")
        found = [f for f in funcs if f.name == name and f.owner == owner]
        if not owner:
            found = [f for f in funcs if f.name == name]
        if not found:
            raise Refusal("no definition of %s under %s/" % (written, SOURCES))
        if len(found) > 1:
            raise Refusal("%s has %d definitions (%s) - overloads are refused rather than chosen "
                          "between" % (written, len(found),
                                       ", ".join("%s:%d" % (f.file, f.start) for f in found)))
        self.func = found[0]
        self.name = name
        self.qualified = written
        if name == self.func.owner or name.startswith("~") or name.startswith("operator"):
            raise Refusal("%s is a constructor, destructor or operator - its signature is not "
                          "changed by this command" % written)
        self.text = read(self.func.file)
        self.masked = mask(self.text)
        offs = line_offsets(self.text)
        low = offs[self.func.start - 1]
        found_name = re.compile(r"\b%s\s*\(" % re.escape(name)).search(self.masked, low)
        if found_name is None:
            raise Refusal("cannot find the name %s in its definition" % name)
        self.name_offset = found_name.start()
        self.line = self.masked.count("\n", 0, self.name_offset)
        self.column = self.name_offset - offs[self.line]
        body_open = self.masked.index("{", match_paren(self.masked, found_name.end() - 1))
        self.body = self.masked[body_open + 1:match_brace(self.masked, body_open)]
        self.owner = self.func.owner


def locate_sites(target):
    """(declaration site or None, definition site, [call sites]) from clangd's references, refused
    when any reference is neither a call nor one of the two declarations."""
    session = ready_session()
    try:
        found = session.references_at(target.func.file, target.line, target.column)
        declared = session.call("textDocument/declaration",
                                {"textDocument": {"uri": uri_of(target.func.file)},
                                 "position": {"line": target.line, "character": target.column}})
    finally:
        session.stop()
    if isinstance(declared, dict):
        declared = [declared]
    declaration_at = None
    for item in declared or []:
        end = item["range"]["end"]
        spot = (rel_of(item["uri"]), end["line"], end["character"] - len(target.name))
        if spot != (target.func.file, target.line, target.column):
            declaration_at = spot

    texts = {}
    definition, declaration, calls = None, None, []
    for item in found:
        rel = rel_of(item["uri"])
        if not rel.startswith(tuple(root + os.sep for root in EDIT_ROOTS)):
            raise Refusal("%s is referenced from %s:%d, outside %s - a function "
                          "the framework calls keeps the framework's signature"
                          % (target.qualified, rel, item["range"]["start"]["line"] + 1,
                             " and ".join(root + "/" for root in EDIT_ROOTS)))
        if rel not in texts:
            text = read(rel)
            texts[rel] = (text, mask(text), line_offsets(text))
        text, masked, offs = texts[rel]
        start = item["range"]["start"]
        end = item["range"]["end"]
        offset = offs[end["line"]] + end["character"] - len(target.name)
        spot = (rel, masked.count("\n", 0, offset), offset - offs[masked.count("\n", 0, offset)])
        if spot == (target.func.file, target.line, target.column):
            definition = ListSite(rel, text, masked, offset, target.name, True)
        elif spot == declaration_at:
            declaration = ListSite(rel, text, masked, offset, target.name, True)
        elif (item.get("containerName") or "") == target.owner:
            raise Refusal("%s:%d declares %s a further time - a redeclaration is refused rather "
                          "than edited as a call" % (rel, start["line"] + 1, target.qualified))
        else:
            calls.append(ListSite(rel, text, masked, offset, target.name, False))
    if definition is None:
        raise Refusal("clangd did not report the definition of %s among its references"
                      % target.qualified)
    for site in [declaration, definition]:
        if site is not None and re.search(r"\b(virtual|override|final)\b",
                                           declaration_statement(texts[site.rel][1], site)):
            raise Refusal("%s is virtual or an override - changing its parameters would break "
                          "the overriding" % target.qualified)
    return declaration, definition, calls


def declaration_statement(masked, site):
    """The masked text of the declaration a site's name belongs to: from the end of whatever
    precedes it to the semicolon or brace that follows its parameter list."""
    start = max(masked.rfind(mark, 0, site.name_offset) for mark in ";{}") + 1
    ends = [found for found in (masked.find(";", site.close), masked.find("{", site.close))
            if found >= 0]
    end = min(ends) if ends else len(masked)
    return masked[start:end]


def insertion(site, index, written):
    """The (start, end, text) edit that puts `written` at position `index` of a list."""
    if index < len(site.items):
        start = site.items[index][0]
        return (start, start, written + ", ")
    if site.items:
        end = site.items[-1][1]
        return (end, end, ", " + written)
    return (site.open + 1, site.close, written)


def removal(site, index):
    """The (start, end, text) edit that takes item `index` out of a list with its separator."""
    items = site.items
    if index < len(items) - 1:
        return (items[index][0], items[index + 1][0], "")
    if index > 0:
        return (items[index - 1][1], items[index][1], "")
    return (items[0][0], items[0][1], "")


def reordering(site, order):
    """The (start, end, text) edit that rewrites a list's items in a new order, keeping the
    whitespace and line breaks between them where they were."""
    region = []
    cursor = site.open + 1
    text = read(site.rel)
    for position, (start, end) in enumerate(site.items):
        region.append(text[cursor:start])
        region.append(site.texts[order[position]])
        cursor = end
    region.append(text[cursor:site.close])
    return (site.open + 1, site.close, "".join(region))


def plan_add(opts, declaration, definition, calls):
    """The edits that add the parameter, and a note saying what they do."""
    count = len(definition.items)
    index = count if opts.at is None else opts.at
    if not 0 <= index <= count:
        raise Refusal("--at %d is outside 0..%d, the positions a parameter can take" % (index, count))
    holder = declaration or definition
    defaulted_before = [text for text in holder.texts[:index] if has_default(text)]
    if defaulted_before and opts.default is None:
        raise Refusal("the parameter would follow %s, which has a default - give it one with "
                      "--default" % defaulted_before[-1])
    required_after = [text for text in holder.texts[index:] if not has_default(text)]
    if required_after and opts.default is not None:
        raise Refusal("a defaulted parameter cannot come before %s, which has no default - add "
                      "it after the last parameter without one" % required_after[0])
    if opts.passed is None:
        if opts.default is None or index != count:
            raise Refusal("calls must pass the new parameter - give the argument with --pass, or "
                          "append it at the end with a --default the calls can rely on")
    edits = []
    written = opts.add
    with_default = written
    if opts.default is not None:
        with_default = "%s = %s" % (written, opts.default)
    edits.append((definition.rel, insertion(definition, index,
                                            with_default if declaration is None else written)))
    if declaration is not None:
        edits.append((declaration.rel, insertion(declaration, index, with_default)))
    for call in calls:
        if opts.passed is None:
            continue
        if len(call.items) < index:
            raise Refusal("%s passes %d argument(s) and leans on defaults before position %d - "
                          "spell those out first" % (call.where, len(call.items), index))
        edits.append((call.rel, insertion(call, index, opts.passed)))
    passed = ""
    if opts.passed is not None:
        passed = ", passing %s at %d call(s)" % (opts.passed, len(calls))
    return edits, "added %s at position %d of %s%s" % (written, index, opts.target, passed)


def plan_remove(opts, target, declaration, definition, calls):
    """The edits that remove the parameter, and a note saying what they do."""
    names = [parameter_name(text) for text in definition.texts]
    if opts.remove not in names:
        raise Refusal("%s has no parameter named %s - its parameters are %s"
                      % (opts.target, opts.remove, ", ".join(n or "<unnamed>" for n in names)))
    index = names.index(opts.remove)
    if re.search(r"\b%s\b" % re.escape(opts.remove), target.body):
        raise Refusal("the body of %s still reads %s - remove those uses first"
                      % (opts.target, opts.remove))
    edits = [(definition.rel, removal(definition, index))]
    if declaration is not None:
        edits.append((declaration.rel, removal(declaration, index)))
    dropped = 0
    for call in calls:
        if len(call.items) <= index:
            continue
        if not simple_arg(call.texts[index]):
            raise Refusal("%s passes %s for %s - dropping it could drop a side effect"
                          % (call.where, call.texts[index], opts.remove))
        edits.append((call.rel, removal(call, index)))
        dropped += 1
    return edits, "removed %s from %s, dropping it at %d call(s)" % (opts.remove, opts.target,
                                                                      dropped)


def plan_order(opts, declaration, definition, calls):
    """The edits that reorder the parameters and every call's arguments, and a note."""
    count = len(definition.items)
    try:
        order = [int(word) for word in opts.order.split(",")]
    except ValueError:
        raise Refusal("--order takes the old positions in their new order, e.g. 2,0,1")
    if sorted(order) != list(range(count)):
        raise Refusal("--order must name each of positions 0..%d once" % (count - 1))
    holder = declaration or definition
    if any(has_default(text) for text in holder.texts):
        raise Refusal("%s has default arguments - reordering around them is refused"
                      % opts.target)
    edits = [(definition.rel, reordering(definition, order))]
    if declaration is not None:
        edits.append((declaration.rel, reordering(declaration, order)))
    for call in calls:
        if len(call.items) != count:
            raise Refusal("%s passes %d argument(s) for %d parameters" % (call.where,
                                                                          len(call.items), count))
        if sum(1 for text in call.texts if not simple_arg(text)) > 1:
            raise Refusal("%s passes more than one argument that is not a plain name or literal "
                          "- reordering them could reorder their side effects" % call.where)
        edits.append((call.rel, reordering(call, order)))
    return edits, "reordered the parameters of %s to %s at %d call(s)" % (opts.target,
                                                                          opts.order, len(calls))


def apply_to_texts(edits):
    """{file: new text} from (file, (start, end, text)) edits, refused when two overlap - a call
    nested in another call's argument that both need changing."""
    by_file = {}
    for rel, edit in edits:
        by_file.setdefault(rel, []).append(edit)
    out = {}
    for rel, pending in by_file.items():
        pending.sort(key=lambda one: (one[0], one[1]))
        for previous, current in zip(pending, pending[1:]):
            if current[0] < previous[1]:
                raise Refusal("two changes overlap in %s at offset %d - a call nested in another "
                              "call's argument - change them by hand" % (rel, current[0]))
        text = read(rel)
        for start, end, written in sorted(pending, reverse=True):
            text = text[:start] + written + text[end:]
        out[rel] = text
    return out


def cmd_signature(opts):
    """({file: new text}, note) for the one change the options ask for."""
    chosen = [flag for flag in (opts.add, opts.remove, opts.order) if flag is not None]
    if len(chosen) != 1:
        raise Refusal("give exactly one of --add, --remove or --order")
    target = Target(opts.target)
    declaration, definition, calls = locate_sites(target)
    if opts.add is not None:
        edits, note = plan_add(opts, declaration, definition, calls)
    elif opts.remove is not None:
        edits, note = plan_remove(opts, target, declaration, definition, calls)
    else:
        edits, note = plan_order(opts, declaration, definition, calls)
    return apply_to_texts(edits), note
