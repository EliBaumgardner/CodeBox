# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository. The repository is one plugin, `codebox`: the research pipeline (`skills/`, `analyst/`, `bin/research-init`, `lib/project.sh`, described in `README.md`) and the refactoring suite with its gates, which this file describes.

## Installation & Setup

```bash
# Editable install: live execution from the working tree
pip install -e ~/Documents/GitHub/CodeBox

# Claude Code plugin registration
claude plugin marketplace add ~/Documents/GitHub/CodeBox
claude plugin install codebox@codebox

# Update plugin cache after modifying commands or skills
claude plugin update codebox@codebox

# Verify installed commands
refactor.help

# Set a project up: .claude/refactor.toml from its source tree and CMake build
refactor.init --gates
```

Requires Python 3.11+, Homebrew LLVM (`clang-query`, `clangd`, `clang-tidy`, `libclang`), and `tree-sitter` with `tree_sitter_cpp`. The install is editable, so Python changes in `refactor/` are live in every project the moment they are saved.

## Refactoring Commands

`refactor.encap`, `refactor.decap`, `refactor.replace`, `refactor.rewrite`, `refactor.const_exper`, `refactor.order`, `refactor.undo`, `refactor.smell`, `refactor.tidy`, `refactor.find`, `refactor.edit`, `refactor.refs`, `refactor.callers`, `refactor.show`, `refactor.turn`, `refactor.units`, `refactor.grouping` and `refactor.help` are the refactoring suite. It serves any C++ project equipped with a `compile_commands.json` in its build tree, configured by that project's `.claude/refactor.toml` or `.refactor.toml`:

```toml
sources      = "Source"                    # the tree read, scanned and renamed in
edit_roots   = ["Source", "Tests"]         # the trees rewrite and signature edits may touch
build_dir    = "cmake-build-debug"         # where every edit is verified
build_trees  = ["cmake-build-debug", "cmake-build-release"]   # where compile_commands.json is looked for
build_target = "MyApp"                     # empty skips the build
gates_dir    = ""                          # empty: the gates in this repository's bin/; else a directory
history      = ""                          # empty: ~/.cache/refactor-tools/<project>/history.json, outside the repo

[test_targets]
Tests = ["MyApp_Tests"]                    # also built when a file under Tests/ is rewritten
```

Every command carries the `refactor.` prefix so none shadows a system command on `PATH`. Lifting a selection into its own function, dissolving a function into its call sites, renaming a variable, structural replacement, and reverting edits are performed by these commands, never by hand.

### Reaching for them

```bash
refactor.smell Source/Audio                                    # wrappers, accessors and owning raw pointers, AST-accurate
refactor.smell pointers Source/Audio every                     # raw pointers: owning | fields | every
refactor.find function 'numlines > 80' Source/Audio           # query AST by condition (quote condition)
refactor.find repeating 'numlines > 3' Source/Audio           # identical token runs
refactor.find repeating shape 'numlines > 3' Source/Audio     # identical AST structure, any names
refactor.find together 'count >= 2' Source/Audio              # members written as one unit, declared apart
refactor.encap Source/Audio/Foo.cpp:112:9-113:55 helperName   # character-span function extraction
refactor.decap Foo::bar                                        # inlines function; deletes if uncalled
refactor.replace 'while (point < text.size()) {'              # renames variables via clangd symbols
refactor.rewrite '($T) $X' 'static_cast<$T>($X)' Source Tests  # structural AST search and replace
refactor.constexpr Source/Audio/TraversalLogic.h               # auto-converts valid candidates to constexpr
refactor.order Source/UI/Bars/Titlebar.cpp                     # definitions in header declaration order
refactor.order all --check                                     # report what is out of header order
refactor.units 'CustomLookAndFeel::get' Source                 # one JSON unit per match, for treejev run --units-file
refactor.grouping Source/UI/Bars/BottomBar.cpp:77-129          # one JSON unit per statement-grouping fact, for the statement_grouping tree
refactor.grouping --brief Source/Audio                          # one line per fact, for reading by hand; never read the JSON
refactor.grouping --batch Source/Audio | refactor.edit - --build  # fixes double blanks, mixed families, movable late locals
refactor.undo                                                 # reverts the most recent refactor
refactor.undo --list                                          # inspects history stack with line stats
```

## Architecture & Responsibilities

`refactor/refactor.py` is the dispatcher and `refactor/cli.py` defines the console script entry points. Beside the dispatcher sit `workspace.py`, which resolves project settings (`refactor.toml` with `refactor.local.toml` over it), build directories, gate scripts, and raises typed `Refusal`s, `init_project.py`, which writes a new project's `refactor.toml` for `refactor.init`, and `ide_selection.py`, which reads the editor cursor and selection coordinates.

The package is strictly divided across three packages by operational role:

### `refactor/reading/` — Querying C++ without mutation
- `cxx_text.py`: Reads C++ source files as text, handling line spans, indentation, and column slicing.
- `cxx_scan.py`: Uses `cxx-scan.awk` for fast declaration, class, and member boundary scanning across source trees.
- `cxx_ast.py`: Direct `libclang` integration; resolves semantic types, symbol declarations, and determines what jump statements (`break`, `continue`, `return`) bind to within a range.
- `tree_shapes.py`: Initializes tree-sitter C++ parser; builds AST representations and normalizes subtree shapes for structural comparison.
- `index.py`: Manages the background `clangd` LSP session; drives semantic symbol lookups, cross-references, and compiler-backed renames.

### `refactor/editing/` — Transforming code with verification and history
- `encapsulate.py`: Lifts statements or expressions into new functions. Infers parameters, deduces return types (including `bool`, `enum class Exit`, or `std::optional<T>`), and replaces matching repeats class-wide.
- `decapsulate.py`: Dissolves function bodies into their call sites across the project, adjusting parameter substitution, receiver prefixes, and precedence brackets. Deletes functions with zero call sites.
- `replace.py`: Compares the retyped selection against the original code token-by-token and renames the underlying symbols through clangd.
- `order.py`: Orders each class's definitions by its header's declaration order (the header is the source of truth and is never rewritten), and places file-local helpers above their first users. Moves text only; `--check` reports.
- `rewrite.py`: Structural search-and-replace using tree-sitter patterns (`$NAME`, `$$$NAME`) and replacement templates, narrowed by `--where` token, kind, or libclang type rules.
- `constexpr.py` / `const_exper.py`: Scans translation units and safely applies `constexpr` to constants, defaulted/member-init constructors, comparison operators, and pure functions.
- `batch_edit.py`: Multi-file transactional edit coordinator; rolls back changes if formatting or gate checks fail.
- `signature.py`: Adjusts method signatures and parameter orders across declarations and definitions.
- `align.py`: Formats and aligns C++ tokens and columns.
- `grouping_fix.py`: Builds the `refactor.edit` batch `refactor.grouping --batch` prints, fixing the grouping facts that need no judgement - double blank lines, mixed type families split in place, late locals moved up when no data, call, dereference or guard ties them down. `refactor.edit --build` applies it, so the build and the undo history are its.
- `cxx_format.py`: Formats rewritten line ranges using `clang-format` without perturbing surrounding code.

### `refactor/reporting/` — Analysis and reporting without side-effects
- `find.py`: Evaluates AST queries (`function 'numlines > 10'`) and scans for exact or structural (`shape`) repeating code across files.
- `smell.py`: Uses `clang-query` to detect design-rule violations: forwarding wrapper functions, public accessors exposing internal fields, and raw pointers at a chosen level (`owning`, `fields`, `every`).
- `tidy.py`: Runs `clang-tidy` checks against compilation databases and presents filtered diagnostics.
- `lookup.py`: Finds symbol definitions, declarations, and usages.
- `turn.py`: Refactoring turn and session tracker.
- `oracle.py`: Clang-assisted diagnostic evaluator for selected ranges.
- `repeat_check.py`: Pre-commit duplication checker for newly added functions.
- `colors.py`: ANSI color formatting and diff highlighting for terminal outputs.

## Data Flow & Lifecycle

1. **Resolution:** The CLI command discovers the enclosing project's root and `.claude/refactor.toml`. Target paths and IDE selections are mapped to relative repo paths and 1-based character ranges.
2. **Analysis:** The AST is inspected via libclang, tree-sitter, or `clang-query`. Any violation of structural rules (such as unclosed braces or ambigious return jumps) raises a `Refusal`.
3. **Transformation:** The code is rewritten in memory, respecting operator precedence and indentation.
4. **Formatting:** Modified line spans are passed through `clang-format` via `cxx_format.py`.
5. **Compiler Verification:** The project's `build_target` is compiled (e.g. via Ninja or CMake). If compilation fails, files are rolled back immediately.
6. **Gate Scripts:** The gates in `bin/` (or in `gates_dir` when the project sets one), `design-rules.sh` and `readability.sh`, run against the modified files. They do nothing in a project whose `refactor.toml` has no `[gates]` table.
7. **History Logging:** The transaction, changed file paths, and diff ranges are saved to the project's stack in `~/.cache/refactor-tools/` (or the `history` setting) for rollback via `refactor.undo`.

## Gates, Hooks and the Deep Pass

The plugin also carries the gates: `bin/` holds the scripts, `lib/gates.sh` reads their settings from the `[gates]` table of the project's `refactor.toml` through `workspace.py`, `rules/` holds *How to Systematically Solve Problems* and the Key Design Rules that `session-rules.sh` injects, and `hooks/hooks.json` wires them to SessionStart, UserPromptSubmit, PreToolUse, PostToolUse and Stop. A project without a `[gates]` table gets none of them; only `turn-scope.sh` runs regardless, because `refactor.turn` reads it. Within a session whose project has gates, they follow the turn into any other repository it edits: `turn-scope.sh --record` keeps each file the turn touches, `each-repo.sh` runs a gate once per touched repository, and a repository without its own `[gates]` table inherits the session project's. `REFACTORING.md` lists every script and every `[gates]` key.

The hooks run the plugin's cached copy, so after changing anything under `bin/`, `lib/`, `rules/` or `hooks/`, bump `version` in `.claude-plugin/plugin.json` and run `claude plugin update codebox@codebox`. The Python package is an editable install and needs no update.

## How to Systematically Solve Problems
**These are negotiable principles for solving problems in the project but generally should always be adhered to**

- Verify that you have fully applied of these principles after applying them
- Carefully analyze the entire API the code affects
- Closely observe the structure of the API the code affects
- Understand the data flow of the relevant API section
- Verify that the relevant code follows all rules in the Key Design Rules section
- Verify that the relevant code does not change behavior unexpectedly, or introduce new bugs
- Analyze the broader API the smaller section of the API affects (a class is composed in another class, both should be understood)
- Closely observe the general design of the broader API and verify the relevant code follows it fully
- Reapply the same principles from the second step to the broader API and repeat

## Key Design Rules

**THESE RULES ARE NON-NEGOTIABLE**

- This project uses **no code comments**. Express intent through naming. The one exception is a single `/* ... */` documentation block at the top of a header, after the includes and before the first declaration, which every header carries; `design-rules.sh` exempts the first such block in each `.h` and flags every other comment.
- Never write functions that are 1-2 lines; **do not write wrapper functions**. A function whose body is a single forwarding call is a wrapper however many callers it has. Caller count is a floor, not a warrant, and avoiding duplication is not by itself a reason to extract.
- A small function is permitted when it **is** the class's or module's core purpose.
- Never keep a class or module that is too small to name what it owns. Dissolve single-function shells or empty forwarding classes into their call sites.
- Never use ternary operators. Use explicit `if` / `else` blocks.
- Always avoid encapsulation on very small segments of code which repeat.
- Make sure code fits the class's intended purpose, and sticks to a single area of concern.
- **Architectural boundary separation:** Modules in `reading/` must never modify files. Modules in `reporting/` only display findings and never perform edits. Modules in `editing/` must verify changes through compiler builds and record undo history.
- **Never perform refactorings by hand.** If a `refactor.*` command raises a `Refusal` or encounters a compiler diagnostic, report the refusal verbatim and stop. Do not bypass the tools using manual text edits or file writers.
- Preserve atomic rollback semantics: every edit must integrate with `refactor.undo` and its history stack.
- If you are about to flag a rule deviation in your report, **stop and ask instead**.
