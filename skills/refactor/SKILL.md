---
name: refactor
description: Chooses and runs the refactor.* C++ suite (clang, clangd, libclang, tree-sitter) for any structural change or code question - extracting or inlining functions, renaming symbols, structural rewrites, multi-file exact edits, constexpr, definition ordering, and read-only searches for wrappers, accessors, raw pointers, long functions, duplicates, callers and references. Use whenever C++ code is being refactored, searched by structure, or edited at more than one site, or when a refactor needs undoing.
---

# refactor

The `refactor.*` commands make C++ edits that are verified by the compiler and can be undone. Each project configures them in `.claude/refactor.toml` (or `.refactor.toml`), with `refactor.local.toml` merged over it.

- `refactor.help` lists every command, and `refactor.help <command>` prints that command's arguments.
- The long form, covering every refusal and the exact ordering rules, is [REFACTORING.md](../../REFACTORING.md). Read its section for a command before using that command in an unusual way.

## Rules of engagement

1. **The tools do the work.** Extracting a function, inlining one, renaming, multi-site rewrites, `constexpr` sweeps and definition reordering all go through their command, never through `Edit`, `Write`, `sed` or a one-off script. `refactor-gate.sh` denies an `Edit` that moves a body into a new function or deletes a definition that still has callers.
2. **A refusal goes to the user.** Report the refusal word for word and stop. Never make the refused edit some other way. When the blocker is visibility, the refusal names the member, and making that member public is the user's call.
3. **Undo with `refactor.undo`**, not with `git checkout` or by hand. History lives outside the repo, in `~/.cache/refactor-tools/<project>-<hash>/history.json` (or `$XDG_CACHE_HOME`, or the `history` setting), 50 entries deep.
4. **Never guess a name or a type.** Ask the user for a new function's name. When `encap` cannot infer a type, ask, then pass `--type <T>`.

## Choosing a command

Measure before reading files by hand. The read-only commands answer most "where" and "how much" questions in seconds.

| Situation | Command |
|---|---|
| Find wrappers, accessors, owning raw pointers | `refactor.smell <scope>` (`pointers <scope> fields\|every` for more) |
| Long functions | `refactor.find function 'numlines > 80' <scope>` |
| Duplicated code | `refactor.find repeating '<cond>'` **and** `refactor.find repeating shape '<cond>'` |
| Who calls a function | `refactor.callers Owner::name` |
| Everything a function can run, such as the audio thread from `processBlock` | `refactor.reach Owner::name` (`--to Owner::name` for the chain to one) |
| Every use of a symbol | `refactor.refs Owner::name [--use decl\|call\|write\|read]` |
| Read one definition or class | `refactor.show Owner::name` |
| House rules that are stock clang-tidy checks | `refactor.tidy <paths>` (`--fix` to apply) |
| Lines changed this turn | `refactor.turn` |
| Whether header declarations live in the right home (twin constants, a limit away from its value, one-layer users in a shared library, a header in a folder of another kind) | `unit-check.sh declaration_home --homes <folder or header> --whole` (codebox `bin/`; the Stop gate runs it on the turn's own declarations) |
| A wrapper `smell` found | `refactor.decap Owner::name` |
| A function with no callers | `refactor.decap Owner::name` (it deletes the function) |
| Rename a variable, member or function | `refactor.replace '<selection retyped with new names>'` |
| One code shape changed at many sites | `refactor.rewrite '<pattern>' '<template>' <scope> --dry-run`, then without `--dry-run` |
| Exact-text edits across several files, all or none | `refactor.edit` with a `@@@`/`<<<`/`===`/`>>>` batch |
| The same edit at every copy, a pattern with groups, or lines inserted beside an anchor | `refactor.edit` with `<<< all`, `<<< regex` or `<<< after` / `<<< before` |
| Definitions out of header order | `refactor.order <file\|class>` |
| Statement grouping: read the facts / fix the mechanical ones | `refactor.grouping --brief <paths>` / `refactor.grouping --batch <paths> \| refactor.edit - --build` |
| `constexpr` candidates | `refactor.constexpr <scope> --dry-run`, then without it |
| Extract a selection into a function | `refactor.encap <file:range> <name>`, only after the extraction check below |

A scope is a directory, a file, a class name or `all`. With no scope, a command uses the file open in the editor.

### Reading `find repeating`
- **Quote every condition.** An unquoted `>` is a shell redirect.
- **Start low (`numlines > 3`) and read upward.** A high threshold silently hides the shorter half of a finding.
- **Use `count >= 3`** to ask what has been written three times or more.
- **`shape` relaxes spelling, not structure.** Every identifier becomes one token, so `x` and `obj.x` still differ. Two functions that do the same thing with different expressions come back as several short adjacent findings in the same pair of files. Read those sites before reporting the size of a duplicate.

### `rewrite` patterns
- `$X` matches one node and `$$$X` matches a run. Whitespace, line breaks and parentheses are matched by structure.
- `--where` narrows by token, node kind or libclang type, for example `--where 'X type juce::var'` or `--where 'T in int,float'`.
- Always `--dry-run` first and read the listed sites.

## Before extracting a function

When the user directs an extraction - `/encapsulate`, or a range and a name they chose - the choice is already made: run it, report what it did and the build result, and mention any gate hit in one line at most. Do not question whether the function should exist.

When the extraction is your own idea, answer these before running it:

1. **Does the name buy a reader anything?** A body of one or two lines, or a single forwarding call, is a wrapper, and the design rules forbid it **whatever its caller count**. Avoiding duplication is not enough reason on its own.
2. **One caller with fixed arguments** is a comment in parentheses. Leave the code where it is.
3. **Would it shatter the function into a chain of tiny functions?** If so, leave it inline.
4. **If you think a short function is justified because it names a larger process, ask the user first.**

`encap` also replaces identical code elsewhere in the class, and it encodes a `break`/`continue`/`return` leaving the range as a `bool`, an `enum class <Name>Exit` or a `std::optional<T>`. Read which encoding it chose: a `bool` standing for two named outcomes breaks the enum rule.

## After every edit

Copy this checklist and tick it off:

```
- [ ] The command reported a passing build (it restores every file if the build fails)
- [ ] refactor.order <touched file> - a new function sits under its first caller
- [ ] design-rules.sh --file <touched file>
- [ ] readability.sh --file <touched file>
- [ ] Read the diff: names, return type, how many repeats were replaced
- [ ] Report lines added and removed per file (refactor.turn)
```

- If a gate fails, fix the cause with the commands above, then run the gates again.
- If the result isn't what was wanted, run `refactor.undo`. It refuses when a recorded file has changed since the edit.

## Build and dry-run behaviour

- **Builds:** every writing command builds the configured `build_target`, plus the `test_targets` of any tree it touched, and restores all files on failure.
- **Flags:** `--dry-run` reports without writing. `--no-build` skips verification, so use it only when the user asks. `refactor.edit` builds only with `--build`.
- **No hand-written edits:** a Python script, `sed -i`, a redirect or a copy that writes into the guarded folders is denied by the `edit-tools` route check. Every source edit is a `refactor.*` command, an `Edit`, or a `Write` for a new file.
- **`smell`, `find`, `callers`, `refs`, `show` and `turn`** never write anything.
