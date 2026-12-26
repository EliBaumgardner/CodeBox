"""Listing what the tree holds, one kind of thing at a time, filtered by a condition on its fields."""

import operator
import os
import re
import sys

from functools import partial

from ..workspace import Refusal, beside, declares, implements, read, source_files
from ..reading.cxx_scan import (DECLARATION_WORDS, TRAILING_QUALIFIERS, parse_declarations,
                       scan_functions, scan_members)
from ..reading.cxx_text import KEYWORDS, identifiers, mask, match_brace, mutated
from ..reading.tree_shapes import clone_groups
from .turn import turn_added_lines
from .together import member_sets
from . import colors



class Subject:
    """One thing a kind turned up: where it sits, what to call it, and the scan row behind it."""

    def __init__(self, file, line, label, owners, row):
        self.file = file
        self.line = line
        self.label = label
        self.owners = owners
        self.row = row


class Kind:
    """One sort of thing find reports: what a pile of them is called, how to collect them,
    which fields a condition may test them on, how a word written on its own is read as a
    comparison, and how one of them is written out."""

    def __init__(self, noun, collect, fields, bare, render):
        self.noun = noun
        self.collect = collect
        self.fields = fields
        self.bare = bare
        self.render = render


from ..reading.cxx_tokens import (
    ANCHOR_TOKENS,
    BOUNDARY,
    Likeness,
    SHAPES,
    STATEMENT_CLOSE,
    STATEMENT_END,
    TOKEN,
    TOKENS,
    TokenStream,
    maximal_repeats,
    separate_copies,
    shape_of,
)
from .find_dsl import (
    ALIASES,
    BARE_VALUE,
    COMPARISON,
    Comparison,
    Condition,
    JOINERS,
    OPERATORS,
    holds,
    matching,
    read_condition,
    read_value,
    take_comparison,
    take_condition,
    written_condition,
)


class Repeat:
    """One segment that occurs more than once: how tall it is, how many copies there are,
    the file and the first and last line of each copy, the code itself as the tallest copy
    spells it, the keywords the function lifted from it would carry, and the functions whose
    own const the const among those keywords is waiting on.

    Copies are held tallest first, so the code shown is always the copy the line count
    describes - re-wrapping means two copies of one segment need not occupy the same
    number of lines.

    The keywords and the notice are filled in afterwards rather than here, because reading them
    is the costly part of the search and one pattern arrives as a pile of candidates of which
    largest_findings keeps one."""

    def __init__(self, lines, count, copies, body, distance=0, copy_distances=None):
        self.lines = lines
        self.count = count
        self.copies = copies
        self.body = body
        self.distance = distance
        self.copy_distances = copy_distances if copy_distances is not None else [0] * len(copies)
        self.keywords = []
        self.notice = []





def scoped_files(files):
    """The scoped files and the declaring file beside each scoped implementing file.

    What a class declares is written in the header, so a scope naming .cpp files alone would
    answer nothing about access, constness or member types without the headers beside them."""
    extra = []
    for rel in files:
        if not implements(rel):
            continue
        for other in beside(rel):
            if other not in files and other not in extra:
                extra.append(other)
    return files + extra


def function_subjects(files):
    """Every function defined in the given files, in the order the scanner reaches them, each
    carrying the access its class declares it with in front of the keywords its own signature
    spells.

    A function whose class the scope does not reach carries the keywords of its definition
    alone."""
    access = scan_members(scoped_files(files))
    found = []
    for row in scan_functions(files):
        label = row.name
        if row.owner:
            label = "%s::%s" % (row.owner, row.name)
        written = access.get(row.owner, {}).get(row.name)
        if written:
            row.keywords = [written] + row.keywords
        found.append(Subject(row.file, row.start, label, [row.owner], row))
    return found





LIFTED_QUALIFIERS = ("const", "noexcept")

REACHED_THROUGH = ("&", "*")


def functions_by_file(files):
    """file -> every function the scanner finds defined in it."""
    table = {}
    for row in scan_functions(files):
        table.setdefault(row.file, []).append(row)
    return table


def const_member_functions(functions):
    """class -> the member functions the scanned definitions write const."""
    table = {}
    for rows in functions.values():
        for row in rows:
            if row.owner and "const" in row.keywords:
                table.setdefault(row.owner, set()).add(row.name)
    return table


def const_barred_names(headers):
    """Every function name a scoped header declares virtual, override or static.

    None of them is a function const can be written on whatever its body does: a virtual and an
    override would stop matching the signature they answer to, and a static member function has
    no object for const to describe. A .cpp definition repeats none of the three words, so the
    header is the only place they can be read. The names are taken flat rather than per class,
    because a name declared virtual in one class is virtual in its siblings as often as not, and
    a collision only makes the reading quieter."""
    found = set()
    for body in headers.values():
        for line in body.split("\n"):
            if not re.search(r"\b(?:virtual|override|static)\b", line):
                continue
            named = re.search(r"([A-Za-z_]\w*)\s*\(", line)
            if named and named.group(1) not in KEYWORDS:
                found.add(named.group(1))
    return found


def class_declarations(headers):
    """class -> the scoped header that declares it and the offset of the brace it opens on."""
    table = {}
    for rel, body in headers.items():
        for hit in re.finditer(r"\b(?:class|struct)\s+([A-Za-z_]\w*)\b[^;{]*\{", body):
            table.setdefault(hit.group(1), (rel, hit.end() - 1))
    return table


class Scope:
    """What the scan knows about the files one search runs over: the functions defined in each
    file, the access each class declares its members with, which member functions are written
    const, the names no member function can be made const under, and the type a class declares
    each member with, read out of its header the first time that class is asked about."""

    def __init__(self, files):
        self.files = scoped_files(files)
        self.functions = functions_by_file(self.files)
        self.access = scan_members(self.files)
        self.const_names = const_member_functions(self.functions)
        self.headers = {rel: mask(read(rel)) for rel in self.files if declares(rel)}
        self.barred = const_barred_names(self.headers)
        self.declares = class_declarations(self.headers)
        self.declared = {}
        self.readings = {}

    def member_types(self, owner):
        """{member name: the type the class's header declares it with}, empty when no scoped
        header declares the class."""
        if owner not in self.declared:
            found = {}
            if owner in self.declares:
                rel, opening = self.declares[owner]
                body = self.headers[rel][opening + 1:match_brace(self.headers[rel], opening)]
                found = parse_declarations(body.split("\n"))
            self.declared[owner] = found
        return self.declared[owner]


def holding_function(rows, low, high):
    """The innermost function whose body holds the given lines in full, or None when none does.

    The containment is the one refactor.encap demands before it will lift a range at all - the
    lines standing strictly inside a single definition - so a segment among member declarations,
    or one opening on a signature, is held by nothing and answers no keyword."""
    held = [row for row in rows if row.start < low and high < row.end]
    if not held:
        return None
    return min(held, key=lambda row: row.end - row.start)


def lvalue_head(body, at):
    """The name at the head of the thing that ends at the given offset, and whether that name is
    the whole of it: density[layer].x answers density and False, count answers count and True.

    Subscripts, calls and member accesses are walked back through, so what is reported is the
    name the code reached the target through rather than the last word before the operator."""
    direct = True
    while at > 0 and body[at - 1] in " \t\n":
        at -= 1
    while True:
        if at > 0 and body[at - 1] in ")]":
            depth, index = 0, at - 1
            while index >= 0:
                if body[index] in ")]":
                    depth += 1
                elif body[index] in "([":
                    depth -= 1
                    if depth == 0:
                        break
                index -= 1
            if index < 0:
                return None, False
            at, direct = index, False
            while at > 0 and body[at - 1] in " \t\n":
                at -= 1
            continue
        named = re.search(r"([A-Za-z_]\w*)\s*$", body[:at])
        if named is None:
            return None, False
        at = named.start(1)
        while at > 0 and body[at - 1] in " \t\n":
            at -= 1
        if body[at - 2:at] in ("->", "::") and at >= 2:
            at, direct = at - 2, False
            continue
        if body[at - 1:at] == "." and at >= 1:
            at, direct = at - 1, False
            continue
        return named.group(1), direct


STEPS = re.compile(r"\+\+|--")


def mutated_targets(body):
    """(the names assigned to outright, the names something was assigned to through).

    An = that is not a comparison, a compound assignment and a ++ or -- all mark a target, and
    lvalue_head reads back from each of them to the name it was reached through: count = 0 puts
    count in the first, density[layer] = 0 puts density in the second, because a const function
    may still write through a reference or a pointer it holds."""
    assigned, reached = set(), set()
    for index, letter in enumerate(body):
        if letter != "=" or body[index + 1:index + 2] == "=":
            continue
        before = body[index - 1:index]
        if before in ("=", "!", "<", ">"):
            if body[index - 2:index] not in ("<<", ">>"):
                continue
            name, direct = lvalue_head(body, index - 2)
        elif before in "+-*/%&|^":
            name, direct = lvalue_head(body, index - 1)
        else:
            name, direct = lvalue_head(body, index)
        if name is None:
            continue
        if direct:
            assigned.add(name)
        else:
            reached.add(name)
    for hit in STEPS.finditer(body):
        name, direct = lvalue_head(body, hit.start())
        if name is not None and direct:
            assigned.add(name)
        elif name is not None:
            reached.add(name)
        after = re.match(r"\s*([A-Za-z_]\w*)", body[hit.end():])
        if after:
            assigned.add(after.group(1))
    return assigned, reached


BINDING = re.compile(r"\b(const\s+)?[A-Za-z_][\w:]*(?:\s*<[^<>;]*>)?\s*[&\*]\s*"
                     r"(?:\[[^\]]*\]|[A-Za-z_]\w*)\s*[=:]\s*([^;)]+)")


def reference_bindings(body):
    """Every name a non-const reference or pointer was bound to something of, initialiser and
    range-for alike.

    Trail& trail = trails[id] hands out a way to write into trails without ever naming it again,
    so the name the initialiser was reached through counts as written to. A binding declared
    const hands out a way to read and is no such thing."""
    found = set()
    for hit in BINDING.finditer(body):
        if hit.group(1):
            continue
        named = re.search(r"[A-Za-z_]\w*", hit.group(2))
        if named:
            found.add(named.group(0))
    return found


def const_available(holder, text, scope):
    """Whether a member function written without const could carry it, read from its text.

    Everything of its own class it names has to survive the object becoming const. A member
    function it calls has to be one the scan saw defined const. A member the class holds by
    value has to be read and nothing else - not assigned to, not written through, not bound to a
    reference that could write into it, not called into, and not addressed. A member held by reference or pointer is the case
    const does not reach: the constness of the object says nothing about what it points at, so
    only rebinding the member itself is refused. A function answering to a base class is out
    whatever its body does, and so are a constructor and a destructor."""
    if not holder.owner or holder.name == holder.owner or holder.name.startswith("~"):
        return False
    if holder.name in scope.barred or "virtual" in holder.keywords:
        return False
    if "override" in holder.keywords or "static" in holder.keywords:
        return False
    owned = scope.access.get(holder.owner, {})
    written_const = scope.const_names.get(holder.owner, set())
    types = scope.member_types(holder.owner)
    body = mask(text).replace("this->", "")
    assigned, reached = mutated_targets(body)
    reached |= reference_bindings(body)
    for hit in re.finditer(r"([A-Za-z_]\w*)\s*\(", body):
        name, direct = lvalue_head(body, hit.end(1))
        if name is None or name not in owned:
            continue
        if direct and hit.group(1) == name:
            if name not in written_const:
                return False
            continue
        if not types.get(name, "").rstrip().endswith(REACHED_THROUGH):
            return False
    for word in identifiers(body):
        if word not in owned or word in written_const:
            continue
        if types.get(word, "").rstrip().endswith(REACHED_THROUGH):
            if word in assigned:
                return False
            continue
        if word in assigned or word in reached or mutated(body, word):
            return False
    return True


def const_reading(holder, rel, stream, scope):
    """Whether the function holding a copy is const, could be made const, or neither - read once
    per function, because a segment repeated inside one of them asks the same question twice."""
    if "const" in holder.keywords:
        return "const"
    if (rel, holder.start) not in scope.readings:
        text = "\n".join(stream.text[rel].split("\n")[holder.start - 1:holder.end])
        scope.readings[(rel, holder.start)] = const_available(holder, text, scope)
    if scope.readings[(rel, holder.start)]:
        return "available"
    return "none"


def copy_keywords(body, holder, reading, scope):
    """The keywords that would hold of the function one copy of a segment was lifted into.

    The access and the noexcept are what the lift writes rather than what it might:
    encapsulate's enclosing_signature hands the new function the noexcept of the function the
    code came out of, and declare_beside_enclosing declares it in that function's own access
    section. const is written the same way when the holding function is const, and offered when
    that function is not const but could be, which is the reading const_available makes and the
    notice on the finding names. static is the one left: a copy naming no member of its class
    and never saying this reads nothing through the object, so the lifted function needs none.
    A copy inside a free function is left without it, static meaning linkage there rather than
    independence."""
    if holder is None:
        return set()
    found = {word for word in LIFTED_QUALIFIERS if word in holder.keywords}
    if reading != "none":
        found.add("const")
    if not holder.owner:
        return found
    owned = scope.access.get(holder.owner, {})
    written = owned.get(holder.name)
    if written:
        found.add(written)
    masked = mask(body)
    if re.search(r"\bthis\b", masked):
        return found
    if any(word in owned for word in identifiers(masked)):
        return found
    found.add("static")
    return found


def lifted_keywords(stream, copies, scope):
    """The keywords every copy of a segment agrees the function lifted from it would carry, and
    the functions that would have to be made const first for the const among them to be written.

    One function stands for all the copies, so a keyword only one of the sites would give it is
    no answer: what a copy inside a const member function and a copy inside one that cannot be
    const have in common is that the function lifted from them cannot be const either."""
    held, waiting = None, []
    for rel, low, high in copies:
        holder = holding_function(scope.functions.get(rel, []), low, high)
        reading = "none"
        if holder is not None:
            reading = const_reading(holder, rel, stream, scope)
        body = "\n".join(stream.text[rel].split("\n")[low - 1:high])
        found = copy_keywords(body, holder, reading, scope)
        if reading == "available":
            waiting.append("%s::%s()" % (holder.owner, holder.name))
        if held is None:
            held = found
            continue
        held &= found
    keywords = [word for word in REPEATING_KEYWORDS if word in held]
    if "const" not in keywords:
        return keywords, []
    return keywords, sorted(set(waiting))


def largest_findings(found):
    """The findings no larger finding already speaks for, taken largest first: one whose copy shares
    a line with a copy of a finding already taken is that same pattern read shorter, and the larger
    finding is the one worth reporting.

    A stretch that repeats repeats at every length that still repeats, so one pattern arrives as a
    pile of findings - the whole of it twice, its first half three times, that half again without
    its last statement - and printing them all buries the pattern under its own shadows. Tallest
    first, then the most copies, then the order they were collected, so that of two findings
    covering one another exactly one survives."""
    taken = {}
    kept = set()
    for index in sorted(range(len(found)),
                        key=lambda one: (found[one].row.lines, found[one].row.count, one),
                        reverse=True):
        covered = False
        for rel, low, high in found[index].row.copies:
            if not taken.setdefault(rel, set()).isdisjoint(range(low, high + 1)):
                covered = True
        for rel, low, high in found[index].row.copies:
            taken[rel].update(range(low, high + 1))
        if not covered:
            kept.add(index)
    return [subject for index, subject in enumerate(found) if index in kept]


def repeating_subjects(files, likeness):
    """Every segment of code the likeness finds written more than once anywhere in the given
    files."""
    stream = TokenStream(files, likeness)
    scope = Scope(files)
    found = []

    for positions, length in maximal_repeats(stream):
        if likeness.distinct:
            positions = separate_copies(stream, positions, length)
        if len(positions) < 2:
            continue
        trim = stream.whole_statement_tokens(positions, 0, length - 1)
        if trim is None:
            continue
        head, tail = trim
        spans = [(stream.line[start + head], stream.line[start + tail]) for start in positions]
        ordered = sorted(zip(positions, spans), key=lambda copy: (copy[1][0] - copy[1][1],
                                                                  stream.file[copy[0]], copy[1][0]))
        copies, owners = [], set()
        for start, span in ordered:
            copies.append((stream.file[start], span[0], span[1]))
            for function in scope.functions.get(stream.file[start], []):
                if function.owner and function.start <= span[0] <= function.end:
                    owners.add(function.owner)
        first, span = ordered[0]
        body = stream.text[stream.file[first]].split("\n")[span[0] - 1:span[1]]
        pad = min((len(one) - len(one.lstrip()) for one in body if one.strip()), default=0)
        row = Repeat(max(high - low + 1 for low, high in spans), len(positions), copies,
                     [one[pad:] for one in body])
        found.append(Subject(stream.file[first], span[0], "%s:%d-%d" % copies[0],
                             sorted(owners), row))
    kept = largest_findings(found)
    for subject in kept:
        subject.row.keywords, subject.row.notice = lifted_keywords(stream, subject.row.copies,
                                                                   scope)
    return kept


def repeating_subtree_subjects(files, distance=0):
    """Every group of subtrees the parser finds written more than once in the given files, exactly
    or within distance edits of one another."""
    scope = Scope(files)
    found = []
    for copies in clone_groups(scoped_files(files), max_distance=distance):
        rel, low, high = copies[0][:3]
        body = read(rel).split("\n")[low - 1:high]
        pad = min((len(one) - len(one.lstrip()) for one in body if one.strip()), default=0)
        owners = set()
        clean_copies = []
        copy_distances = []
        for copy in copies:
            crel, clow, chigh = copy[:3]
            cdist = copy[3] if len(copy) > 3 else 0
            clean_copies.append((crel, clow, chigh))
            copy_distances.append(cdist)
            for function in scope.functions.get(crel, []):
                if function.owner and function.start <= clow <= function.end:
                    owners.add(function.owner)
        max_dist = max(copy_distances) if copy_distances else 0
        row = Repeat(high - low + 1, len(clean_copies), clean_copies, [one[pad:] for one in body],
                     distance=max_dist, copy_distances=copy_distances)
        found.append(Subject(rel, low, "%s:%d-%d" % clean_copies[0], sorted(owners), row))
    return found


def cloned_subjects(files, distance=0):
    """Every group of subtrees the parser finds written more than once in the given files.

    Where a repeating likeness compares a flat run of tokens, this compares whole subtrees, so a
    clone nested inside a larger one is reported once rather than as several short islands."""
    return repeating_subtree_subjects(files, distance=distance)


CLONED_FIELDS = {"numlines": lambda row: row.lines, "count": lambda row: row.count,
                 "distance": lambda row: getattr(row, "distance", 0),
                 "dist": lambda row: getattr(row, "distance", 0)}


FUNCTION_FIELDS = {"numlines": lambda row: row.end - row.start + 1,
                   "returns": lambda row: row.returns,
                   "keywords": lambda row: row.keywords}

ACCESS_WORDS = ("public", "private", "protected")

FUNCTION_KEYWORDS = set(ACCESS_WORDS) | DECLARATION_WORDS | set(TRAILING_QUALIFIERS)


def function_bare(word):
    """The comparison a word written on its own makes about a function: a keyword a
    declaration can carry asks whether this one carries it, and anything else asks whether that
    is the type it hands back."""
    if word in FUNCTION_KEYWORDS:
        return "keywords", "has"
    return "returns", "=="

REPEATING_FIELDS = {"numlines": lambda row: row.lines, "count": lambda row: row.count,
                    "distance": lambda row: getattr(row, "distance", 0),
                    "dist": lambda row: getattr(row, "distance", 0),
                    "keywords": lambda row: row.keywords}

REPEATING_KEYWORDS = ACCESS_WORDS + LIFTED_QUALIFIERS + ("static",)


def repeating_bare(word):
    """The comparison a word written on its own makes about a repeating segment: a keyword the
    function lifted from it would carry asks whether it would carry it, and nothing else reads as
    a bare word at all, a segment having no type of its own to hand back."""
    if word in REPEATING_KEYWORDS:
        return "keywords", "has"
    raise Refusal("a repeating segment answers no bare word like %s - the keywords a lifted "
                  "function carries are %s, and its other fields are count and numlines, each "
                  "written out as a comparison" % (word, ", ".join(REPEATING_KEYWORDS)))



PREVIEW_LINES = 8


def function_rows(found, condition, opts=None):
    """One line per function: where it sits, what it is called, and the value every field the
    condition asked about actually read, in the order it asked."""
    select = getattr(opts, "select", None)
    if select is not None:
        if 1 <= select <= len(found):
            f = found[select - 1]
            print("    %s   %s   %s" % (
                colors.entry_badge(select),
                colors.location_link(f.file, f.line),
                colors.bold(colors.green("%s()" % f.label))
            ))
            body = read(f.file).split("\n")
            start = f.row.start
            end = getattr(f.row, "end", start)
            gutter = colors.gray("│")
            for line_no in range(start, min(end + 1, len(body) + 1)):
                code_line = body[line_no - 1]
                num_styled = colors.dim("%4d" % line_no)
                print("      %s %s %s" % (num_styled, gutter, colors.highlight_cxx(code_line)))
            return
        raise Refusal("entry index %d is out of range - there are %d findings" % (select, len(found)))

    places = ["%s:%d" % (f.file, f.line) for f in found]
    names = ["%s()" % f.label for f in found]
    place_width = max(len(p) for p in places)
    name_width = max(len(n) for n in names)
    readings = []
    for f in found:
        written = []
        for field, read_field in condition.fields.items():
            held = read_field(f.row)
            if isinstance(held, list):
                held = " ".join(held)
            if held == "":
                held = "-"
            written.append("%s %s" % (field, held))
        readings.append(written)
    widths = [max(len(one[at]) for one in readings) for at in range(len(readings[0]))] if readings and readings[0] else []

    for index, f in enumerate(found, 1):
        p_pad = " " * max(0, place_width - len(places[index - 1]))
        n_pad = " " * max(0, name_width - len(names[index - 1]))
        place_styled = colors.location_link(f.file, f.line)
        name_styled = colors.bold(colors.green(names[index - 1]))

        cell_parts = []
        for at, text in enumerate(readings[index - 1]):
            field, val = text.split(" ", 1)
            f_styled = colors.dim(field)
            if field == "numlines":
                v_styled = colors.green(val)
            elif field == "returns":
                v_styled = colors.yellow(val)
            elif field == "keywords":
                v_styled = colors.blue(val)
            else:
                v_styled = colors.white(val)
            cell_parts.append("%s %s" % (f_styled, v_styled))
        cells_str = "   ".join(cell_parts)

        print("    %s   %s%s   %s%s   %s"
              % (colors.entry_badge(index), place_styled, p_pad, name_styled, n_pad, cells_str.rstrip()))

    is_interactive = (sys.stdin.isatty() and sys.stdout.isatty() and
                      getattr(opts, "interactive", False) and
                      not getattr(opts, "all", False))
    if is_interactive and len(found) > 1:
        print("")
        choice = colors.prompt_selection(len(found), "function", default_all=False)
        while choice is not None and isinstance(choice, int):
            f = found[choice - 1]
            print("")
            print("    %s   %s   %s" % (
                colors.entry_badge(choice),
                colors.location_link(f.file, f.line),
                colors.bold(colors.green("%s()" % f.label))
            ))
            body = read(f.file).split("\n")
            start = f.row.start
            end = getattr(f.row, "end", start)
            gutter = colors.gray("│")
            for line_no in range(start, min(end + 1, len(body) + 1)):
                code_line = body[line_no - 1]
                num_styled = colors.dim("%4d" % line_no)
                print("      %s %s %s" % (num_styled, gutter, colors.highlight_cxx(code_line)))
            print("")
            choice = colors.prompt_selection(len(found), "function", default_all=False)


def print_repeat_entry(index, f, condition, show_full=False):
    """Print one repeating segment in rich color-coded detail."""
    heading_parts = [
        colors.entry_badge(index),
        "%s %s" % (colors.dim("numlines"), colors.green(str(f.row.lines))),
        "%s %s" % (colors.dim("count"), colors.magenta(str(f.row.count))),
    ]
    dist = getattr(f.row, "distance", 0)
    if dist > 0 or "distance" in condition.fields or "dist" in condition.fields:
        heading_parts.append("%s %s" % (colors.dim("dist"), colors.yellow(str(dist))))
    if "keywords" in condition.fields:
        written = " ".join(f.row.keywords) if f.row.keywords else "-"
        heading_parts.append("%s %s" % (colors.dim("keywords"), colors.blue(written)))
    print("    " + "   ".join(heading_parts))

    copy_dists = getattr(f.row, "copy_distances", None)
    for idx, (rel, low, high) in enumerate(f.row.copies):
        cdist = copy_dists[idx] if copy_dists and idx < len(copy_dists) else 0
        loc = colors.location_link(rel, low, high)
        if cdist > 0:
            print("        %s %s" % (loc, colors.dim("(dist %d)" % cdist)))
        else:
            print("        %s" % loc)

    if "keywords" in condition.fields and f.row.notice:
        print("        %s · const needs %s made const first, which its body allows"
              % (colors.yellow("notice"), " and ".join(f.row.notice)))

    body_lines = f.row.body if show_full else f.row.body[:PREVIEW_LINES]
    gutter = colors.gray("│")
    for text in body_lines:
        print("          %s %s" % (gutter, colors.highlight_cxx(text)))

    if not show_full and len(f.row.body) > PREVIEW_LINES:
        rest = len(f.row.body) - PREVIEW_LINES
        tail = "line" if rest == 1 else "lines"
        hint = colors.dim(" (use --select %d or select below to expand)" % index)
        print("          %s %s" % (gutter, colors.dim("… +%d more %s%s" % (rest, tail, hint))))


def print_repeating_summary(ordered):
    """Print a compact color-coded table of all repeating segments."""
    print("    " + colors.bold(colors.pad_right("#", 5)) +
          colors.bold(colors.pad_left("Lines", 6)) + "  " +
          colors.bold(colors.pad_left("Copies", 6)) + "  " +
          colors.bold(colors.pad_right("Locations", 36)) + "  " +
          colors.bold("Preview"))
    print("    " + colors.gray("─" * 80))

    for index, f in enumerate(ordered, 1):
        num_str = colors.cyan("%2d" % index)
        lines_str = colors.green(str(f.row.lines))
        copies_str = colors.magenta(str(f.row.count))

        loc_parts = []
        for rel, low, high in f.row.copies[:2]:
            loc_parts.append("%s:%d" % (os.path.basename(rel), low))
        if len(f.row.copies) > 2:
            loc_parts.append("+%d more" % (len(f.row.copies) - 2))
        loc_str = ", ".join(loc_parts)
        if len(loc_str) > 34:
            loc_str = loc_str[:33] + "…"

        first_line = ""
        for line in f.row.body:
            trimmed = line.strip()
            if trimmed:
                first_line = trimmed
                break
        if len(first_line) > 35:
            first_line = first_line[:34] + "…"
        preview_str = colors.highlight_cxx(first_line)

        print("    " + colors.pad_right(num_str, 5) +
              colors.pad_left(lines_str, 6) + "  " +
              colors.pad_left(copies_str, 6) + "  " +
              colors.pad_right(colors.cyan(loc_str), 36) + "  " +
              preview_str)


def repeating_rows(found, condition, opts=None):
    """One block per segment: how tall it is, how often it repeats, the keywords a lifted
    function would carry when the condition asked for them, every copy, the notice naming what
    a const among those keywords is waiting on, and the code."""
    ordered = sorted(found, key=lambda f: (-f.row.lines, -f.row.count, getattr(f.row, "distance", 0), f.file, f.line))
    if not ordered:
        return

    select = getattr(opts, "select", None)
    if select is not None:
        if 1 <= select <= len(ordered):
            print_repeat_entry(select, ordered[select - 1], condition, show_full=True)
            return
        raise Refusal("entry index %d is out of range - there are %d findings" % (select, len(ordered)))

    if getattr(opts, "summary", False):
        print_repeating_summary(ordered)
        return

    if getattr(opts, "all", False):
        for index, f in enumerate(ordered, 1):
            if index > 1:
                print("")
            print_repeat_entry(index, f, condition, show_full=False)
        return

    is_interactive = (sys.stdin.isatty() and sys.stdout.isatty() and
                      getattr(opts, "interactive", False))

    if is_interactive:
        print_repeating_summary(ordered)
        print("")
        choice = colors.prompt_selection(len(ordered), "entry", default_all=False)
        while choice is not None:
            if choice == "all":
                print("")
                for index, f in enumerate(ordered, 1):
                    if index > 1:
                        print("")
                    print_repeat_entry(index, f, condition, show_full=False)
                break
            elif isinstance(choice, int):
                print("")
                print_repeat_entry(choice, ordered[choice - 1], condition, show_full=True)
                print("")
                choice = colors.prompt_selection(len(ordered), "entry", default_all=False)
    else:
        for index, f in enumerate(ordered, 1):
            if index > 1:
                print("")
            print_repeat_entry(index, f, condition, show_full=False)



def together_subjects(files):
    """Every set of data members a class writes as one unit while its header declares them in
    different groups, placed at the first of them the header declares."""
    found = []
    for together in member_sets(scoped_files(files)):
        _, rel, line = together.declared[0]
        label = "%s: %s" % (together.owner, ", ".join(together.names))
        found.append(Subject(rel, line, label, [together.owner], together))
    return found


TOGETHER_FIELDS = {"count": lambda row: row.count, "members": lambda row: row.members,
                   "groups": lambda row: row.groups}


def together_bare(word):
    """A set of members answers no bare word: its fields are all numbers."""
    raise Refusal("a member set answers no bare word like %s - its fields are count (the runs "
                  "that write all of it), members and groups (the header groups it is spread "
                  "over), each written out as a comparison such as 'count >= 2'" % word)


def together_rows(found, condition, opts=None):
    """One entry per member set: where its first member is declared, the class and members, the
    fields, then where each member is declared and every run that writes them all."""
    for index, f in enumerate(found, 1):
        cells = "   ".join("%s %s" % (colors.dim(field), colors.white(str(read_field(f.row))))
                           for field, read_field in condition.fields.items())
        print("    %s   %s   %s   %s" % (colors.entry_badge(index), colors.location_link(f.file, f.line),
                                         colors.bold(colors.green(f.label)), cells))
        declared, written = {}, {}
        for name, rel, line in f.row.declared:
            declared.setdefault(rel, []).append("%s %d" % (name, line))
        for rel, line in f.row.sites:
            written.setdefault(rel, []).append(str(line))
        for heading, places in (("declared", declared), ("written ", written)):
            for rel, entries in places.items():
                print("          %s %s: %s" % (colors.dim(heading), rel, ", ".join(entries)))


KINDS = {"function": Kind("functions", function_subjects, FUNCTION_FIELDS, function_bare,
                          function_rows),
         "together": Kind("member sets", together_subjects, TOGETHER_FIELDS, together_bare,
                          together_rows),
         "repeating": Kind("repeating segments", partial(repeating_subjects, likeness=TOKENS),
                           REPEATING_FIELDS, repeating_bare, repeating_rows),
         "repeating shape": Kind("repeating shapes", repeating_subtree_subjects,
                                 REPEATING_FIELDS, repeating_bare, repeating_rows),
         "cloned": Kind("cloned subtrees", cloned_subjects, CLONED_FIELDS, repeating_bare,
                        repeating_rows)}

KIND_WORDS = sorted(word for word in KINDS if " " not in word)

def take_kind(name, words):
    """The kind asked for - the one the first argument names, or the variant of it the word after
    it spells - and the words left over for the condition."""
    variant = "%s %s" % (name, words[0])
    if variant in KINDS:
        return variant, words[1:]
    return name, words


def report(found, kind, condition, resolved, scope, opts=None):
    """Print the findings for a person: what was asked, what was scoped, and the kind's own rows."""
    asked = written_condition(condition)
    print("")
    heading = "  %s  ·  %s  ·  %s" % (
        colors.bold(colors.cyan("find")),
        colors.bold(kind.noun[:-1]),
        colors.yellow(asked)
    )
    if resolved:
        heading = "%s  ·  %s" % (heading, colors.dim(resolved))
    print(heading)
    if scope and len(scope) <= 4:
        print("  %s  ·  %s" % (colors.dim("scope"), colors.cyan(", ".join(scope))))
    elif scope:
        print("  %s  ·  %s" % (colors.dim("scope"), colors.cyan("%d files" % len(scope))))
    noun = kind.noun
    if len(found) == 1:
        noun = kind.noun[:-1]
    print("  %s %s" % (colors.bold(colors.green(str(len(found)))), noun))

    if not found:
        print("")
        print("  %s" % colors.dim("no findings"))
        print("")
        return 0

    print("")
    print("  %s  ·  %s  ·  %s" % (
        colors.style(kind.noun.upper(), colors.BOLD, colors.BRIGHT_CYAN),
        colors.bold(str(len(found))),
        colors.dim(asked)
    ))
    print("")
    kind.render(found, condition, opts=opts)
    print("")
    return 0


def touching_added_lines(found, added):
    """The findings with at least one copy, or a function body, holding a line in `added`."""
    kept = []
    for subject in found:
        spans = getattr(subject.row, "copies", None)
        if spans is None:
            spans = [(subject.file, subject.row.start, subject.row.end)]
        if any((rel, line) in added for rel, low, high in spans for line in range(low, high + 1)):
            kept.append(subject)
    return kept


def cmd_find(opts):
    """Report every subject of the named kind whose field satisfies the condition."""
    kind = KINDS[opts.kind]
    files = opts.scope
    if not files:
        files = source_files()
    dist = getattr(opts, "distance", 0)
    try:
        subjects = kind.collect(files, distance=dist)
    except TypeError:
        subjects = kind.collect(files)
    found = matching(subjects, opts.condition)
    if getattr(opts, "diff", False):
        found = touching_added_lines(found, turn_added_lines())
    if opts.owner:
        found = [f for f in found if opts.owner in f.owners]
    found.sort(key=lambda f: (f.file, f.line))
    return report(found, kind, opts.condition, opts.resolved, opts.scope, opts=opts)

