"""The data members a class handles as one unit: members its functions write in one unbroken run of
writes - assignments, increments, and the resetting calls clear, reset, fill and assign, blank lines
allowed between them - while its header declares them in different groups.

This is the measure behind the rule that one concept's members are nested in a struct named for it.
It reads the concept from use rather than from names, so members whose names share no word
(activePage, viewedRuleId, viewedOutline) are found, and members whose names merely share one
(statusText, statusIsError) are found only when code really does write them as one. A member set is
reported with how many runs write all of it and how many header groups it is spread over; a set that
a larger one covers in every run it appears in is left out, so each concept is reported once, at the
size it is really written at. Members only read together are not seen."""

import re
from itertools import combinations

from ..workspace import declares, read
from ..reading.cxx_scan import scan_functions
from ..reading.cxx_text import line_offsets, mask, match_brace
from .grouping import (CLASS_HEAD, blank_lines_between, block_statements, body_brace, member_runs,
                       parameter_names, statement_blocks)

RESETS = ("clear", "reset", "fill", "assign")


class Together:
    """One set of a class's data members written as one unit: the class, the members in the order
    the header declares them, where each is declared, the runs that write all of them, and how many
    header groups they are spread over."""

    def __init__(self, owner, names, declared, sites):
        self.owner = owner
        self.names = sorted(names, key=lambda name: declared[name][1])
        self.declared = [(name,) + declared[name][:2] for name in self.names]
        self.sites = sorted(sites)
        self.count = len(sites)
        self.members = len(names)
        self.groups = len({declared[name][2] for name in names})
        self.copies = [(rel, line, line) for rel, line in self.sites] + [(rel, line, line) for _, rel, line in self.declared]


def declared_members(headers):
    """class -> {data member: (header, line, group)}, where the group names one blank-line-separated
    group of data members in one class body, so two members share it only when the header declares
    them together."""
    table = {}
    for rel in headers:
        text = read(rel)
        masked = mask(text)
        offs = line_offsets(text)
        lines = text.split("\n")
        for head in CLASS_HEAD.finditer(masked):
            open_brace = head.end() - 1
            close_brace = match_brace(masked, open_brace)
            members = table.setdefault(head.group(1), {})
            group = 0
            for run in member_runs(text, masked, offs, lines, open_brace, close_brace):
                group += 1
                for index, member in enumerate(run):
                    if index > 0 and blank_lines_between(lines, run[index - 1], member) > 0:
                        group += 1
                    if member.operation:
                        members.setdefault(member.operation, (rel, member.first, (rel, head.start(), group)))
    return table


def written_member(statement, members):
    """The member a statement writes, as a whole or through one of its fields, or "" when it writes
    none of them."""
    target = ""
    if statement.kind == "assignment":
        target = statement.operation
    elif statement.kind == "call" and statement.operation in RESETS:
        target = statement.receiver
    target = re.sub(r"^this\s*->\s*", "", target.strip().lstrip("*&").strip())
    name = re.match(r"[A-Za-z_]\w*", target)
    if name and name.group(0) in members:
        return name.group(0)
    return ""


def write_runs(func, members):
    """(line, members) for every run of two or more members one function writes with nothing but
    writes of members between them. A local or parameter that shares a member's name hides it."""
    text = read(func.file)
    masked = mask(text)
    offs = line_offsets(text)
    body = body_brace(masked, offs, func)
    if body is None:
        return []
    blocks = [block_statements(text, masked, offs, open_brace, close_brace)
              for open_brace, close_brace in statement_blocks(masked, body[0], body[1])]
    hidden = parameter_names(func) | {s.operation for statements in blocks for s in statements if s.kind == "declaration"}
    owned = {name for name in members if name not in hidden}
    runs = []
    for statements in blocks:
        run = set()
        first = 0
        for statement in statements + [None]:
            name = ""
            if statement is not None:
                name = written_member(statement, owned)
            if name:
                if not run:
                    first = statement.first
                run.add(name)
                continue
            if len(run) > 1:
                runs.append((first, run))
            run = set()
    return runs


def member_sets(files):
    """Every set of members some class writes as one unit and declares across more than one header
    group: each run's members, and what any two runs of one class share, each with every run that
    writes all of it, less the sets a larger one covers in every run they appear in."""
    declared = declared_members([rel for rel in files if declares(rel)])
    written = {}
    for func in scan_functions(files):
        members = declared.get(func.owner)
        if not members:
            continue
        for line, names in write_runs(func, members):
            written.setdefault(func.owner, []).append((func.file, line, frozenset(names)))
    found = []
    for owner, runs in written.items():
        candidates = {names for _, _, names in runs}
        for (_, _, first), (_, _, second) in combinations(runs, 2):
            if len(first & second) > 1:
                candidates.add(first & second)
        kept = []
        for names in candidates:
            sites = {(rel, line) for rel, line, written_names in runs if names <= written_names}
            together = Together(owner, names, declared[owner], sites)
            if together.groups > 1:
                kept.append((names, together))
        for names, together in kept:
            covered = any(names < other and together.count == larger.count for other, larger in kept)
            if not covered:
                found.append(together)
    return found
