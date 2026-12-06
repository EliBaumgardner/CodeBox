"""What the current turn has changed under Source/, read against the snapshot the TreeJev flow's
prompt step takes through turn-scope.sh when each prompt arrives, so a turn's own edits can be counted and
diffed apart from whatever was already uncommitted before it began."""

import os
import re
import subprocess
import time

from ..workspace import ROOT, SESSION_VARIABLES, Refusal, current_session, gate


def session_id(given=None):
    """The session whose snapshot to read: the one named, else the one this command runs in."""
    if given:
        return given
    found = current_session()
    if not found:
        raise Refusal("no session to read a turn snapshot for - %s are unset outside an agent "
                      "session, so name one with --session" % " and ".join(SESSION_VARIABLES))
    return found


def turn_scope(mode, session, unified=None):
    """The output of turn-scope.sh in one of its modes, for one session."""
    env = dict(os.environ)
    if unified is not None:
        env["unified"] = str(unified)
    script = gate("turn-scope.sh")
    if script is None:
        raise Refusal("this project has no turn-scope.sh among its gates, so there is no turn "
                      "snapshot to read")
    proc = subprocess.run([script, mode, session],
                          cwd=ROOT, capture_output=True, text=True, env=env)
    return proc.stdout


def baseline(session):
    """How the turn is measured: from the snapshot and when it was taken, or from HEAD when this
    session has none."""
    if turn_scope("--captured", session).strip() != "yes":
        return "no snapshot for this session - measured against HEAD"
    taken = int(turn_scope("--taken", session).strip() or "0")
    return "since the prompt arrived at %s" % time.strftime("%H:%M:%S", time.localtime(taken))


def added_lines(session):
    """{(file, line)} of every line the turn added or rewrote."""
    found = set()
    for row in turn_scope("--added", session).split("\n"):
        rel, _, line = row.rpartition(":")
        if rel and line.isdigit():
            found.add((rel, int(line)))
    return found


def turn_added_lines():
    """{(file, line)} added this turn when a session is known, else every line added vs HEAD -
    turn-scope.sh measures against HEAD for a session that has no snapshot."""
    return added_lines(current_session() or "none")


def line_counts(diff):
    """[(file, added, removed)] from a unified diff, in the order the diff names the files."""
    counts = []
    in_header = False
    old_name = None
    for row in diff.split("\n"):
        if row.startswith("diff --git "):
            in_header = True
            old_name = None
            continue
        if in_header:
            if row.startswith("--- "):
                old_name = re.sub(r"^a/", "", row[4:])
            elif row.startswith("+++ "):
                name = re.sub(r"^b/", "", row[4:])
                if name == "/dev/null":
                    name = old_name
                counts.append([name, 0, 0])
            elif row.startswith("@@"):
                in_header = False
            continue
        if not counts or row.startswith("@@"):
            continue
        if row.startswith("+"):
            counts[-1][1] += 1
        elif row.startswith("-"):
            counts[-1][2] += 1
    return [tuple(one) for one in counts if one[1] or one[2]]


def cmd_turn(opts):
    """Print the turn's lines added and removed per file with a total, or the turn's diff."""
    session = session_id(opts.session)
    diff = turn_scope("--diff", session)
    if opts.diff:
        print(diff, end="")
        return 0
    counts = line_counts(diff)
    print("turn  %s" % baseline(session))
    if not counts:
        print("  no Source/ lines changed")
        return 0
    width = max(len(name) for name, _, _ in counts)
    for name, added, removed in counts:
        print("  %-*s  +%-4d -%d" % (width, name, added, removed))
    print("  %-*s  +%-4d -%d" % (width, "total", sum(one[1] for one in counts),
                                  sum(one[2] for one in counts)))
    return 0
