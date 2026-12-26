#!/usr/bin/env python3
"""Lazy command dispatcher for the refactor.* suite."""

import sys

from refactor.cli_args import (
    SMELL_POINTER_LEVELS,
    SMELL_RULES,
    build_parser,
    cmd_help,
    extract_select_index,
    reorder_subcommand_args,
    resolve_encap_arguments,
    resolve_scope,
    selection_location,
)
from refactor.reporting import colors
from refactor.workspace import Refusal


def consult_oracle(opts, location):
    """Print clang's second opinion on the range, when the command line asked for one."""
    if location is None or not getattr(opts, "oracle", False):
        return
    from refactor.editing.encapsulate import parse_location
    from refactor.reporting.oracle import report as oracle_report

    try:
        rel, start, end, _, _ = parse_location(location)
    except Refusal:
        return
    oracle_report(rel, start, end, opts.name)


def _run_smell(opts):
    from refactor.reporting.smell import cmd_smell

    opts.words, opts.select = extract_select_index(opts.words, getattr(opts, "select", None))
    opts.rules = [w for w in opts.words if w in SMELL_RULES]
    opts.pointer_level = "owning"
    for word in opts.words:
        if word in SMELL_POINTER_LEVELS:
            opts.pointer_level = word
    resolve_scope(opts, [w for w in opts.words
                         if w not in SMELL_RULES and w not in SMELL_POINTER_LEVELS])
    return cmd_smell(opts)


def _run_find(opts):
    from refactor.reporting.find import KINDS, cmd_find, take_condition, take_kind

    distance = getattr(opts, "near", None)
    if distance is None:
        distance = getattr(opts, "distance", None)
    opts.kind, rest = take_kind(opts.kind, opts.words)
    rest, opts.select = extract_select_index(rest, getattr(opts, "select", None))
    if rest and rest[0].isdigit() and distance is None:
        distance = int(rest[0])
        rest = rest[1:]
    opts.condition, rest = take_condition(KINDS[opts.kind], rest)
    remaining = []
    for word in rest:
        if word.isdigit() and distance is None:
            distance = int(word)
        else:
            remaining.append(word)
    if distance is None:
        for group in opts.condition.groups:
            for term in group:
                if term.field in ("distance", "dist") and isinstance(term.value, int):
                    distance = max(distance or 0, term.value)
    opts.distance = distance if distance is not None else 0
    resolve_scope(opts, remaining)
    return cmd_find(opts)


def _run_grouping(opts):
    from refactor.reporting.grouping import cmd_grouping, collect_grouping_units

    if opts.batch:
        from refactor.editing.grouping_fix import grouping_batch

        units = collect_grouping_units(opts)
        batch, summary = grouping_batch(units)
        if batch:
            print(batch)
        print(summary, file=sys.stderr)
        return 0
    return cmd_grouping(opts)


def _run_reporting(opts):
    if opts.cmd == "smell":
        return _run_smell(opts)
    if opts.cmd == "find":
        return _run_find(opts)
    if opts.cmd == "grouping":
        return _run_grouping(opts)
    if opts.cmd == "tidy":
        from refactor.reporting.tidy import cmd_tidy
        return cmd_tidy(opts)
    if opts.cmd in ("refs", "callers", "reach", "show"):
        from refactor.reporting.lookup import cmd_callers, cmd_reach, cmd_refs, cmd_show
        return {"refs": cmd_refs, "callers": cmd_callers, "reach": cmd_reach, "show": cmd_show}[opts.cmd](opts)
    if opts.cmd == "turn":
        from refactor.reporting.turn import cmd_turn
        return cmd_turn(opts)
    if opts.cmd == "units":
        from refactor.reporting.units import cmd_units
        return cmd_units(opts)
    if opts.cmd == "decompose":
        from refactor.reporting.decompose import cmd_decompose
        return cmd_decompose(opts)
    raise Refusal("unknown command: %s" % opts.cmd)


def main():
    if sys.argv[1:2] == ["layers"]:
        from pathlib import Path
        import subprocess
        from refactor.workspace import ROOT
        candidates = [Path(ROOT) / "External" / "JuceKit" / "Tools" / "CheckLayers.py",
                      Path(ROOT) / "CMake" / "CheckLayers.py",
                      Path(ROOT) / "cmake" / "CheckLayers.py"]
        found = [candidate for candidate in candidates if candidate.is_file()]
        arguments = sys.argv[2:]
        if not found:
            return 3
        if arguments == ["--locate"]:
            print(found[0])
            return 0
        if "--root" not in arguments:
            arguments = [*arguments, "--root", str(ROOT)]
        return subprocess.call([sys.executable, str(found[0]), *arguments])
    ap, sub, ex = build_parser()
    argv = reorder_subcommand_args(ap, sys.argv[1:])
    opts = ap.parse_args(argv)

    if getattr(opts, "no_color", False):
        colors.set_color_mode("never")
    elif getattr(opts, "color", None):
        colors.set_color_mode(opts.color)

    if opts.cmd == "move":
        from refactor.editing.move import run
        return run(opts)
    if opts.cmd == "help":
        return cmd_help(sub, opts.topic, __file__)
    if opts.cmd == "init":
        from refactor.init_project import cmd_init
        return cmd_init(opts)
    if opts.cmd == "watch-selection":
        from refactor.ide_selection import watch_selection
        return watch_selection()
    if opts.cmd == "undo":
        from refactor.history import cmd_undo
        from refactor.transaction import verify
        return cmd_undo(opts, verify)

    if opts.cmd in ("smell", "find", "tidy", "refs", "callers", "reach", "show", "turn", "units", "grouping", "decompose"):
        try:
            return _run_reporting(opts)
        except Refusal as err:
            print("refactor: refused - %s" % err, file=sys.stderr)
            return 2

    from refactor.transaction import apply_edits

    if opts.cmd == "rewrite":
        from refactor.editing.rewrite import cmd_rewrite
        try:
            edits, note = cmd_rewrite(opts, resolve_scope)
        except Refusal as err:
            print("refactor: refused - %s" % err, file=sys.stderr)
            return 2
        if not edits:
            print("refactor: %s" % note)
            return 0
        return apply_edits(edits, note, opts)

    if opts.cmd in ("const_exper", "constexpr"):
        from refactor.editing.constexpr import cmd_constexpr
        try:
            resolve_scope(opts, opts.words)
            edits, note = cmd_constexpr(opts)
        except Refusal as err:
            print("refactor: refused - %s" % err, file=sys.stderr)
            return 2
        if not edits:
            print("refactor: %s" % note)
            return 0
        return apply_edits(edits, note, opts)

    if opts.cmd == "order":
        from refactor.editing.order import cmd_order
        try:
            resolve_scope(opts, opts.words)
            edits, note = cmd_order(opts)
        except Refusal as err:
            print("refactor: refused - %s" % err, file=sys.stderr)
            return 2
        if note == "check":
            return 1
        if not edits:
            if note is not None:
                print("refactor: %s" % note)
            return 0
        return apply_edits(edits, note, opts)

    if opts.cmd == "encap":
        resolve_encap_arguments(opts, ex)
    if opts.cmd == "replace" and opts.replacement is None:
        opts.range, opts.replacement = None, opts.range

    location = None
    try:
        if opts.cmd == "edit":
            from refactor.editing.batch_edit import cmd_edit
            opts.no_build = not opts.build
            edits, note = cmd_edit(opts)
        elif opts.cmd == "decap":
            from refactor.editing.decapsulate import cmd_decapsulate
            edits, note = cmd_decapsulate(opts.target, opts)
        elif opts.cmd == "replace":
            from refactor.editing.replace import cmd_replace
            if opts.replacement is None:
                raise Refusal("replace needs the selection written out again with the new "
                              "names, quoted - refactor.replace '<the new text>'")
            location = selection_location(opts)
            edits, note = cmd_replace(location, opts.replacement, opts)
        else:
            from refactor.editing.encapsulate import cmd_encapsulate
            location = selection_location(opts)
            edits, note = cmd_encapsulate(location, opts.name, opts)
    except Refusal as err:
        print("refactor: refused - %s" % err, file=sys.stderr)
        consult_oracle(opts, location)
        return 2

    consult_oracle(opts, location)
    return apply_edits(edits, note, opts)


if __name__ == "__main__":
    sys.exit(main())
