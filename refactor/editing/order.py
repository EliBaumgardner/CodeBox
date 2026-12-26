"""Order each class's out-of-line definitions by the order its header declares them.

    refactor.order Source/UI/Bars/Titlebar.cpp
    refactor.order all --check

The header is the source of truth: a class's definitions follow its member function declarations
from top to bottom, across its access sections, so whatever grouping the header holds the .cpp
reads in the same order. Free functions declared in another header follow that declaration order.

File-local helpers - internal functions, constants, anonymous namespaces - must be declared before
they are used, so each sits directly above its first user, or above the class's run when that user
is a constructor or destructor.

Headers are never rewritten. Only moves: no definition's text changes, which is why the result is
not reformatted."""

import os
import re

from ..workspace import ROOT, SOURCES, Refusal, beside, declares, implements, read, source_files
from ..reading.cxx_ast import cindex, loads_modules, unit_arguments


class Member:
    """One member function as the class declares it: where it is declared and which section."""

    def __init__(self, usr, name, kind, access, offset):
        self.usr = usr
        self.name = name
        self.kind = kind
        self.access = access
        self.offset = offset


class OwnerFacts:
    """Everything the ordering of one class needs: its members in header order and its header."""

    def __init__(self, key, name, header):
        self.key = key
        self.name = name
        self.header = header
        self.members = []
        self.free = False


MODULE_PREAMBLE = re.compile(r'\s*(?:export\s+)?(?:module|import)(?:\s+[\w.:]+|\s*:\s*[\w.]+|\s*"[^"]*"|\s*<[^>]*>)?\s*;')


def module_preamble(lines):
    """The last line of a module unit's preamble - its module line and its imports, which the
    language keeps above every declaration - or 0 in a file with none. Those lines stay at the
    head of the file with its includes; nothing is ordered past them."""
    last = 0
    for number, line in enumerate(lines, 1):
        if MODULE_PREAMBLE.match(line):
            last = number
    return last


class Unit:
    """A run of top-level lines in an implementing file: one definition, or adjacent declarations with no blank
    line between them, which move together."""

    def __init__(self, start, end):
        self.start = start
        self.end = end
        self.defined = set()
        self.refs = set()
        self.owner = None
        self.members = []


def parse(rel):
    """The translation unit of one implementing file, refused when clang could not read it, since
    an unresolved call would silently drop a helper's user and misplace it."""
    ci = cindex()
    args, unit = unit_arguments(rel)
    if not loads_modules(args):
        args = args + ["-fdelayed-template-parsing"]
    tu = ci.Index.create().parse(unit, args=args)
    for diagnostic in tu.diagnostics:
        if diagnostic.severity >= ci.Diagnostic.Error:
            raise Refusal("clang cannot parse %s, so its calls cannot be read: %s"
                          % (rel, diagnostic.spelling))
    return tu


def function_kinds():
    ci = cindex()
    return (ci.CursorKind.CXX_METHOD, ci.CursorKind.CONSTRUCTOR, ci.CursorKind.DESTRUCTOR,
            ci.CursorKind.FUNCTION_DECL, ci.CursorKind.FUNCTION_TEMPLATE,
            ci.CursorKind.CONVERSION_FUNCTION)


def class_kinds():
    ci = cindex()
    return (ci.CursorKind.CLASS_DECL, ci.CursorKind.STRUCT_DECL, ci.CursorKind.CLASS_TEMPLATE)


def in_file(cursor, path):
    where = cursor.location.file
    return where is not None and os.path.realpath(where.name) == path


def relative(path):
    return os.path.relpath(os.path.realpath(path), os.path.realpath(ROOT))


def references(cursor):
    """The functions and variables a definition names, in the order it first names them."""
    ci = cindex()
    found = []
    seen = set()
    wanted = (ci.CursorKind.DECL_REF_EXPR, ci.CursorKind.MEMBER_REF_EXPR, ci.CursorKind.CALL_EXPR,
              ci.CursorKind.OVERLOADED_DECL_REF)
    hits = []
    for node in cursor.walk_preorder():
        if node.kind not in wanted:
            continue
        target = node.referenced
        if target is None:
            continue
        usr = target.get_usr()
        if not usr:
            continue
        hits.append((node.extent.start.offset, usr))
    hits.sort()
    for _, usr in hits:
        if usr not in seen:
            seen.add(usr)
            found.append(usr)
    return found


def class_facts(owner, path_owner):
    """The member functions a class declares, in declaration order, with their access sections."""
    ci = cindex()
    facts = OwnerFacts(owner.get_usr(), owner.spelling, relative(owner.location.file.name))
    access = "private"
    if owner.kind == ci.CursorKind.STRUCT_DECL:
        access = "public"
    lines = read(facts.header).split("\n")
    for child in owner.get_children():
        if child.kind == ci.CursorKind.CXX_ACCESS_SPEC_DECL:
            access = child.access_specifier.name.lower()
            continue
        if child.kind in function_kinds() and in_file(child, path_owner) \
                and not expanded_from_macro(child, lines):
            facts.members.append(Member(child.get_usr(), child.spelling, child.kind, access,
                                        child.extent.start.offset))
    return facts


def expanded_from_macro(cursor, lines):
    """Whether the declaration is written by a macro, such as JUCE's non-copyable declarations,
    which stays where it is because the line holding it is not a declaration of its own."""
    text = lines[cursor.extent.start.line - 1].strip()
    return re.match(r"[A-Z][A-Z0-9_]*\s*\(", text) is not None


class Scan:
    """What every parsed translation unit says: the classes whose members are defined out of line
    and the top-level layout of each implementing file."""

    def __init__(self):
        self.owners = {}
        self.units = {}

    def add(self, rel):
        ci = cindex()
        tu = parse(rel)
        path = os.path.realpath(os.path.join(ROOT, rel))
        preamble = module_preamble(read(rel).split("\n"))
        cursors = [c for c in tu.cursor.get_children()
                   if in_file(c, path) and c.extent.start.line > preamble]
        units = []
        for cursor in cursors:
            start, end = cursor.extent.start.line, cursor.extent.end.line
            if units and start <= units[-1].end + 1:
                units[-1].end = max(units[-1].end, end)
            else:
                units.append(Unit(start, end))
            unit = units[-1]
            self.describe(cursor, unit, rel)
        self.units[rel] = units

    def describe(self, cursor, unit, rel):
        """Fill in what one top-level cursor defines, names and belongs to."""
        ci = cindex()
        for node in cursor.walk_preorder():
            if node.kind in function_kinds() or node.kind == ci.CursorKind.VAR_DECL:
                if node.semantic_parent is not None and node.semantic_parent.kind in class_kinds() \
                        and node.kind == ci.CursorKind.VAR_DECL:
                    continue
                usr = node.get_usr()
                if usr:
                    unit.defined.add(usr)
        unit.refs.update(references(cursor))
        functions = [cursor]
        if cursor.kind == ci.CursorKind.NAMESPACE:
            functions = list(cursor.get_children())
        for function in functions:
            if function.kind not in function_kinds() or not function.is_definition():
                continue
            parent = function.semantic_parent
            if cursor.kind == ci.CursorKind.NAMESPACE:
                continue
            if parent is not None and parent.kind in class_kinds():
                definition = parent.get_definition()
                if definition is None:
                    continue
                key = definition.get_usr()
                if key not in self.owners:
                    self.owners[key] = class_facts(definition,
                                                   os.path.realpath(definition.location.file.name))
                unit.owner = unit.owner or key
                unit.members.append(function.get_usr())
                continue
            canonical = function.canonical
            declared_elsewhere = canonical.location.file is not None and \
                os.path.realpath(canonical.location.file.name) != os.path.realpath(
                    os.path.join(ROOT, rel))
            if function.linkage == ci.LinkageKind.EXTERNAL and declared_elsewhere:
                key = "free:" + rel
                facts = self.owners.get(key)
                if facts is None:
                    facts = OwnerFacts(key, "free functions of " + rel, None)
                    facts.free = True
                    self.owners[key] = facts
                facts.members.append(Member(function.get_usr(), function.spelling, function.kind,
                                            "public", canonical.extent.start.offset))
                unit.owner = unit.owner or key
                unit.members.append(function.get_usr())


def owner_order(facts):
    """The class's member functions in header declaration order, with the constructors and
    destructor that a helper used by them is placed above the whole run for."""
    ci = cindex()
    members = sorted(facts.members, key=lambda m: m.offset)
    pinned = {m.usr for m in members
              if m.kind in (ci.CursorKind.CONSTRUCTOR, ci.CursorKind.DESTRUCTOR)}
    return [m.usr for m in members], pinned


def ordered_source(rel, text, scan, orders):
    """The implementing file with its definitions in header order and its helpers above their first users."""
    lines = text.split("\n")
    units = scan.units[rel]
    if not units:
        return text
    attach_surroundings(rel, lines, units)

    runs = []
    by_owner = {}
    helpers = []
    for unit in units:
        if unit.owner is None:
            helpers.append(unit)
            continue
        if unit.owner not in by_owner:
            by_owner[unit.owner] = []
            runs.append(unit.owner)
        by_owner[unit.owner].append(unit)

    sequence = []
    pinned_units = set()
    run_start = {}
    for owner in runs:
        order, pinned = orders[owner]
        rank = {usr: index for index, usr in enumerate(order)}
        members = sorted(by_owner[owner],
                         key=lambda u: min(rank.get(usr, len(rank)) for usr in u.members))
        for unit in members:
            run_start[id(unit)] = members[0]
            if any(usr in pinned for usr in unit.members):
                pinned_units.add(id(unit))
        sequence += members

    pending = list(helpers)
    while pending:
        placed = False
        for helper in list(pending):
            if any(helper.defined & other.refs for other in pending if other is not helper):
                continue
            users = [index for index, unit in enumerate(sequence) if helper.defined & unit.refs]
            pending.remove(helper)
            placed = True
            if not users:
                sequence.insert(0, helper)
                continue
            anchor = sequence[users[0]]
            if id(anchor) in pinned_units:
                anchor = run_start[id(anchor)]
            sequence.insert(sequence.index(anchor), helper)
        if not placed:
            sequence = pending + sequence
            break

    unused = [u for u in sequence if u.owner is None and
              not any(u.defined & other.refs for other in sequence if other is not u)]
    rest = [u for u in sequence if u not in unused]
    sequence = sorted(unused, key=lambda u: u.start) + rest

    prefix = lines[:units[0].start - 1]
    while prefix and not prefix[-1].strip():
        prefix.pop()
    blocks = ["\n".join(lines[u.start - 1:u.end]) for u in sequence]
    head = ""
    if prefix:
        head = "\n".join(prefix) + "\n\n"
    return head + "\n\n".join(blocks) + "\n"


def attach_surroundings(rel, lines, units):
    """Widen each unit over the comments and conditional-compilation lines that belong to it: a
    comment or an opening #if above a definition travels with it, and so does the #else or #endif
    closing it. Anything else between definitions cannot be moved past, so the file is refused."""
    for index, unit in enumerate(units):
        floor = 0
        if index > 0:
            floor = units[index - 1].end
        line = unit.start - 1
        while line > floor and attaches_below(lines[line - 1]):
            line -= 1
        unit.start = line + 1
        ceiling = len(lines)
        if index + 1 < len(units):
            ceiling = units[index + 1].start - 1
        line = unit.end + 1
        while line <= ceiling and re.match(r"\s*#\s*(endif|else|elif)", lines[line - 1]):
            unit.end = line
            line += 1
    for before, after in zip(units, units[1:]):
        for line in range(before.end + 1, after.start):
            if lines[line - 1].strip():
                raise Refusal("%s:%d holds text between definitions that is not a declaration, "
                              "so nothing can be moved past it" % (rel, line))
    for line in range(units[-1].end + 1, len(lines) + 1):
        if lines[line - 1].strip():
            raise Refusal("%s:%d holds text after its last definition" % (rel, line))
    for unit in units:
        depth = 0
        for line in lines[unit.start - 1:unit.end]:
            if re.match(r"\s*#\s*if", line):
                depth += 1
            if re.match(r"\s*#\s*endif", line):
                depth -= 1
        if depth != 0:
            raise Refusal("%s:%d opens a conditional block that spans several definitions, so "
                          "they cannot be moved apart" % (rel, unit.start))


def attaches_below(line):
    """Whether a line belongs to the definition under it: a comment or an opening #if."""
    return re.match(r"\s*(//|/\*|\*|#\s*if)", line) is not None


def planned_edits(scope):
    """{path: new text} for every implementing file in scope, and the files that could not be
    ordered. A declaring file in scope stands for the implementing files beside it."""
    cpps = [rel for rel in scope if implements(rel)]
    for rel in scope:
        if declares(rel):
            cpps += beside(rel)
    cpps = sorted(set(cpps))
    if not cpps:
        raise Refusal("nothing in scope implements a class under %s/ - name a source file, or the "
                      "declaring file beside one" % SOURCES)

    scan = Scan()
    for rel in cpps:
        scan.add(rel)

    orders = {key: owner_order(facts) for key, facts in scan.owners.items()}

    edits = {}
    refusals = []
    for rel in cpps:
        text = read(rel)
        try:
            edits[rel] = ordered_source(rel, text, scan, orders)
        except Refusal as err:
            refusals.append(str(err))
    return {rel: text for rel, text in edits.items() if text != read(rel)}, refusals


def cmd_order(opts):
    """Plan the reorder of the scope; with --check, report what is out of order and change nothing."""
    scope = opts.scope
    if not scope:
        scope = source_files()
    edits, refusals = planned_edits(scope)
    for text in refusals:
        print("refactor: skipped - %s" % text)
    if opts.check:
        if not edits:
            print("refactor: every definition in scope is in header order")
            return {}, None
        for rel in sorted(edits):
            print("%s: definitions out of header order - run refactor.order %s" % (rel, rel))
        return edits, "check"
    if not edits:
        return {}, "every definition in scope is already in header order"
    return edits, "ordered %d file(s) by header declaration order" % len(edits)
