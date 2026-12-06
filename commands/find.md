---
description: List the things of one kind that match a condition
argument-hint: <kind> [shape] <condition> [path|file|class|all]
allowed-tools: Bash(refactor.find:*), Read
---

List everything of one kind in the tree whose fields satisfy a condition. Pass `$ARGUMENTS` through, **with the condition quoted** - `>` and `<` are shell redirects, so an unquoted `numlines > 10` writes the report into a file called `10`:

    refactor.find function 'numlines > 10'                     the file open in the editor
    refactor.find function 'numlines > 80' all                 every .cpp and .h under Source/
    refactor.find function 'n > 10 and int' Source/Audio       one subtree
    refactor.find function 'private and n > 40' Arrow          one class, header and .cpp together
    refactor.find repeating 'numlines > 10' Arrow.cpp          one file, found by its name
    refactor.find repeating shape 'numlines > 12' all          repeats by shape rather than spelling
    refactor.find repeating shape 'numlines > 5' all 1         near matches up to 1 edit away (or --near 1)

**Kinds and fields.** A `function` answers `numlines` (`n`), `returns` and `keywords`. A `repeating` segment answers `numlines`, `count` (copies) and `keywords` - the words the function lifted from it would carry: `public`, `private`, `protected`, `const`, `noexcept`, `static`. `repeating shape` matches subtrees the C++ parser sees as the same shape and adds `distance` (`dist`). A field the kind does not answer is a refusal that lists the real ones.

**Conditions.** Operators are `>`, `>=`, `<`, `<=`, `==`, `=`, `!=` and `has` (for `keywords`); `and` binds tighter than `or`. A type written on its own means `returns == <type>`, matched as the signature spells it, with `_` for a space (`'const_juce::String&'`). A keyword written on its own means `keywords has <keyword>`; for `function` the keywords are the access specifiers, `static`, `virtual`, `explicit`, `constexpr`, `friend`, `inline`, `extern`, `const`, `noexcept`, `override` and `final`. `static` and `virtual` are found in the header that declares a member, since a `.cpp` definition cannot repeat them.

**Scope words** come after the condition, in any order, resolved as `refactor.smell` resolves them: a path, a bare file name, a class name, or `all`. With none, the file open in the editor.

**Flags.** `--select <N>` (`-s`, or inline `select <N>`) prints entry N in full, with its code. `--summary` prints the compact table only. `--all` expands every entry (the default). `--interactive` (`-i`) prompts in a terminal to inspect an entry; without it the command never waits for input. `--diff` keeps only findings touching a line added this turn.

**Reading it back.** A `function` finding is one row: location, name, and a column per field the condition asked about. A `repeating` finding is one block: height, count, every copy tallest first, and the code as the tallest copy spells it. Keep the count, the per-row values and every location rather than flattening them into prose; a block's copies are not all spelt alike under `shape`, so read each `file:first-last` before judging it. A `const` keyword on a segment from a non-`const` function comes with a notice naming what would have to be made `const` first - a reading of the text, not a verdict. Each pattern is reported once, at its largest, so a shorter repeat at a third site can be hidden behind it: read the file around each copy before assuming the list is complete. `no findings` means none.

`refactor.find` reports and changes nothing, and carries no suggested command: a long function or a repeat is a question, and whether to split or lift it is the user's call. Do not follow a finding with `refactor.encap` unless the user asks.

If the script refuses, report the blocker verbatim and stop. Every refusal names what to do. Do not fall back to counting lines by hand with `awk` or `grep` - that is the guess this command exists to replace. The full behaviour, including how segments are trimmed and grouped, is under `## find` in the codebox repository's `REFACTORING.md`.
