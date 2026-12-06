"""Undo history stack, diff summaries, and refactor.undo implementation."""

import difflib
import hashlib
import json
import os
import re
import sys
import time

from refactor.reporting import colors
from refactor.workspace import CONFIG, ROOT, Refusal, read, write

HISTORY_DEPTH = 50


def history_file():
    """Where the refactor history is kept: one stack per project in the user's cache."""
    if CONFIG["history"]:
        return os.path.join(ROOT, os.path.expanduser(CONFIG["history"]))
    cache = os.environ.get("XDG_CACHE_HOME") or os.path.expanduser(os.path.join("~", ".cache"))
    digest = hashlib.sha1(os.path.realpath(ROOT).encode()).hexdigest()[:10]
    return os.path.join(cache, "refactor-tools", "%s-%s" % (os.path.basename(ROOT), digest),
                        "history.json")


def load_history():
    """The stack of completed refactors, oldest first, empty when none has been recorded."""
    try:
        with open(history_file()) as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return []


def save_history(entries):
    """Replace the stack atomically so an interrupted write cannot truncate history."""
    path = history_file()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    pending = path + ".tmp"
    with open(pending, "w") as fh:
        json.dump(entries, fh)
    os.replace(pending, path)


def line_summary(before, after):
    """How one rewrite reads at a glance: lines added, lines removed, and where they land."""
    old, new = before.split("\n"), after.split("\n")
    added, removed, spots = 0, 0, []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, old, new).get_opcodes():
        if tag == "equal":
            continue
        added += j2 - j1
        removed += i2 - i1
        if j2 > j1:
            spots.append([j1 + 1, j2])
        else:
            point = max(1, min(j1 + 1, len(new)))
            spots.append([point, point])
    if not spots:
        return "unchanged"

    merged = [spots[0]]
    for low, high in spots[1:]:
        if low <= merged[-1][1] + 1:
            merged[-1][1] = max(merged[-1][1], high)
        else:
            merged.append([low, high])

    shown = []
    for low, high in merged:
        if low == high:
            shown.append("%d" % low)
        else:
            shown.append("%d-%d" % (low, high))
    label = "lines"
    if len(merged) == 1 and merged[0][0] == merged[0][1]:
        label = "line"
    return "+%d -%d  %s %s" % (added, removed, label, ", ".join(shown))


def styled_line_summary(before, after):
    """Line summary with colorized +/- and line numbers."""
    raw = line_summary(before, after)
    if not colors.is_color_enabled() or raw == "unchanged":
        return raw
    m = re.match(r"^\+(\d+)\s+-(\d+)\s+(lines?)\s+(.*)$", raw)
    if not m:
        return raw
    added, removed, label, spots = m.groups()
    return "%s %s  %s %s" % (
        colors.green("+%s" % added),
        colors.red("-%s" % removed),
        colors.dim(label),
        colors.yellow(spots),
    )


def record_history(command, note, before, after):
    """Remember one completed refactor, so undo can put back every file it rewrote."""
    entries = load_history()
    entries.append({"command": command, "note": note, "at": time.time(),
                    "files": {rel: {"before": before[rel], "after": after[rel]}
                              for rel in before}})
    save_history(entries[-HISTORY_DEPTH:])


def _print_history_entry(index, entry):
    when = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(entry["at"]))
    print("")
    print("  %s   %s   %s" % (
        colors.entry_badge(index),
        colors.dim(when),
        colors.bold(colors.green(entry["command"])),
    ))
    print("    Note: %s" % colors.yellow(entry["note"]))
    for rel in sorted(entry["files"]):
        record = entry["files"][rel]
        print("      %s   %s" % (colors.cyan(rel), styled_line_summary(record["before"], record["after"])))
    print("")


def list_history(entries, opts=None):
    """Print the recorded refactors newest first, which is the order undo walks them in."""
    if not entries:
        print("refactor: %s in %s" % (colors.dim("no encap or decap has been recorded"), history_file()))
        return 0

    reversed_entries = list(reversed(entries))
    select = getattr(opts, "select", None)
    if select is not None:
        if 1 <= select <= len(reversed_entries):
            _print_history_entry(select, reversed_entries[select - 1])
            return 0
        raise Refusal("entry index %d is out of range - there are %d recorded refactors"
                      % (select, len(reversed_entries)))

    print("")
    print("  %s  ·  %s recorded" % (
        colors.style("REFACTOR HISTORY", colors.BOLD, colors.BRIGHT_CYAN),
        colors.bold(str(len(entries))),
    ))
    print("")

    for depth, entry in enumerate(reversed_entries, 1):
        when = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(entry["at"]))
        cmd_str = colors.bold(colors.green(entry["command"]))
        note_str = colors.yellow(entry["note"])
        print("    %s   %s   %s - %s"
              % (colors.entry_badge(depth), colors.dim(when), cmd_str, note_str))
        for rel in sorted(entry["files"]):
            record = entry["files"][rel]
            print("         %s   %s" % (colors.cyan(rel), styled_line_summary(record["before"], record["after"])))

    print("")
    is_interactive = (sys.stdin.isatty() and sys.stdout.isatty() and
                      getattr(opts, "interactive", False))
    if is_interactive and len(reversed_entries) > 1:
        choice = colors.prompt_selection(len(reversed_entries), "history entry", default_all=False)
        while choice is not None and isinstance(choice, int):
            _print_history_entry(choice, reversed_entries[choice - 1])
            choice = colors.prompt_selection(len(reversed_entries), "history entry", default_all=False)

    return 0


def unchanged_since(entry):
    """The first recorded file no longer holding what the refactor left, or None when all do."""
    for rel in sorted(entry["files"]):
        if not os.path.exists(os.path.join(ROOT, rel)):
            return rel
        if read(rel) != entry["files"][rel]["after"]:
            return rel
    return None


def restore_recorded(entry, side):
    """Write one recorded side of every file the refactor touched, stamped now so it recompiles."""
    for rel, record in entry["files"].items():
        write(rel, record[side])
        os.utime(os.path.join(ROOT, rel), None)


def cmd_undo(opts, verify_fn):
    """Put back the most recent refactor, once nothing else has touched what it wrote."""
    entries = load_history()
    if opts.show_list or getattr(opts, "select", None) is not None:
        return list_history(entries, opts=opts)
    if not entries:
        print("refactor: nothing to undo - no encap or decap has been recorded in %s"
              % history_file(), file=sys.stderr)
        return 2

    entry = entries[-1]
    when = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(entry["at"]))
    paths = sorted(entry["files"])
    moved = unchanged_since(entry)
    if moved is not None:
        print("refactor: refused - %s has changed since %s, so undoing it would discard "
              "those edits" % (moved, entry["note"]), file=sys.stderr)
        return 2

    if opts.dry_run:
        print("refactor: would undo %s of %s - %s" % (entry["command"], when, entry["note"]))
        for rel in paths:
            record = entry["files"][rel]
            print("  would restore %s  %s" % (rel, line_summary(record["after"],
                                                                record["before"])))
        return 0

    restore_recorded(entry, "before")
    ok, detail = verify_fn(paths, not opts.no_build)
    if not ok:
        restore_recorded(entry, "after")
        print("refactor: undoing %s left a tree that will not build - the refactor has been "
              "put back" % entry["note"], file=sys.stderr)
        print(detail, file=sys.stderr)
        return 1

    save_history(entries[:-1])
    print("refactor: undid %s of %s - %s" % (entry["command"], when, entry["note"]))
    for rel in paths:
        record = entry["files"][rel]
        print("  restored %s  %s" % (rel, line_summary(record["after"], record["before"])))
    print("refactor: %s" % detail)
    return 0
