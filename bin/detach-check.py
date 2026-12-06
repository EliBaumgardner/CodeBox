#!/usr/bin/env python3
"""Deny a Bash command that detaches a worker runner - run-analyst.sh, agy-run or delegate-step.sh -
with a trailing &, so the runner itself is the background command and the harness's notice of its
exit arrives when the run ends rather than at launch.

Run as a pre-tool check: the hook payload arrives on standard input. It prints a PreToolUse deny,
or nothing."""

import json
import re
import sys

RUNNER = re.compile(r"(?:^|[\s/\"'=])(run-analyst\.sh|agy-run|delegate-step\.sh)(?=$|[\s\"';&|)])")
QUOTED = re.compile(r"""'[^']*'|"(?:\\.|[^"\\])*\"""")
HEREDOC = re.compile(r"""<<-?\s*['"]?(\w+)['"]?[^\n]*\n.*?\n\s*\1\s*(?=\n|$)""", re.S)
REDIRECT = re.compile(r"\d*[<>]&\d*-?|&>>?")
SEPARATOR = re.compile(r"&&|\|\||[;\n|]|&")

REASON = """This command starts %s and detaches it with &. The Bash call then exits at once, so \
its completion notice fires at launch and says nothing about the run, and the run's end goes \
unnoticed. Make the runner itself the background command: drop the trailing & (and any echo \
after it) and pass run_in_background: true, so the notice arrives when the run finishes. Keep \
setup such as mkdir in a separate call or before it with &&."""


def blanked(command):
    """The command with heredoc bodies and quoted text replaced by spaces, offsets kept, so an &
    inside a question or a script body is not read as the background operator."""
    for pattern in (HEREDOC, QUOTED):
        command = pattern.sub(lambda match: " " * len(match.group(0)), command)
    return REDIRECT.sub(lambda match: " " * len(match.group(0)), command)


def detached_runner(command):
    """The runner a segment of the command starts and then detaches with a lone &, or None."""
    view = blanked(command)
    start = 0
    for separator in SEPARATOR.finditer(view):
        segment = command[start:separator.start()]
        if separator.group(0) == "&":
            found = RUNNER.search(segment)
            if found is not None:
                return found.group(1)
        start = separator.end()
    return None


def main():
    payload = json.load(sys.stdin)
    if payload.get("tool_name") != "Bash":
        return 0
    runner = detached_runner(payload.get("tool_input", {}).get("command", ""))
    if runner is None:
        return 0
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": "PreToolUse",
        "permissionDecision": "deny",
        "permissionDecisionReason": REASON % runner}}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
