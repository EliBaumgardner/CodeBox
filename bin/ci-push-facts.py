#!/usr/bin/env python3
"""Measure what a `git push` sent, for the ci_wait tree, and record each push for ci-status.sh.

Reads a PostToolUse hook payload on stdin. For every `git push` in the Bash command it finds the
repository (the last `cd` before the push, else the hook's cwd), the remote and the commit pushed,
and the files those commits changed. It appends one row per push to ~/.cache/codebox/pushes.tsv,
which ci-status.sh reads at the next prompt, and prints the tree's state as one JSON object:
the owner's latest prompt and recent requests, the pushed paths, and ciOnly with the reasons a
change reaches what only CI tests (another system, a sanitizer, plugin validation, the build).
"""

import json
import os
import re
import shlex
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from codebox_core.cxx_files import all_suffixes

PUSHES = Path(os.environ.get("CODEBOX_PUSHES") or Path.home() / ".cache" / "codebox" / "pushes.tsv")

CI_ONLY_PATHS = [
    (re.compile(r"^\.github/workflows/"), "a CI workflow"),
    (re.compile(r"(^|/)CMakeLists\.txt$|\.cmake$|(^|/)CMakePresets\.json$|(^|/)JuceKit\.json$"), "the build files"),
    (re.compile(r"^External/"), "a submodule"),
    (re.compile(r"^Tools/"), "JuceKit's build tools"),
    (re.compile(r"^Source/Libraries/"), "the library headers every platform builds"),
    (re.compile(r"^Source/(Processor/(Playback|AudioModel|Bridge)|Core/(Traversal|Script))/"), "audio-thread code the sanitizers run"),
]

PLATFORM_CODE = re.compile(r"^[+-].*\b(_WIN32|_MSC_VER|__linux__|__APPLE__|JUCE_(WINDOWS|LINUX|MAC))\b", re.MULTILINE)


def git(directory, *arguments):
    result = subprocess.run(["git", "-C", str(directory), *arguments], capture_output=True, text=True, timeout=20)
    return result.stdout.strip() if result.returncode == 0 else ""


def pushes_in(command, start):
    directory = Path(start)
    found = []
    for segment in re.split(r"&&|\|\||;|\n", command):
        try:
            words = shlex.split(segment)
        except ValueError:
            continue
        if words[:1] == ["cd"] and len(words) > 1:
            target = Path(os.path.expanduser(words[1]))
            directory = target if target.is_absolute() else directory / target
        elif words[:2] == ["git", "push"] and not {"--dry-run", "-n"} & set(words):
            rest = [word for word in words[2:] if not word.startswith("-")]
            found.append((directory.resolve(), rest[0] if rest else ""))
    return found


def slug_of(directory, remote):
    remote = remote or git(directory, "config", "branch." + git(directory, "rev-parse", "--abbrev-ref", "HEAD") + ".remote") or "origin"
    url = git(directory, "remote", "get-url", remote)
    match = re.search(r"github\.com[:/]([^/]+/[^/]+?)(\.git)?$", url)
    return remote, match.group(1) if match else ""


def pushed_range(directory, remote):
    head = git(directory, "rev-parse", "HEAD")
    branch = git(directory, "rev-parse", "--abbrev-ref", "HEAD")
    for ref in (f"{remote}/main@{{1}}", f"{remote}/{branch}@{{1}}"):
        before = git(directory, "rev-parse", "--verify", "--quiet", ref)
        if before and before != head:
            return before, head
    return head + "~1", head


def recent_requests(transcript):
    if not transcript or not Path(transcript).is_file():
        return []
    requests = []
    for line in Path(transcript).read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        content = entry.get("message", {}).get("content") if entry.get("type") == "user" else None
        if isinstance(content, str) and not content.startswith(("[Image", "<task-notification", "<system-reminder")):
            requests.append(content[-1500:])
    return requests[-4:]


def main():
    payload = json.load(sys.stdin)
    command = payload.get("tool_input", {}).get("command", "")
    pushes = pushes_in(command, payload.get("cwd") or os.getcwd())
    paths, reasons, rows = [], [], []
    for directory, remote in pushes:
        remote, slug = slug_of(directory, remote)
        before, head = pushed_range(directory, remote)
        changed = git(directory, "diff", "--name-only", f"{before}..{head}").splitlines()
        paths += [f"{directory.name}/{path}" for path in changed]
        for pattern, reason in CI_ONLY_PATHS:
            if any(pattern.search(path) for path in changed):
                reasons.append(f"{directory.name}: {reason}")
        if PLATFORM_CODE.search(git(directory, "diff", f"{before}..{head}", "--", *["*" + suffix for suffix in all_suffixes({})])):
            reasons.append(f"{directory.name}: code under a platform condition")
        if slug and head:
            rows.append(f"{slug}\t{head}\t{int(time.time())}\tpending\n")
    if rows:
        PUSHES.parent.mkdir(parents=True, exist_ok=True)
        with PUSHES.open("a", encoding="utf-8") as log:
            log.writelines(rows)
    turn_file = os.environ.get("TREEJEV_TURN_FILE", "")
    prompt = ""
    if turn_file and Path(turn_file).is_file():
        prompt = json.loads(Path(turn_file).read_text(encoding="utf-8")).get("prompt", "")[-4000:]
    state = {
        "prompt": prompt,
        "recentRequests": "\n---\n".join(recent_requests(payload.get("transcript_path", ""))),
        "paths": "\n".join(paths[:200]) or "none",
        "ciOnly": ("yes: " + "; ".join(sorted(set(reasons)))) if reasons else "no",
        "pushed": "yes" if pushes else "no",
    }
    print(json.dumps(state))


if __name__ == "__main__":
    main()
