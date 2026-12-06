---
description: Rename every variable the retyped selection respells
argument-hint: '<the selection written out again with the new names>'
allowed-tools: Bash(refactor.replace:*), Read
---

Rename the variables in the editor selection by handing back the same code with different names in it.

`$ARGUMENTS` is the selection written out again. Pass it exactly as given, in single quotes, and run the command bare so it reads the selection itself:

    refactor.replace '<the new text>'

Do not resolve the range first and do not pass one. `refactor.replace` takes the IDE selection the same way `refactor.encap` does, and prints what it read before touching anything:

    refactor: editor selection Source/Script/ScriptLexer.cpp:43:5-43:37  while (position < source.size()) {

Read that line back. If it is not the text the user retyped, the selection was stale — say so and stop rather than re-running.

The replacement must be the selected code with names changed and nothing else. `refactor.replace` compares the two token by token: names that differ are renamed, and any other difference — an operator, a literal, a string, a token more or fewer — is a refusal, because only a name has a symbol behind it. Several names can change at once, and each is renamed on its own.

What it renames is the *variable*, not the spelling. clangd answers for the symbol under the name, so `position` in one function and `position` in another are two different renames, and a `text` that is a member of something else is left alone. The rename reaches wherever that symbol is read, header and declaration included, not only the selected line.

Do not narrow, widen or re-indent what the user retyped, and do not "fix" it on the way through. Whitespace is ignored, so their indentation does not matter, but a name they left as it was is a name they meant to leave.

Two refusals are worth answering rather than relaying:

- "the selection spells one name over two symbols" — the selected range crosses two functions that each have a variable of that name. Say which line the second one is on, and ask which of the two was meant; a selection inside one function renames only that one.
- "the replacement reads as N token(s) and the selection as M" — the retyped text is not the same code. Show both and ask, rather than guessing which token was meant to go.

A refusal that comes back in clangd's own words — a name that would conflict with something already in scope, a name that is a keyword, a position with no symbol on it — is the compiler's answer, not an obstacle. Report it verbatim and stop.

The report names each rewritten file with the lines added, the lines removed and where they now sit — read that back, and say that `refactor.undo` puts the whole thing back. The changed lines are reformatted, so a renamed member may re-align with its neighbours; that is the file matching `.clang-format`, not an edit of its own.

If the script refuses for any other reason, report the blocker verbatim and stop. Never rename by hand, never fall back to Edit or Write, and never fall back to `sed` or a search-and-replace — the whole point of the command is that a name is renamed where it is that variable and nowhere else.
