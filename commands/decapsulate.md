---
description: Dissolve the selected function into its call sites
argument-hint: [Class::function]
allowed-tools: Bash(refactor.decap:*), Read, Grep
---

Dissolve a function into its call sites.

If `$ARGUMENTS` names a function, qualify it as `Class::function` and pass it:

    refactor.decap <Class::function>

An overloaded function needs the one to dissolve named by a line inside its definition; the refusal lists the `--at` for each overload, and `refactor.smell` prints it with the finding:

    refactor.decap <Class::function> --at <file>:<line>

Otherwise run it bare and let it read the editor selection:

    refactor.decap

`refactor.decap` resolves the selection itself, so do not work the name out first and do not pass a range. A `Class::name` on the selected line wins; failing that, a selected name — with or without its `()`, and whether it is the definition's signature or a call site — is looked up under `Source/`; a selection spanning several lines resolves to the function enclosing them. It prints what it resolved before touching anything:

    refactor: editor selection names ArrowAnimation::snapSettled

Read that line back to the user. If it names a different function than the one they meant, the selection was stale — say so and stop rather than re-running.

The report names each rewritten file with the lines added, the lines removed and where they now sit - read that back too, and say that `refactor.undo` puts the whole thing back if the result is not what was wanted.

If the script refuses, report the blocker verbatim and stop. A refusal is a decision for the user, not an obstacle to route around: never rewrite the call sites by hand, and never fall back to Edit or Write. A selected name defined in more than one class, an overload with no `--at`, an overload whose call sites clangd cannot resolve, a selected name that is not a function, virtual functions, and arguments that would be evaluated twice are all refusals by design.
