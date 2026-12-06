---
description: Lift the selected text in the editor into its own function
argument-hint: <new function name>
allowed-tools: Bash(refactor.encap:*), Read
---

Lift the text currently selected in the editor into a new function named `$ARGUMENTS`.

Resolve the range from the IDE selection: take its file, its start line and column and its end line and column, and make the path relative to the repo root. Columns are 1-based and both ends are inclusive, so the end column is the column of the last selected character. Pass the selection as it stands — `refactor.encap` takes a character span, and rounding it outward to whole lines would lift more than was selected.

The script reads the shape of the selection rather than being told. A balanced selection ending on a `;` or a `}` is lifted as statements and rounded out to whole lines for you. Anything else is lifted as an expression: the new function returns the expression's value and the call replaces the selected text where it stands, inside whatever `if`, argument list or initialiser it sat in. A part of a line, a condition without its `if`, and one operand of a larger expression are all ordinary selections, not mistakes to correct.

A selection that jumps out of itself is lifted, not refused. The script asks the compiler what each `break`, `continue` and `return` in the range binds to, and where the jump leaves the range the new function returns a signal the call site acts on: `bool` for one kind of valueless jump, a generated `enum class <Name>Exit` for several, `std::optional<T>` for a `return` carrying a value. Read the reported return type back, because it tells the user which encoding the range got.

Some refusals are worth answering rather than relaying:

- "the range does not close the braces it opens" — a statement selection that stops on the last statement of a loop rather than on the loop's closing brace. Read the file around the selection and extend the end to the matching brace.
- "the range both returns a value and jumps without one" or "stays live after the range and the range also jumps out of it" — the return can carry one thing out. Read the lines the refusal names and offer a narrower selection; do not pick one yourself.
- "cannot name the type of the expression - re-run with --type <T>" — the script infers `bool` for a top-level comparison or logical operator and reads the declared type of a bare local, and names nothing else. Ask which type is wanted and re-run with `--type`; do not guess it.

Print the resolved invocation before running it, so a stale or mismatched selection is visible rather than silent:

    encapsulating Source/UI/Node/ArrowAnimation.cpp:26:9-27:55 as snapSettled

Then run it:

    refactor.encap <path>:<line>:<column>-<line>:<column> $ARGUMENTS

If the report says repeats of the same code were replaced elsewhere, read that back to the user with the count and the files - it means the class had the code more than once and every copy now calls the new function. Do not go looking for further copies by hand.

If no name was given in `$ARGUMENTS`, ask for one — do not invent it.

The report names each rewritten file with the lines added, the lines removed and where they now sit - read that back too, and say that `refactor.undo` puts the whole thing back if the result is not what was wanted.

If the script refuses for any other reason, report the blocker verbatim and stop. A refusal is a decision for the user, not an obstacle to route around: never perform the edit by hand, and never fall back to Edit or Write. When the blocker is a non-public member, name the member and which class would have to expose it, and wait.
