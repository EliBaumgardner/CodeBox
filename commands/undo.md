---
description: Put back the files of the last refactor.encap or refactor.decap
argument-hint: [--list]
allowed-tools: Bash(refactor.undo:*), Read
---

Put back the most recent `refactor.encap` or `refactor.decap`.

If `$ARGUMENTS` asks to see what is there rather than to undo anything, run:

    refactor.undo --list
    refactor.undo --list --select 1     inspect a specific undo entry's detailed diff

`refactor.undo --list` presents a color-coded history list with change stats (`+X -Y lines`); with `--interactive` (or `-i`) in a terminal it then prompts to inspect a specific entry. Pass `--select <N>` (or `select <N>`) to view the complete file-by-file diff for that action.

Otherwise run it bare:

    refactor.undo

`refactor.undo` finds the refactor itself — there is no target to work out and none to pass. It walks the project's stack in `.claude/refactor-history.json` (the `history` setting), newest first, so running it again goes back a further step. It prints what it is undoing before anything else:

    refactor: undid encap of 2026-09-20 13:25:41 - encapsulated ArrowAnimation::snapSettled (0 parameter(s), returns bool)
      restored Source/UI/Node/ArrowAnimation.cpp  +2 -1  lines 26-27
      restored Source/UI/Node/ArrowAnimation.h  +0 -1  line 31

Read that back to the user in full — the command, the time it ran, and the lines each file got back. If it names a different refactor than the one they meant, say so and stop rather than running it again to go further back.

Undoing builds the project's `build_target` like the other two. If the build fails the refactor is put back, and the tree is left as it was.

If the script refuses, report the blocker verbatim and stop. A refusal is a decision for the user, not an obstacle to route around: never restore the files by hand, and never fall back to Edit or Write. "nothing to undo" and "<file> has changed since <refactor>" are both refusals by design — the second means the file was edited after the refactor, so undoing it would throw those edits away. Say which file, and let the user decide.
