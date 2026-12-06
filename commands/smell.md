---
description: Report the wrappers, the accessors and the raw pointers clang can see in the AST
argument-hint: [wrappers|accessors|pointers] [path|file|class|all] [owning|fields|every]
allowed-tools: Bash(refactor.smell:*), Read
---

Report what needs a real AST to see: a function whose body is a single forwarding call, a public method that only hands out a non-public field, and raw pointers. Pass `$ARGUMENTS` through as it stands:

    refactor.smell $ARGUMENTS

    refactor.smell                             every rule, the file open in the editor
    refactor.smell wrappers all                one rule, every translation unit
    refactor.smell accessors Source/UI         one subtree
    refactor.smell ArrowWindow.h               one file, found by its name under Source/
    refactor.smell ArrowWindow                 one class, header and .cpp together
    refactor.smell pointers Source/UI fields   owning pointers plus raw-pointer members

The words are order-free. `wrappers`, `accessors` and `pointers` pick a rule. `owning` (the default), `fields` or `every` sets how far `pointers` reaches: `owning` is `new`/`delete`/`malloc`/`free` not handed straight to an owner, plus raw-pointer parameters the body hands to an owner or frees; `fields` adds raw-pointer members; `every` adds raw-pointer parameters, returns and locals. Anything else scopes: a path, a bare file name, a class name, or `all`. With no scope word it reads the file open in the editor.

`--select <N>` (`-s`) prints only finding N. `--interactive` (`-i`) prompts in a terminal to inspect a finding; without it the command never waits for input. `--porcelain` prints the tab-separated rows `design-rules.sh` parses.

Read the findings back in full, keeping the sections and the counts. Each wrapper carries the `refactor.decap` that would dissolve it - with `--at <file>:<line>` when the function is overloaded - and each accessor names the member to move into public scope. **Do not run those commands or make those edits** unless the user asks. A wrapper declared as its class's core purpose in `core_purpose_api` under `[gates]` in `.claude/refactor.toml` is still listed, marked `declared core purpose (core_purpose_api) - kept` instead of a decap: report it with that mark. Adding an entry to that list is the user's decision, never yours - ask.

If the script refuses, report the blocker verbatim and stop; every refusal names what to do. `no editor file has reached the watcher yet` means the user clicks in the file they want and runs it again. Do not fall back to grepping for short functions by hand - a line count is exactly the guess this command exists to replace.
