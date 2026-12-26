"""The units the statement_grouping tree judges (`treejev run statement_grouping --units-file`): one
per place where a block's statements may break the grouping rule - a statement run straight into
one of another operation, two declarations of different type families sharing a group, one operation
split by a stray blank line, an operation scattered across the block, a local declared after the block
has started acting, a multi-line statement sharing its group, or a double blank line. Headers' data
members are measured for the type-family facts alone - the classes an owner composes counting as one
grouping, and those whose names end in one word as a grouping of their own - and headers' member-function
declarations for their ( columns. Statements, their kinds, receivers and blank lines are measured
here, so the tree spends its questions on whether a reader would call two statements one series."""

import json
import re
from collections import Counter

from ..workspace import Refusal, declares, read, source_files
from ..reading.cxx_blocks import (
    BUILTIN_TYPES,
    Statement,
    block_statements,
    body_brace,
    dependency,
    parameter_names,
    statement_blocks,
    without_templates,
)
from ..reading.cxx_scan import scan_functions
from ..reading.cxx_text import line_at, line_offsets, mask, match_brace
from .turn import added_lines, session_id
from .units import scoped_files

SELECTION_LINES = 60
LAYOUT_SETTERS = ("setBounds", "setBoundsRelative", "setSize", "setTopLeftPosition", "setCentrePosition", "setCentreRelative")
SEPARATOR_LINE = re.compile(r"^\s*(?:(?:public|private|protected)\s*:|#|[A-Z][A-Z0-9_]+\s*\(.*\)\s*;?\s*$)")
CLASS_HEAD = re.compile(r"\b(?:class|struct)\s+([A-Za-z_]\w*)[^;{()]*\{")
NAMESPACE_HEAD = re.compile(r"\bnamespace(?:\s+([A-Za-z_][\w:]*))?\s*\{")
NOT_MEMBER_WORDS = ("using", "typedef", "friend", "template", "struct", "class", "enum", "union", "virtual", "explicit", "operator")
DECLARATION_SKIP_WORDS = ("using", "typedef", "friend", "template", "struct", "class", "enum", "union", "return", "public", "private", "protected")
COMPOSED = "composed classes"
NAME_WORD = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[a-z0-9]+")
INITIALIZER = re.compile(r"(?<![=!<>])=(?!=)")
UNDIVIDED_FROM = 4
CALLED_NAME = re.compile(r"([A-Za-z_][\w:]*)\s*\(")


def numbered(lines, first, last):
    return "\n".join("%d  %s" % (n, lines[n - 1]) for n in range(first, last + 1))


def blank_lines_between(lines, earlier, later):
    """How many blank lines stand between two statements."""
    return sum(1 for n in range(earlier.last + 1, later.first) if not lines[n - 1].strip())


def shared_by(shared):
    """Operation when two statements share their operation - both declarations, both assignments,
    calls of one name - and Object when all they share is the object they act on."""
    if any(kind != "object" for kind, _ in shared):
        return "Operation"
    return "Object"


def is_setter(statement):
    """Whether a statement configures its object: an assignment to one of the object's fields, or a
    call whose name begins with set - except the calls that place a component, which belong to the
    layout arithmetic around them."""
    if statement.kind == "assignment":
        return bool(statement.receiver)
    if statement.kind != "call" or not statement.receiver or statement.operation in LAYOUT_SETTERS:
        return False
    return re.match(r"set[A-Z]", statement.operation) is not None


def same_object(first, second):
    """Whether one statement's object is the other's, or sits inside it."""
    one = tuple(re.split(r"\.|->", re.sub(r"^this\s*->\s*", "", first.receiver.replace(" ", ""))))
    two = tuple(re.split(r"\.|->", re.sub(r"^this\s*->\s*", "", second.receiver.replace(" ", ""))))
    depth = min(len(one), len(two))
    return bool(first.receiver) and bool(second.receiver) and one[:depth] == two[:depth]


def setters(first, second):
    """In words, whether both statements are setters on one object."""
    if not same_object(first, second):
        return "no - they act on different objects (%s, %s)" % (first.receiver or "none", second.receiver or "none")
    for statement in (first, second):
        if statement.kind == "call" and statement.operation in LAYOUT_SETTERS:
            return "no - line %d is %s, which places a component as part of the layout around it rather than configuring it" % (statement.first, described(statement))
        if not is_setter(statement):
            return "no - line %d is %s, which makes the object act rather than configuring it" % (statement.first, described(statement))
    return "yes - lines %d and %d both set something on %s" % (first.first, second.first, first.receiver)


def shared_object(shared):
    """The object two statements both act on, or none."""
    objects = sorted(name for kind, name in shared if kind == "object")
    return ", ".join(objects) or "none"


def opening(sentence):
    return sentence[:1].upper() + sentence[1:]


def described(statement):
    if statement.kind == "call":
        if statement.receiver:
            return "a call of %s on %s" % (statement.operation, statement.receiver)
        return "a call of %s" % statement.operation
    if statement.kind == "assignment":
        return "an assignment to %s" % statement.operation
    if statement.kind == "declaration":
        return "a declaration of %s (%s)" % (statement.operation, statement.family)
    return "a %s statement" % statement.kind


def name_words(declaration):
    """The words a declared name is made of, as seed and width in seedWidth."""
    return {word.lower() for word in NAME_WORD.findall(declaration.operation)}


def initializer_calls(declaration):
    """The functions a declaration's initializer calls, as juce::roundToInt."""
    parts = INITIALIZER.split(without_templates(declaration.flat), maxsplit=1)
    if len(parts) < 2:
        return set()
    return set(CALLED_NAME.findall(parts[1]))


def division(above, below):
    """In words, whether a blank line inside one type family stands where the declarations change:
    yes when every declaration on one side shares a name word, or a call in its initializer, that no
    declaration on the other side has. Whether the sides differ in what they describe is not measured
    here, so anything else is left to whoever reads the two sides."""
    for side, other, where in ((above, below, "above"), (below, above, "below")):
        if len(side) < 2:
            continue
        for shares, read_side in (("has %s in its name", name_words), ("calls %s in its initializer", initializer_calls)):
            apart = set.intersection(*[read_side(d) for d in side]) - set().union(*[read_side(d) for d in other])
            if apart:
                return "yes - every declaration %s the blank line %s, and none on the other side does" % (where, shares % " and ".join(sorted(apart)))
    return "unmeasured - no name word or initializer call is shared by all of one side and absent from the other (above: %s; below: %s)" % (
        ", ".join(d.operation for d in above), ", ".join(d.operation for d in below))


def split_family_fact(earlier, later, above, below):
    """The fact and division of a blank line standing between two declarations of one type family."""
    fact = "A blank line divides %s (line %d) from %s (line %d), and both belong to one type family." % (
        described(earlier), earlier.first, described(later), later.first)
    return fact, {"object": "none", "setters": "no - they are declarations", "division": division(above, below)}


def shared_clusters(declarations):
    """In words, each run of two or more adjacent declarations that share a name word or an initializer
    call the rest of their group lacks: the smaller groups a reader may see inside one type family."""
    found = {}
    for shares, read_side in (("%s in their names", name_words), ("a call of %s", initializer_calls)):
        sides = [read_side(d) for d in declarations]
        for word in sorted(set().union(*sides)):
            have = [index for index, side in enumerate(sides) if word in side]
            if 2 <= len(have) < len(declarations) and have == list(range(have[0], have[-1] + 1)):
                found.setdefault((have[0], have[-1]), []).append(shares % word)
    return ["%s share %s" % (", ".join(d.operation for d in declarations[first:last + 1]), " and ".join(what))
            for (first, last), what in sorted(found.items())]


def undivided_family(lines, group, family):
    """The fact and clusters of one group that holds several declarations of one type family and no
    blank line, when some of them share what the rest lack; None for any other group."""
    if len(group) < UNDIVIDED_FROM or any(d.multi_line() for d in group):
        return None
    clusters = shared_clusters(group)
    if not clusters:
        return None
    fact = "The %d declarations on lines %d-%d stand as one group of one type family (%s), and some of them share what the rest lack." % (
        len(group), group[0].first, group[-1].last, family)
    return fact, {"statements": numbered(lines, group[0].first, group[-1].last), "clusters": "; ".join(clusters)}


def facts_for_block(rel, func, lines, statements, selection, locals_):
    """The grouping facts of one block, each as a unit missing only its id."""
    found = []
    groups = []
    for index, statement in enumerate(statements):
        if index == 0 or blank_lines_between(lines, statements[index - 1], statement) > 0:
            groups.append([statement])
        else:
            groups[-1].append(statement)

    def unit(check, statement, fact, extra):
        base = {"file": rel, "line": statement.first, "check": check, "function": "%s::%s" % (func.owner, func.name) if func.owner else func.name,
                "fact": fact, "selection": selection}
        base.update(extra)
        return base

    for earlier, later in zip(statements, statements[1:]):
        gap = blank_lines_between(lines, earlier, later)
        pair = numbered(lines, earlier.first, later.last)
        if gap > 1:
            found.append(unit("doubleBlank", later, "%d blank lines stand between line %d and line %d." % (gap, earlier.last, later.first),
                              {"statements": pair}))
            continue
        if gap == 1:
            if earlier.multi_line() or later.multi_line():
                continue
            shared = earlier.series_key() & later.series_key()
            if shared and earlier.kind == "declaration":
                above = [s for s in groups if earlier in s][0]
                below = [s for s in groups if later in s][0]
                fact, extra = split_family_fact(earlier, later, [s for s in above if s.series_key() == shared], [s for s in below if s.series_key() == shared])
                extra["statements"] = numbered(lines, above[0].first, below[-1].last)
                found.append(unit("splitFamily", later, fact, extra))
            elif shared:
                found.append(unit("split" + shared_by(shared), later, "A blank line splits %s (line %d) from %s (line %d), and both are single-line statements of the same operation or on the same object."
                                  % (described(earlier), earlier.first, described(later), later.first), {"statements": pair, "object": shared_object(shared), "setters": setters(earlier, later)}))
            continue
        if earlier.multi_line() or later.multi_line():
            spanning = earlier
            if later.multi_line():
                spanning = later
            found.append(unit("multiLine", later, "The statement on lines %d-%d spans several lines and shares its group: no blank line separates line %d from line %d."
                              % (spanning.first, spanning.last, earlier.last, later.first), {"statements": pair}))
            continue
        if earlier.kind == "declaration" and later.kind == "declaration" and earlier.family != later.family:
            found.append(unit("mixedTypes", later, "%s (line %d) and %s (line %d) share a group but not a type family."
                              % (opening(described(earlier)), earlier.first, described(later), later.first), {"statements": pair}))
            continue
        if not (earlier.series_key() & later.series_key()):
            found.append(unit("crowded", later, "%s (line %d) runs straight into %s (line %d) with no blank line between them."
                              % (opening(described(earlier)), earlier.first, described(later), later.first), {"statements": pair, "setters": setters(earlier, later)}))

    for group in groups:
        if any(s.kind != "declaration" or s.family != group[0].family for s in group):
            continue
        undivided = undivided_family(lines, group, group[0].family)
        if undivided:
            found.append(unit("undividedFamily", group[0], *undivided))

    acted = None
    previous = None
    for statement in statements:
        late = statement.kind == "declaration" and acted is not None and previous is not None and previous.kind != "declaration"
        if late:
            before = [s for s in statements if s.last < statement.first]
            depends = dependency(statement, before, "before it", locals_)
            found.append(unit("lateDeclaration", statement, "%s on line %d comes after the block has started acting: line %d is %s."
                              % (opening(described(statement)), statement.first, acted.first, described(acted)),
                              {"statements": numbered(lines, statement.first, statement.last), "before": numbered(lines, before[0].first, before[-1].last),
                               "dependency": depends}))
        if statement.kind != "declaration":
            acted = statement
        previous = statement

    reported = set()
    for g, group in enumerate(groups):
        for later_group in groups[g + 2:]:
            for statement in group:
                for other in later_group:
                    shared = statement.series_key() & other.series_key() - {("declaration", "")}
                    if not shared or statement.multi_line() or other.multi_line():
                        continue
                    key = (min(shared), group[0].first)
                    crossed = [s for s in statements if group[-1].last < s.first and s.last < later_group[0].first]
                    if key in reported or (statement.kind == "declaration" and all(s.series_key() == statement.series_key() for s in crossed)):
                        continue
                    reported.add(key)
                    upward = dependency(other, crossed, "it would cross", locals_)
                    downward = dependency(statement, crossed, "it would cross", locals_)
                    fixed = "no - line %d could move up beside line %d" % (other.first, statement.first)
                    if upward.startswith("yes") and downward.startswith("yes"):
                        fixed = "yes - moving line %d up: %s; moving line %d down: %s" % (other.first, upward[6:], statement.first, downward[6:])
                    elif upward.startswith("yes"):
                        fixed = "no - line %d could move down beside line %d" % (statement.first, other.first)
                    found.append(unit("scattered" + shared_by(shared), other, "%s (line %d) and %s (line %d) are the same operation or act on the same object, but other groups stand between them (lines %d-%d)."
                                      % (opening(described(statement)), statement.first, described(other), other.first, group[-1].last + 1, later_group[0].first - 1),
                                      {"statements": numbered(lines, statement.first, statement.last) + "\n...\n" + numbered(lines, other.first, other.last),
                                       "between": numbered(lines, group[-1].last + 1, later_group[0].first - 1),
                                       "dependency": fixed, "object": shared_object(shared), "setters": setters(statement, other)}))
    return found


def function_facts(func):
    text = read(func.file)
    masked = mask(text)
    offs = line_offsets(text)
    lines = text.split("\n")
    body = body_brace(masked, offs, func)
    if body is None:
        return []
    found = []
    blocks = [(open_brace, close_brace, block_statements(text, masked, offs, open_brace, close_brace))
              for open_brace, close_brace in statement_blocks(masked, body[0], body[1])]
    locals_ = parameter_names(func) | {s.operation for _, _, statements in blocks for s in statements if s.kind == "declaration"}
    for open_brace, close_brace, statements in blocks:
        if len(statements) < 2:
            continue
        first = line_at(offs, open_brace)
        last = min(line_at(offs, close_brace), first + SELECTION_LINES - 1)
        found.extend(facts_for_block(func.file, func, lines, statements, numbered(lines, first, last), locals_))
    return found


def is_data_member(statement):
    """Whether a statement in a class body declares a data member rather than a function, a type, an
    alias or a friend."""
    word = re.match(r"[A-Za-z_~]\w*", statement.flat)
    if statement.kind != "declaration" or not word or word.group(0) in NOT_MEMBER_WORDS:
        return False
    head = without_templates(statement.flat)
    initializer = re.search(r"[={;]", head)
    if initializer:
        head = head[:initializer.start()]
    return "(" not in head and "operator" not in head


def member_runs(text, masked, offs, lines, open_brace, close_brace):
    """The data members directly inside one class body, cut into runs wherever an access label, a
    macro, a preprocessor line or any other member stands between them."""
    statements = []
    start = open_brace
    for n in range(line_at(offs, open_brace) + 1, line_at(offs, close_brace) + 1):
        if SEPARATOR_LINE.match(lines[n - 1]):
            statements.extend(block_statements(text, masked, offs, start, min(offs[n - 1], close_brace)))
            statements.append(None)
            start = min(offs[n] - 1, close_brace)
    statements.extend(block_statements(text, masked, offs, start, close_brace))
    runs = [[]]
    for statement in statements:
        if statement is None or not is_data_member(statement):
            runs.append([])
            continue
        runs[-1].append(statement)
    return [run for run in runs if run]


def composed_class(member):
    """Whether a data member holds one class by value."""
    family = member.family
    if not family or " " in family or family in ("reference", "pointer") or family.endswith("<>"):
        return False
    return family not in BUILTIN_TYPES and not family.startswith("std::")


def name_stem(family):
    """The last word of a type's name when the name has more than one, as Manager in NodeManager."""
    words = re.findall(r"[A-Z][a-z0-9]*", family.split("::")[-1])
    if len(words) < 2:
        return ""
    return words[-1]


def assign_groupings(members):
    """Each data member's grouping: its type family, or composed classes."""
    families = Counter(member.family for member in members)
    composed = [member for member in members if composed_class(member) and families[member.family] == 1]
    stems = Counter(name_stem(member.family) for member in composed)
    for member in members:
        member.grouping = member.family
    for member in composed:
        stem = name_stem(member.family)
        member.grouping = COMPOSED
        if stem and stems[stem] > 1:
            member.grouping = "composed *%s classes" % stem


def member_facts(rel):
    """The grouping facts of every class body's data members and namespace variables in one header."""
    text = read(rel)
    masked = mask(text)
    offs = line_offsets(text)
    lines = text.split("\n")
    found = []
    for head in CLASS_HEAD.finditer(masked):
        open_brace = head.end() - 1
        close_brace = match_brace(masked, open_brace)
        owner = head.group(1)
        first = line_at(offs, open_brace)
        selection = numbered(lines, first, min(line_at(offs, close_brace), first + SELECTION_LINES - 1))
        runs = member_runs(text, masked, offs, lines, open_brace, close_brace)
        assign_groupings([member for run in runs for member in run])
        for run in runs:
            found.extend(member_run_facts(rel, owner, lines, run, selection))
        for group in declaration_groups(text, masked, offs, lines, open_brace, close_brace, owner):
            found.extend(paren_column_facts(rel, owner, lines, group, selection))
    for head in NAMESPACE_HEAD.finditer(masked):
        open_brace = head.end() - 1
        close_brace = match_brace(masked, open_brace)
        owner = head.group(1) or "(anonymous namespace)"
        first = line_at(offs, open_brace)
        selection = numbered(lines, first, min(line_at(offs, close_brace), first + SELECTION_LINES - 1))
        runs = member_runs(text, masked, offs, lines, open_brace, close_brace)
        assign_groupings([member for run in runs for member in run])
        for run in runs:
            found.extend(member_run_facts(rel, owner, lines, run, selection))
    return found


def declaration_groups(text, masked, offs, lines, open_brace, close_brace, owner):
    """The one-line member-function declarations directly inside one class body."""
    statements = []
    start = open_brace
    for n in range(line_at(offs, open_brace) + 1, line_at(offs, close_brace) + 1):
        if SEPARATOR_LINE.match(lines[n - 1]):
            statements.extend(block_statements(text, masked, offs, start, min(offs[n - 1], close_brace)))
            statements.append(None)
            start = min(offs[n] - 1, close_brace)
    statements.extend(block_statements(text, masked, offs, start, close_brace))
    groups = [[]]
    previous = None
    for statement in statements:
        declaration = None
        if statement is not None and statement.first == statement.last:
            declaration = function_declaration(masked[offs[statement.first - 1]:].split("\n", 1)[0], statement.first, owner)
        if declaration is None or (previous is not None and blank_lines_between(lines, previous, statement) > 0):
            groups.append([])
        if declaration is not None:
            groups[-1].append(declaration)
        previous = statement
    return [group for group in groups if len(group) > 1]


def function_declaration(masked_line, number, owner):
    """A member-function declaration's line and ( column."""
    word = re.match(r"\s*([A-Za-z_~]\w*)", masked_line)
    if not word or word.group(1) in DECLARATION_SKIP_WORDS:
        return None
    shallow = without_templates(masked_line)
    hit = re.search(r"(~?[A-Za-z_]\w*|operator\s*\S+?)(\s*)\(", shallow)
    if not hit or re.search(r"[={]", shallow[:hit.start()]):
        return None
    if hit.group(1).lstrip("~") == owner:
        return None
    if masked_line.count("(") != masked_line.count(")"):
        return None
    return {"line": number, "paren": hit.end() - 1}


def paren_column_facts(rel, owner, lines, group, selection):
    """The ( column facts of one group of member-function declarations."""
    statements = numbered(lines, group[0]["line"], group[-1]["line"])
    columns = {d["paren"] for d in group}
    if len(columns) < 2:
        return []
    fact = ("The member-function declarations on lines %d-%d stand their ( in %d different columns; every declaration in a group, "
            "with or without parameters, shares one ( column." % (group[0]["line"], group[-1]["line"], len(columns)))
    return [{"file": rel, "line": group[0]["line"], "check": "parenColumn", "function": "%s (declarations)" % owner,
             "fact": fact, "statements": statements, "selection": selection}]


def member_run_facts(rel, owner, lines, run, selection):
    """The grouping facts of one run of data members: a type family, or the composed classes."""
    found = []
    groups = []
    for index, member in enumerate(run):
        if index == 0 or blank_lines_between(lines, run[index - 1], member) > 0:
            groups.append([member])
        else:
            groups[-1].append(member)

    def unit(check, member, fact, extra):
        base = {"file": rel, "line": member.first, "check": check, "function": "%s (data members)" % owner, "fact": fact, "selection": selection}
        base.update(extra)
        return base

    for earlier, later in zip(run, run[1:]):
        gap = blank_lines_between(lines, earlier, later)
        pair = numbered(lines, earlier.first, later.last)
        if gap == 0 and earlier.grouping != later.grouping:
            found.append(unit("mixedTypes", later, "%s (line %d, %s) and %s (line %d, %s) share a group but neither a type family nor a set of composed classes."
                              % (opening(described(earlier)), earlier.first, earlier.grouping, described(later), later.first, later.grouping), {"statements": pair}))
        elif gap == 1 and earlier.grouping == later.grouping != COMPOSED and not (earlier.multi_line() or later.multi_line()):
            above = [group for group in groups if earlier in group][0]
            below = [group for group in groups if later in group][0]
            fact, extra = split_family_fact(earlier, later, [m for m in above if m.grouping == later.grouping], [m for m in below if m.grouping == later.grouping])
            extra["statements"] = numbered(lines, above[0].first, below[-1].last)
            found.append(unit("splitFamily", later, fact, extra))

    for group in groups:
        if group[0].grouping.startswith(COMPOSED[:8]) or any(m.grouping != group[0].grouping for m in group):
            continue
        undivided = undivided_family(lines, group, group[0].grouping)
        if undivided:
            found.append(unit("undividedFamily", group[0], *undivided))

    reported = set()
    for g, group in enumerate(groups):
        for later_group in groups[g + 2:]:
            for member in group:
                for other in later_group:
                    key = (member.grouping, group[0].first)
                    crossed = [m for m in run if group[-1].last < m.first and m.last < later_group[0].first]
                    if member.grouping != other.grouping or member.grouping == COMPOSED or key in reported or all(m.grouping == member.grouping for m in crossed):
                        continue
                    reported.add(key)
                    named = {m.operation for m in crossed}
                    reads = sorted(named & {path[0] for path in other.paths})
                    fixed = "no - line %d could move up beside line %d; check that no constructor initializer list or destructor relies on the members it would cross being built before it" % (other.first, member.first)
                    if reads:
                        fixed = "yes - line %d's initializer reads %s, declared in between" % (other.first, ", ".join(reads))
                    found.append(unit("scatteredOperation", other, "%s (line %d) and %s (line %d) share one grouping (%s), but other groups stand between them (lines %d-%d)."
                                      % (opening(described(member)), member.first, described(other), other.first, other.grouping, group[-1].last + 1, later_group[0].first - 1),
                                      {"statements": numbered(lines, member.first, member.last) + "\n...\n" + numbered(lines, other.first, other.last),
                                       "between": numbered(lines, group[-1].last + 1, later_group[0].first - 1),
                                       "dependency": fixed, "object": "none", "setters": "no - they are data members"}))
    return found


def parse_range(word):
    """file:first-last into (file, first, last), or None when the word names a path."""
    hit = re.match(r"^(.+):(\d+)-(\d+)$", word)
    if not hit:
        return None
    return hit.group(1), int(hit.group(2)), int(hit.group(3))


def collect_grouping_units(opts):
    """Collect grouping fact units without performing any edits or formatting."""
    ranges = [parse_range(word) for word in opts.paths]
    selected = [r for r in ranges if r]
    paths = [word for word, r in zip(opts.paths, ranges) if r is None]
    whole = set()
    if paths or not selected:
        whole = set(scoped_files(paths))
    unknown = sorted({r[0] for r in selected} - set(source_files()))
    if unknown:
        raise Refusal("not a source file: %s" % ", ".join(unknown))
    added = None
    if opts.diff:
        added = added_lines(session_id(opts.session))
        if not added:
            return []

    def in_scope(rel, first, last):
        return rel in whole or any(rel == r and first <= end and last >= begin for r, begin, end in selected)

    units = []
    seen = set()
    files = sorted(whole | {r[0] for r in selected})
    facts = []
    for func in scan_functions(files):
        if not in_scope(func.file, func.start, func.end):
            continue
        if added is not None and not any((func.file, n) in added for n in range(func.start, func.end + 1)):
            continue
        facts.extend(function_facts(func))
    for rel in files:
        if declares(rel):
            facts.extend(member_facts(rel))
    for fact in facts:
        fact["id"] = "%s:%d:%s" % (fact["file"], fact["line"], fact["check"])
        if fact["id"] in seen or not in_scope(fact["file"], fact["line"], fact["line"]):
            continue
        if added is not None and not touches(fact, added):
            continue
        seen.add(fact["id"])
        units.append(fact)
    return units


def cmd_grouping(opts):
    """Print one JSON unit per grouping fact, or one-line --brief summaries."""
    units = collect_grouping_units(opts)
    if opts.brief:
        fixed = [unit for unit in units if unit.get("dependency", "").startswith("yes")]
        divided = [unit for unit in units if unit.get("division", "").startswith("yes")]
        for unit in units:
            if unit in fixed or unit in divided:
                continue
            print("%s:%d %s (%s): %s" % (unit["file"], unit["line"], unit["check"], unit["function"], " ".join([unit["fact"], unit.get("division", ""), unit.get("clusters", "")]).strip()))
        if fixed:
            print("%d more facts left out: a dependency fixes each one's order" % len(fixed))
        if divided:
            print("%d more facts left out: a shared name word or initializer call sets one side of each blank line apart" % len(divided))
        return 0
    print(json.dumps(units, indent=2))
    return 0


def touches(fact, added):
    """Whether the turn added any line the fact's statements stand on."""
    numbers = {int(row.split("  ", 1)[0]) for row in fact["statements"].split("\n") if row.split("  ", 1)[0].isdigit()}
    return any((fact["file"], n) in added for n in numbers)
