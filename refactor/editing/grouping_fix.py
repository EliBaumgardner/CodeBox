"""The refactor.edit batch `refactor.grouping --batch` prints: the fixes of the grouping facts that need
no judgement, so a sweep is one command and a review of the diff. Three facts are fixed. A double
blank line is cut to one. Declarations of different type families sharing a group are split in place,
a blank line wherever the family changes, so no declaration moves and no initializer order changes.
A run of one-line namespace-scope or file-scope declarations is the exception: it is sorted into one group per family,
in order of first appearance, unless an initializer names another constant of the run.
A group of locals declared after its block started acting moves up, whole, into the block's leading
declarations - into the group of its own family when one is there, else into a new group after them.
It moves only when every declaration in it is one line of one family, refactor.grouping finds no shared
data with the statements it crosses, and the move cannot change what runs: an initializer that makes a
call crosses no call and no exit, and one that dereferences or indexes crosses no exit, since a return,
continue or null check above it may be what makes it safe. A local of class type counts as a call,
its constructor, so a lock or other guard never moves across anything. Every group a fix touches has its type, =
and { columns aligned again. The rest - crowded, split, scattered, multi-line and paren-column facts,
and every late declaration these limits hold back - stay with the statement_grouping tree."""

import difflib
import re

from ..workspace import read
from ..reading.cxx_scan import scan_functions
from ..reading.cxx_text import line_offsets, line_at, mask
from ..reading.cxx_blocks import (BUILTIN_TYPES, block_statements, body_brace, dependency, parameter_names,
                                    statement_blocks, top_level, type_family, without_templates)

EXITS = re.compile(r"\b(?:return|break|continue|throw|goto|co_return)\b")
CALL = re.compile(r"\b(?!(?:if|for|while|switch|catch|return)\b)[A-Za-z_]\w*\s*(?:<[^;()]*>)?\s*\(")
DEREFERENCE = re.compile(r"->|\[|\*")
DECLARED_NAME = re.compile(r"([A-Za-z_]\w*|\[[^\]]*\])\s*(?:=|\{|\(|;|\[|$)")
INITIALIZER = re.compile(r"(?<![=!<>])=(?!=)|\{")
TYPE_TEXT = re.compile(r"^[\w:<>,\s*&]+$")
NOT_TYPE_WORDS = ("return", "delete", "throw", "case", "goto", "using", "typedef", "friend", "co_return")


class Plan:
    """The line edits of one file: lines removed, blank lines opened above a line, and lines inserted
    above or below one, with the lines whose groups need aligning again."""

    def __init__(self, lines):
        self.lines = list(lines)
        self.removed = set()
        self.blank_above = set()
        self.above = {}
        self.below = {}
        self.touched = set()


class GroupInsert:
    """Lines inserted as or into a group: later moves of the same family join it, above the blank line
    that closes it when it has one."""

    def __init__(self, lines, closed):
        self.lines = lines
        self.closed = closed

    def append(self, texts):
        if self.closed:
            self.lines[len(self.lines) - 1:len(self.lines) - 1] = texts
        else:
            self.lines.extend(texts)


def parsed_declaration(line):
    """(indent, type, name, rest) of a one-line declaration of one name, or None for anything else -
    several declarators, a structured binding, a direct-initialized local or a function."""
    masked = mask(line)
    if not masked.rstrip().endswith(";"):
        return None
    shallow = top_level(without_templates(masked))
    head = re.split(r"(?<![=!<>])=(?!=)|;", shallow, maxsplit=1)[0]
    if "," in head or "(" in head or ")" in head:
        return None
    name = DECLARED_NAME.search(shallow)
    if not name or name.group(1).startswith("["):
        return None
    indent = len(line) - len(line.lstrip())
    declared_type = line[indent:name.start()].rstrip()
    if not declared_type or not TYPE_TEXT.match(declared_type) or "<<" in declared_type or declared_type.split()[0] in NOT_TYPE_WORDS:
        return None
    return line[:indent], declared_type, name.group(1), line[name.end(1):]


def initialized(rest):
    """Whether what follows a declared name is an = or { initializer, the two the columns align."""
    stripped = rest.lstrip()
    return (stripped.startswith("=") and not stripped.startswith("==")) or stripped.startswith("{")


def aligned(group):
    """The lines of one group of declarations with their names in one column and their initializers in
    another, or the group unchanged when one of its lines is not a plain declaration or indents
    differently."""
    parsed = [parsed_declaration(line) for line in group]
    if any(p is None for p in parsed) or len({p[0] for p in parsed}) > 1:
        return group
    type_width = max(len(p[1]) for p in parsed)
    name_width = max([len(p[2]) for p in parsed if initialized(p[3])] or [0])
    out = []
    for indent, declared_type, name, rest in parsed:
        if initialized(rest):
            out.append("%s%s %s %s" % (indent, declared_type.ljust(type_width), name.ljust(name_width), rest.lstrip()))
        else:
            out.append("%s%s %s%s" % (indent, declared_type.ljust(type_width), name, rest.lstrip(" ")))
    return out


def fix_double_blank(plan, line):
    """Cut the blank lines above a statement to one."""
    above = line - 1
    blanks = []
    while above >= 1 and not plan.lines[above - 1].strip():
        blanks.append(above)
        above -= 1
    if len(blanks) < 2:
        return False
    plan.removed.update(blanks[1:])
    return True


def fix_mixed_types(plan, line):
    """Open a blank line above a declaration whose family differs from the one above it."""
    if line - 1 in plan.removed or line in plan.removed or not plan.lines[line - 2].strip():
        return False
    plan.blank_above.add(line)
    plan.touched.update((line - 1, line))
    return True


def fix_mixed_run(plan, line, done):
    """Sort the run of one-line namespace-scope declarations holding this line into one group per type
    family, the families in order of first appearance and a blank line between them. The run is the
    consecutive lines around it; it is left alone when a line is not a plain one-line declaration or an
    initializer names another declaration of the run, since moving it could change what it reads.
    Returns the lines of the run, so the facts inside it are counted as fixed together."""
    first = last = line
    while first > 1 and parsed_declaration(plan.lines[first - 2]) is not None:
        first -= 1
    while last < len(plan.lines) and parsed_declaration(plan.lines[last]) is not None:
        last += 1
    block = plan.lines[first - 1:last]
    parsed = [parsed_declaration(text) for text in block]
    if any(p is None for p in parsed) or first in done:
        return None
    names = {p[2] for p in parsed}
    for p in parsed:
        initializer = p[3].split("=", 1)[-1]
        if names & set(re.findall(r"[A-Za-z_]\w*", initializer)):
            return None
    families = []
    for text in block:
        family = type_family(text.strip())
        if family not in families:
            families.append(family)
    ordered = [text for family in families for text in block if type_family(text.strip()) == family]
    plan.lines[first - 1:last] = ordered
    position = first
    for family in families:
        if position != first:
            plan.blank_above.add(position)
        plan.touched.update(range(position, position + sum(1 for text in ordered if type_family(text.strip()) == family)))
        position += sum(1 for text in ordered if type_family(text.strip()) == family)
    done.add(first)
    return range(first, last + 1)


def file_blocks(rel):
    """Every statement block of every function in one file: (first line, statements, the function's
    locals and parameters)."""
    text = read(rel)
    masked = mask(text)
    offs = line_offsets(text)
    blocks = []
    for func in scan_functions([rel]):
        if func.file != rel:
            continue
        body = body_brace(masked, offs, func)
        if body is None:
            continue
        found = [(line_at(offs, open_brace), block_statements(text, masked, offs, open_brace, close_brace))
                 for open_brace, close_brace in statement_blocks(masked, body[0], body[1])]
        locals_ = parameter_names(func) | {s.operation for _, statements in found for s in statements if s.kind == "declaration"}
        blocks.extend((first, statements, locals_) for first, statements in found)
    return blocks


def safe_to_move(statement, crossed, locals_):
    """Whether moving a one-line declaration above the statements it crosses keeps what the block does:
    no shared data, and no call or dereference lifted over an exit or, for a call, over another call."""
    if statement.multi_line() or dependency(statement, crossed, "before it", locals_).startswith("yes"):
        return False
    initializer = INITIALIZER.split(statement.flat, maxsplit=1)[1:]
    value = ""
    if initializer:
        value = initializer[0]
    exits = any(EXITS.search(s.flat) for s in crossed)
    base = statement.family.split()[-1]
    constructs = base not in ("reference", "pointer") and base not in BUILTIN_TYPES
    if constructs or CALL.search(value):
        return not exits and not any(CALL.search(s.flat) for s in crossed)
    if DEREFERENCE.search(value):
        return not exits
    return True


def fix_late_declaration(plan, blocks, line, moved_groups):
    """Move a late group of one-line declarations up into its block's leading declarations."""
    for first, statements, locals_ in blocks:
        index = next((i for i, s in enumerate(statements) if s.first == line and s.kind == "declaration"), None)
        if index is None:
            continue
        leading = []
        for s in statements:
            if s.kind != "declaration":
                break
            leading.append(s)
        group = [statements[index]]
        for s in statements[index + 1:]:
            if s.kind != "declaration" or s.first != group[-1].last + 1:
                break
            group.append(s)
        crossed = statements[len(leading):index]
        if len({s.family for s in group}) > 1 or not all(safe_to_move(s, crossed, locals_) for s in group):
            return False
        start, end = group[0].first, group[-1].last
        if any(n in plan.removed or n in plan.blank_above for n in range(start, end + 2)):
            return False
        texts = plan.lines[start - 1:end]
        key = (first, group[0].family)
        if key in moved_groups:
            moved_groups[key].append(texts)
        else:
            same = [s for s in leading if s.family == group[0].family and not s.multi_line()]
            if same:
                anchor = same[-1].last
                plan.below.setdefault(anchor, [])
                plan.touched.add(anchor)
                moved_groups[key] = GroupInsert(plan.below[anchor], False)
            elif leading:
                anchor = leading[-1].last
                closed = bool(plan.lines[anchor].strip())
                plan.below.setdefault(anchor, []).append("")
                if closed:
                    plan.below[anchor].append("")
                moved_groups[key] = GroupInsert(plan.below[anchor], closed)
            else:
                anchor = statements[0].first
                plan.above.setdefault(anchor, []).append("")
                moved_groups[key] = GroupInsert(plan.above[anchor], True)
            moved_groups[key].append(texts)
        plan.removed.update(range(start, end + 1))
        plan.touched.update((start - 1, end + 1))
        before_blank = start > 1 and not plan.lines[start - 2].strip()
        after_blank = end < len(plan.lines) and not plan.lines[end].strip()
        after_close = end < len(plan.lines) and plan.lines[end].strip().startswith("}")
        if before_blank and (after_blank or after_close):
            plan.removed.add(start - 1)
        elif after_blank and start > 1 and plan.lines[start - 2].rstrip().endswith("{"):
            plan.removed.add(end + 1)
        return True
    return False


def planned_lines(plan):
    """The file's lines with the plan applied, each paired with whether its group needs aligning."""
    out = []
    for number, text in enumerate(plan.lines, 1):
        for inserted in plan.above.get(number, []):
            out.append((inserted, bool(inserted.strip())))
        if number in plan.blank_above:
            out.append(("", False))
        if number not in plan.removed:
            out.append((text, number in plan.touched))
        for inserted in plan.below.get(number, []):
            out.append((inserted, bool(inserted.strip())))
    return out


def realigned(pairs):
    """The lines with every run of declarations that holds a touched line aligned again."""
    out = []
    run = []
    for text, touched in pairs + [("", False)]:
        if parsed_declaration(text) is not None:
            run.append((text, touched))
            continue
        if run:
            group = [t for t, _ in run]
            if any(touched_line for _, touched_line in run):
                group = aligned(group)
            out.extend(group)
            run = []
        out.append(text)
    return out[:-1]


def hunks(before, after):
    """The replacements turning one file's lines into the others. Each old text grows by a line of
    context at a time until it occurs once in the file as it is and nowhere in the file as it will be,
    so applying the hunks in order never matches one against text an earlier hunk wrote."""
    whole = "\n".join(before)
    result = "\n".join(after)
    found = []
    matcher = difflib.SequenceMatcher(a=before, b=after, autojunk=False)
    for group in matcher.get_grouped_opcodes(1):
        i1, i2, j1, j2 = group[0][1], group[-1][2], group[0][3], group[-1][4]
        while i1 > 0 or i2 < len(before):
            old = "\n".join(before[i1:i2])
            new = "\n".join(after[j1:j2])
            if whole.count(old) == 1 and result.count(old) <= new.count(old):
                break
            if i1 > 0:
                i1 -= 1
                j1 -= 1
            if i2 < len(before):
                i2 += 1
                j2 += 1
        if found and i1 <= found[-1][1]:
            previous = found.pop()
            i1, j1 = previous[0], previous[2]
        found.append((i1, i2, j1, j2))
    return [("\n".join(before[i1:i2]), "\n".join(after[j1:j2])) for i1, i2, j1, j2 in found]


def grouping_batch(units):
    """The refactor.edit batch fixing the units that need no judgement, and a summary line of what it
    fixed and what it left."""
    by_file = {}
    for unit in units:
        by_file.setdefault(unit["file"], []).append(unit)
    out = []
    fixed = 0
    for rel in sorted(by_file):
        lines = read(rel).split("\n")
        plan = Plan(lines)
        blocks = None
        moved_groups = {}
        sorted_runs = set()
        sorted_lines = set()
        for unit in sorted(by_file[rel], key=lambda u: u["line"]):
            check = unit["check"]
            done = False
            if check == "doubleBlank":
                done = fix_double_blank(plan, unit["line"])
            elif check == "mixedTypes" and unit.get("inNamespace"):
                run_lines = fix_mixed_run(plan, unit["line"], sorted_runs)
                done = run_lines is not None or unit["line"] in sorted_lines
                if run_lines is not None:
                    sorted_lines.update(run_lines)
            elif check == "mixedTypes":
                done = fix_mixed_types(plan, unit["line"])
            elif check == "lateDeclaration" and unit.get("dependency", "").startswith("no"):
                if blocks is None:
                    blocks = file_blocks(rel)
                done = fix_late_declaration(plan, blocks, unit["line"], moved_groups)
            if done:
                fixed += 1
        after = realigned(planned_lines(plan))
        if after == lines:
            continue
        out.append("@@@ " + rel)
        for old, new in hunks(lines, after):
            out.extend(["<<<", old, "===", new, ">>>"])
    summary = "refactor.grouping --batch: fixed %d of %d facts; the other %d need judging (unit-check.sh statement_grouping)" % (fixed, len(units), len(units) - fixed)
    return "\n".join(out), summary
