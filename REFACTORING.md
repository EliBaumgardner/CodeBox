# Refactoring Commands

The commands `refactor.encap`, `refactor.decap`, `refactor.replace`, `refactor.rewrite`,
`refactor.const_exper`, `refactor.order`, `refactor.undo`, `refactor.smell`, `refactor.tidy`,
`refactor.find`, `refactor.edit`, `refactor.refs`, `refactor.callers`, `refactor.reach`, `refactor.show`,
`refactor.turn` and `refactor.help` are the refactoring suite. It lives in the codebox repository
and serves any C++ project: `pip install -e` puts every command on `PATH` as a console script, and
each run works on the project it is started in, found as described under Setup. Every one carries
the `refactor.` prefix so that none of them shadows a command already on `PATH` - `find` above all.
`refactor/refactor.py` is the dispatcher and `refactor/cli.py` the console entry points, and the
package they drive sits in three folders by what a module does. `reading/` answers questions about
the C++ and changes nothing: `cxx_text.py` reads it as text, `cxx_scan.py` finds the declarations
through `cxx-scan.awk`, `cxx_ast.py` asks libclang what a name's type really is and what a jump
inside a range binds to, `tree_shapes.py` hands back the subtrees the parser sees, and `index.py`
holds the clangd session. `editing/` holds the commands that rewrite files - `encapsulate.py`,
`decapsulate.py`, `replace.py`, `rewrite.py`, `constexpr.py`, `order.py`, `batch_edit.py`,
`signature.py` - and `cxx_format.py`, which formats the lines they changed (every command but
`refactor.edit`, `refactor.rewrite`, `refactor.order` and `refactor.replace`, which keep the text
they were given). `reporting/` holds the ones that only look: `find.py`, `smell.py`, `tidy.py`,
`lookup.py`, `turn.py`, and `oracle.py`, clang's second opinion on a range. Beside the dispatcher
sit the two things every command resolves against - `workspace.py`, the project it edits, that
project's settings and the refusal it raises, and `ide_selection.py`, the editor selection.

## Setup

```bash
pip install -e ~/Documents/GitHub/CodeBox          # every refactor.* command, live from the checkout
claude plugin marketplace add ~/Documents/GitHub/CodeBox
claude plugin install codebox@codebox --scope user     # the slash commands and gates, in every project
```

In each project, `refactor.init` (or `/codebox:refactor-init`, which asks about the gates first)
writes `.claude/refactor.toml` from what the project already shows: `sources` and `edit_roots` from
the directories that exist, `build_trees` from every directory holding a `CMakeCache.txt` (debug
first), `build_target` from the targets the top-level CMakeLists declares (a JUCE `_Standalone`,
else the one named after the project, else the first), and `[test_targets]` from the targets CTest
runs. `--gates` adds an empty `[gates]` table. It never overwrites a config, except to add `[gates]`
to one that has none when `--gates` asks, and it adds `.claude/refactor.local.toml` to `.gitignore`.

`refactor.toml` holds the project's decisions and is committed with the code it describes.
`refactor.local.toml` beside it overrides it key by key, tables merged, for one person or one
machine - another `build_dir`, a `gates_dir`, another `[gates.deep]` trigger - and stays out of git.
The undo history is neither: it lives in the user's cache.

The install is editable, so a change to the Python is live in every project the moment it is saved.
The slash commands in `commands/` are copied into Claude Code's plugin cache, so after editing one,
`claude plugin update codebox@codebox` picks it up.

A command works on the nearest directory above the working directory holding `.claude/refactor.toml`
or `.refactor.toml`; failing that, `CLAUDE_PROJECT_DIR`, then the enclosing git repository, then the
working directory. The file holds the project's settings, and every one it leaves out takes its
default:

```toml
sources      = "Source"                    # the tree read, scanned and renamed in
edit_roots   = ["Source", "Tests"]         # the trees rewrite and signature edits may touch
include_roots = []                         # the folders include lines are spelled from; empty: sources alone.
                                           # A project of modules lists each module's include/ and src/, and
                                           # refactor.move rewrites a moved file's includes against them
build_dir    = "cmake-build-debug"         # where every edit is verified
build_trees  = ["cmake-build-debug", "cmake-build-release"]   # where compile_commands.json is looked for
build_target = "MyApp"                     # empty skips the build
gates_dir    = ""                          # empty: the gates in this repository's bin/; else a directory
history      = ""                          # empty: ~/.cache/refactor-tools/<project>/history.json, outside the repo

[test_targets]
Tests = ["MyApp_Tests"]                    # also built when a file under Tests/ is rewritten

[files]                                    # suffixes of the project's own, added to the lists below
headers = []
modules = []
sources = []
```

### File kinds

Every command, gate and check reads any C++ file, whatever its suffix. The lists are in
`codebox_core/cxx_files.py`, the one place every tool takes them from:

| Kind | Suffixes |
|---|---|
| header | `.h` `.hh` `.hpp` `.hxx` `.h++` `.H` `.inl` `.ipp` `.tpp` `.tcc` |
| module unit | `.cppm` `.ixx` `.ccm` `.cxxm` `.c++m` `.mpp` |
| source | `.cpp` `.cc` `.cxx` `.c++` `.C` `.mm` |

A project that names its files otherwise adds the suffix to `headers`, `modules` or `sources` under
`[files]`. Wherever this guide says header it means a file that declares, and wherever it says `.cpp`
a file that implements, and which of the two a file is comes from the file where it says so:

- a header declares, and a source file with no module line implements
- a file whose module line exports the module or names a partition (`export module App;`,
  `export module App:Graph;`, `module App:Detail;`) declares, whatever its suffix
- a file whose module line names the module alone (`module App;`) implements, whatever its suffix
- a module-unit suffix with no module line declares

The file beside another is the one of the other part with the same folder and name: `Graph.cppm` or
`Graph.h` for `Graph.cpp`. `refactor.workspace` answers these for the commands (`is_cxx`, `declares`,
`implements`, `beside`) and `lib/gates.sh` for the gates (`is_cxx_file`, `file_declares`,
`file_implements`, `file_beside`), both from the same lists.

An exported declaration reads as the declaration it exports: the scanners blank the `export`
keyword before they read a line, and the syntax-tree parser, whose grammar predates modules, is
given the file with the keyword blanked (`parseable` in `refactor/reading/cxx_text.py`). The braces
of an export block (`export { ... }`) are blanked with the keyword, so what the block holds stands
at the scope the block stands in.

A module unit is parsed with the flags its own compile-database entry gives it. The entry names the
modules the unit imports in a response file (`@CMakeFiles/...modmap`) whose paths are relative to
the build directory; `compile_flags` in `refactor/reading/cxx_ast.py` reads that file and makes
each path absolute, so the project must have been built once. A header the build compiles to be
imported (`-fmodule-header`) cannot be parsed alone and is read through a unit that imports it.

The gates live in this repository's `bin/`, and a project turns them on by having a `[gates]` table
in its `refactor.toml` - without one every gate exits silently, so the commands work in any project
and the gates only where they were asked for. `gates_dir` points them at a project's own scripts
instead. `bin/` is on the Bash tool's PATH so they also run as bare commands (`design-rules.sh
--all`, `readability.sh --file <path>`). The commands call the same scripts: with `--gates`,
`design-rules.sh --file` and `readability.sh --file` run on each rewritten file after an edit (off
by default, because the Stop gates already check the turn's whole diff once and a per-edit run
repeats that work), `refactor.edit` passes each replacement past `refactor-gate.sh` and reports
`repeat-check.sh`, and `refactor.turn` reads `turn-scope.sh`.

**When the gates run is TreeJev's, not this plugin's.** `hooks/hooks.json` registers only the hooks
no tree decides. Everything that depends on a tree's answer - the turn mode, the design-rule
context, the route checks a tree action owes, the Stop gates and the deep pass - is a step of the
project's TreeJev flow (`treejev/flows/<id>.json`, run by the hook `treejev init claude` installs on
every event). A flow names this plugin in its `plugins` list and calls the scripts as
`"$TREEJEV_PLUGIN_CODEBOX/bin/<script>"`. `treejev doctor` reports a plugin hook that repeats a flow
step.

| Script | Run by | What it does |
|---|---|---|
| `session-rules.sh` | SessionStart hook | injects `rules/systematic.md`, `rules/style.md` and the project's `project_rules` section of its CLAUDE.md |
| `refactor-gate.sh` | PreToolUse hook (`Edit\|Write`) | denies an extract or inline done by hand, naming the `refactor.encap` / `refactor.decap` call that does it |
| `design-rules.sh` | PostToolUse hook; flow steps | the machine-checked Key Design Rules and the project's `[[gates.checks]]`. `--hook post-tool` on each edit, `--hook stop` as a Stop step, and `--turn-context` as a prompt step: the readability reminders on the first `code` or `deep` turn of a session, and when the prompt carries the `[gates.deep]` trigger, the design-rule check on changed files and the behaviour-change audit; never the rules themselves, which the SessionStart hook and CLAUDE.md already load |
| `readability.sh` | PostToolUse hook; flow step | function length, one class per file, member order and access sections, and constructor initializer list layout (through `initializer-lists.py`), on the code the turn added; a header finding in a class the turn changed (an added or deleted line inside it, from `turn-scope.sh --changed`) blocks even when the lines predate the turn, and one in a class the turn did not change is reported without blocking |
| `initializer-lists.py` | `readability.sh` | `[--touched <file>] <files>` reports each initializer list of two or more that is not one initializer per line with its `(` column aligned; `--batch <files>` prints the `refactor.edit` batch that lays them out |
| `source-lines.sh` | flow step | the source tree's line count |
| `systematic-check.sh` | flow step input | `--state <session>` prints the turn's diff, changed functions and their callers as JSON, which the deep pass's change trees read; when the turn touched several repositories it measures each in its own tree and merges them into one state, every part labelled with its repository |
| `turn-tests.sh` | flow check, through `each-repo.sh --turn` | in a repository the turn changed, builds its test programs - the `test_targets` of its `refactor.toml`, else every executable its CTest tests run - and runs `ctest`; prints the last 40 lines and fails when a build or test fails, and skips a repository with no CTest tests in `build_dir` |
| `turn-tokens.sh` | Stop flow step | reads the hook payload's `transcript_path` and reports, as a `systemMessage` to the user, the tokens of every API response since the last prompt, each message id counted once: output (thinking included), new input, cache reads and the context size the next turn starts from; subagents are not counted |
| `unit-check.sh` | flow step | `<tree> <pattern \| --grouping \| --decompose \| --tests \| --homes> [paths \| file:first-last] [--whole]` runs a TreeJev unit tree over the units this turn's added lines reach - `refactor.units --diff` per pattern match, `refactor.grouping --diff` per statement-grouping fact, or `bin/home-units.py --diff` per header declaration the turn wrote or gave a new use, with what makes its home suspect (a same-valued twin, a name carrying a sibling header's subject, users confined to another layer) - blocks with the flagged and uncertain units, and stays silent when the turn touched none; `--whole` judges every unit in the paths and prints the verdicts without blocking, for analysis |
| `edit-tools-check.py` | flow check | denies a Bash command that writes into the folders it is given - or, for a path in another repository, into that repository's `edit_roots` (its guessed source tree and `Tests` when it has no `refactor.toml`) - a Python, Perl, Ruby or Node script, `sed -i`, a redirect or `tee`, a copy or move from outside - and names the `refactor.*` command that does the edit through the gates |
| `turn-scope.sh` | flow steps | `--snapshot <session>` when the prompt arrives, of the project's `sources`; `--record <file> <session>` before an Edit or Write, and from `refactor.*` before each write, keeps a file the first time the turn touches it, in whatever repository it lies; then what the turn changed, against those copies. `--repos` lists every repository the turn touched, `--repo-of <file>` names a file's repository, and `--stats` counts the whole turn across all of them; it works without `[gates]` |
| `each-repo.sh` | hooks; flow steps | `--turn <script> [args]` runs a gate once in every repository the turn touched and merges what they report, each labelled with its repository; `--file <script> [args]` runs it in the repository of the hook's edited file |
| `repeat-check.sh` | flow check, through `each-repo.sh --file` | duplication among newly added functions, in the source tree of the edited file's repository, for `refactor.edit` |

**The gates follow the turn into every repository it edits.** A repository is the nearest directory
holding a `refactor.toml` or a `.git`, so a sibling repository or a submodule is its own.
`each-repo.sh` runs a gate there with `CLAUDE_PROJECT_DIR` set to it and `CODEBOX_SESSION_ROOT` set
to the project the session started in. Paths and the build come from the repository's own
`refactor.toml`; one without a file gets its source tree guessed (`Source`, `src`, or a folder named
after it). A repository with no `[gates]` table of its own inherits the session project's, so its
rules, checks and limits bind there too. Unit trees still run from the session project, where
`treejev/` keeps them.

The Stop gates - `design-rules.sh`, `readability.sh` and `source-lines.sh` - read the turn mode from
the TreeJev turn record (`$TREEJEV_TURN_FILE`, `values.mode`): in `skip`, `light` and `research`
turns they stand down unless the turn changed a file under `sources`. The PostToolUse checks run on
any source edit in every mode, so a misjudged turn is still checked.

The `[gates]` table and every key in it are optional:

```toml
[gates]
core_purpose_api   = ["src/Bridge.h:push"]     # small functions that are their class's purpose
kept_small_classes = ["src/Data.h:Map"]        # small classes kept on purpose
pointer_level      = "owning"                  # how far the raw-pointer gate reaches: owning, fields or every
disabled_rules     = []                        # rule names the design-rule gate skips
unchecked          = ["..."]                   # project items for the "not machine-checked" list
project_rules      = "### Project Design Rules"   # the CLAUDE.md heading injected with the rules
rules_file         = ".claude/CLAUDE.md"       # default: .claude/CLAUDE.md, else CLAUDE.md
procedure_file     = ""                        # a file of procedure for the rules, delivered after them with the general procedure

[gates.deep]
trigger       = "-deep"               # the word design-rules.sh --turn-context names; the flow's override is what turns deep mode on
context_files = 6                     # a deep turn's prompt-time audit checks only this many of the files changed vs HEAD, most recently edited first, so it stays inside the hook's step limit; the Stop gate still checks every file the turn changes

[gates.readability]
max_function_lines = 80               # longest function the readability gate allows
min_extract_lines  = 30               # smallest block it suggests lifting out

[[gates.checks]]                               # project rules checkable by a regular expression
rule           = "Never allocate on the audio thread"
label          = "audio-thread allocation"     # shown in the gate's coverage line
paths          = "src/audio/"                  # optional path prefix
in_functions   = true                          # optional: only lines inside a function
skip_functions = "^(prepare|reserve)"          # optional: functions exempt from the check
pattern        = 'malloc\(|make_unique'        # awk regular expression
```

The first five rewrite code and verify the rewrite by building. The rest only report, and
`refactor.help` lists them all.

## encap

Lifts a selection into its own function.

```bash
refactor.encap Source/Audio/Foo.cpp:112-147 <name>
refactor.encap Source/Audio/Foo.cpp:112:9-113:55 <name>
```

A selection is either whole lines or a character span written `<line>:<column>-<line>:<column>`,
both ends inclusive and columns 1-based.

`refactor.encap` reads the shape of what is selected rather than being told. A balanced selection
ending on a `;` or a `}` is lifted as statements and rounded out to whole lines; anything else is
lifted as an expression, where the new function returns the expression's value and the call replaces
the selected text where it stands, inside whatever `if`, argument list or initialiser it sat in.
Either way it derives the parameters and the return value from the data flow, inherits the enclosing
function's `const`/`noexcept`, and places the declaration in the access section the enclosing
function was declared in. An expression's type is inferred — `bool` for a top-level comparison or
logical operator, the declared type of a bare local — and `--type <T>` names it when inference
cannot. The names of a structured binding (`for (auto& [id, node] : nodes)`) are locals like any
other: each one the selection reads becomes a parameter with the type libclang gives it, and the
lift is refused when libclang cannot be asked, since the text names no type for them.

A selection may jump out of itself. `refactor.encap` asks libclang what each `break`, `continue` and
`return` inside the range binds to rather than reading the keywords, so a `break` belonging to a
loop the range itself opened and closed is moved untouched, while one belonging to the loop the
range sits in is a jump the call site has to make. Where the range jumps out, the new function
carries the jump back as its return value and the call site performs it. One kind of valueless jump
returns `bool`, and the call site wraps the jump in an `if`. Several kinds return a generated `enum
class <Name>Exit { Fell, … }` declared beside the new function, one enumerator per kind, and the
call site tests each. A `return` carrying a value returns `std::optional<T>` over the enclosing
function's own return type, `std::nullopt` standing for falling off the end, and the call site
forwards the value; the include the type needs goes in with the declaration. A range whose jumps
repeat elsewhere is never matched as a repeat, because the call it left behind is a block rather
than one call.

`refactor.encap` also replaces the same code where it repeats anywhere else in the class, including
further down the very function the selection came from, so lifting one of several copies retires all
of them; the report says how many and where. It does this only when a repeat cannot mean anything
different: the new function must take no parameters and return no value out of the range, and the
code must name at least one member of the class. Code built purely from locals, parameters and
literals is never matched, because the same text somewhere else would be a different computation. A
repeat is skipped where one of those members is shadowed by a local, and where the site is a `const`
function that could not call a non-`const` new one. Line breaks, indentation and redundant outer
parentheses do not stop a match, and where a repeat sat inside parentheses that only grouped it —
after a `!`, an `&&`, an `=`, or a second pair inside an `if` — those parentheses go with it, so the
site is left holding the bare call rather than a call wrapped in brackets. Parentheses the syntax
needs, an `if`'s own or a call's argument list, stay.

## decap

Dissolves a function into its call sites.

```bash
refactor.decap Foo::bar
```

`refactor.decap` rewrites every call site, substitutes arguments for parameters, and prefixes the
receiver onto member access when the call site is in another class. It brackets the body it inlines
only where the surrounding expression could otherwise rebind it — after a `!`, as one operand of an
`&&`, as one argument among several — and leaves it bare where the call already filled a bracket
pair of its own or stood as the whole of a `return`, so `if (settled())` comes back as `if (a && b)`
rather than `if ((a && b))`. A function with no call sites is not a refusal: `refactor.decap`
removes its definition and its declaration and says so.

## replace

Renames variables by handing back the selection with different names in it.

```bash
refactor.replace 'while (point < source.size()) {'
refactor.replace Source/Script/ScriptLexer.cpp:43-43 'while (point < text.size()) {'
```

The replacement is the selected code written out again, quoted, and it must be the same code:
`refactor.replace` reads both as tokens and every token that is not a name has to match. A name that
differs is a rename, a literal, an operator or a token count that differs is a refusal, because only
a name has a symbol behind it to rename. Several names can change in one selection and each is
renamed on its own, so retyping `while (position < source.size())` as `while (point < text.size())`
renames two variables in one command. Whitespace is not a token, so the indentation of the
replacement does not matter; a name left as it was is a name left alone, and respelling a name in
one place while leaving it in another is refused rather than half-applied.

What it renames is the variable, not the spelling. Each name's first occurrence in the selection is
handed to clangd's `textDocument/rename`, so the answer is the compiler's: every read of that symbol
is rewritten, its declaration and its header with it, and a name that only looks the same —
`token.text` beside a local `text`, `position` in another function — is left where it stands.
Because one name in a selection must mean one symbol, a selection spanning two functions that each
declare a variable of that name is refused, with the line of the second one named, rather than
renaming one of the two.

A rename changes spellings and nothing else, so `refactor.replace` never runs clang-format over the
lines it touched. Where a respelled name sits in an aligned column, it pads the column again
instead. A column counts as aligned when one character starts a token at the same column on
consecutive lines and one of those lines reaches it across two or more spaces, as with the `(` of a
header's declaration group, the `=` of an assignment block or the names after a padded type. The run
is re-padded so the character shares one column again, keeping the gap its longest line had.

`refactor.replace` rewrites nothing outside `Source/`. A rename whose edits would reach a file
elsewhere — a symbol that is really JUCE's — is refused and names the file.

## rewrite

Structural search and replace: a C++ pattern with placeholders, rewritten through a template
wherever the syntax tree matches.

```bash
refactor.rewrite '($T) $X' 'static_cast<$T>($X)' Source Tests
refactor.rewrite '($T) $X' 'static_cast<$T>($X)' all --where 'T not in juce::PixelARGB*' --dry-run
refactor.rewrite 'static_cast<int>($X)' 'toInt($X)' Source/Graph --where 'X type juce::var'
refactor.rewrite 'call($$$ARGS)' 'invoke(0, $$$ARGS)' Source/Audio
```

`$NAME` matches exactly one node - an expression, a type, a statement - and `$$$NAME` matches a run
of siblings, such as a call's arguments. A name used twice must hold the same tokens both times, so
`$A == $A` finds only self-comparisons, and `$_` matches anything without binding. The pattern is
parsed by tree-sitter as an expression, then as statements, then as class members, then as
declarations, and the first that parses cleanly is the one matched; a pattern that is nothing but
placeholders is refused, since it would match every node.

Matching is by structure, never by text: whitespace, line breaks and precedence are the parser's, so
`(int) a.getProperty(x) - b` binds `$X` to the call alone, and a match inside a `return`, a macro
argument or a member initialiser is found like any other. Matches nest: a placeholder's text is
itself rewritten before it fills the template, so `(float)(double) y` comes back as
`static_cast<float>(static_cast<double>(y))` in one pass, and a replacement that matches its own
pattern is applied once, not forever.

The template keeps precedence as well. A placeholder standing alone between brackets, commas, an
`=`, a `return` or template angle brackets takes its text as it is, and sheds one pair of redundant
parentheses when the template already brackets it, so `(int)(a + b)` becomes `static_cast<int>(a +
b)`. Anywhere else, a placeholder bound to a looser expression than a postfix one is wrapped, so
`$X.size()` over `a + b` gives `(a + b).size()`. An empty `$$$` run takes its separating comma with
it, so `invoke(0, $$$ARGS)` over `call()` gives `invoke(0)`.

`--where` narrows a match by what a placeholder holds, terms joined by `and`, and may be given more
than once: `T in int,float,double` and `T not in bool` compare the tokens, `X kind call_expression`
the tree-sitter node type, and `X type juce::var` the type libclang gives the expression, with
`const`, references and spacing ignored, against either its written or its canonical spelling. A
`type` term parses the file with its compile flags, so it costs a few seconds per file, and only
files with a structural match are parsed.

The scope is paths under `Source/` or `Tests/`, file names, class names, or `all` for both trees,
and with none, the file open in the editor. Every site is printed as `file:line  before  ->  after`,
so `--dry-run` doubles as a structural search. Lines are left as the template writes them rather
than passed through `clang-format`, so aligned columns stay aligned. Like the other editing commands
it builds afterwards - the test targets too when a file under `Tests/` was rewritten - restores
every file if the build fails, and records itself for `refactor.undo`.

## edit

Exact-text edits across files from a batch, applied all together or not at all, passed through the
same gates an `Edit` call meets and recorded for `refactor.undo`.

```bash
refactor.edit --build <<'EDIT'
@@@ Source/Audio/Foo.cpp
<<<
text to find
===
text to put in its place
>>>
<<< regex all
call\((\w+), (\w+)\)
===
call(\2, \1)
>>>
<<< after
#include "Foo.h"
===
#include "Bar.h"
>>>
EDIT
```

Words after `<<<` change what a pair does, in any order: `all` acts on every copy instead of exactly
one; `regex` reads the text before `===` as a multiline Python regular expression, and the text
after it may name groups as `\1` or `\g<name>`; `after` and `before` keep the text found and put the
new lines on the lines below or above the lines it touches. A pair is refused when its text is
missing, found more than once without `all`, matches empty text, names a group the expression lacks,
or changes nothing. It changes files and never creates them - a new file goes through `Write`.

## const_exper (constexpr)

Automatically finds and applies `constexpr` across constants, functions, constructors, and operators.

```bash
refactor.const_exper Source/Audio/TraversalLogic.h
refactor.const_exper /Source/Audio/AudioUIBridge.h
refactor.const_exper NodeStateTable.h
refactor.const_exper NodeStateTable
refactor.const_exper Source/Audio
refactor.const_exper all
refactor.constexpr Source/Audio/NodeStateTable.h   # alias for refactor.const_exper
```

`refactor.const_exper` (also available as `refactor.constexpr`) analyzes the scoped files across all
C++20 `constexpr` opportunities:
- **Constants & Variables**: `static const` or `inline const` scalar/pointer/array initializers with
  constant expressions become `static constexpr` or `inline constexpr`. Namespace/file-scope and
  local `const` variables initialized with compile-time literals become `constexpr`. Non-static
  class members are preserved as `const` (as C++ disallows non-static `constexpr` members).
- **Constructors**: Defaulted constructors (`ClassName() = default;`) and member-initializer
  constructors with empty bodies are marked `constexpr`.
- **Comparison Operators**: Inline `operator==`, `operator!=`, etc. returning bool are marked `constexpr`.
- **Getters & Accessors**: Pure const member functions returning scalar/enum/bool values without
  side-effects or non-constexpr dependencies are marked `constexpr`.
- **Static & Free Helpers**: Pure inline/static computation helpers are marked `static constexpr`.

Every candidate transformation is verified against the project's `build_target`. If any candidate
causes a compiler diagnostic, it is automatically discarded while all other passing candidates in
the file are retained. Changed lines are formatted with `clang-format`, and edits are recorded to
history for `refactor.undo`.

Flags:
- `--dry-run`: Prints the line changes that would be made without modifying files.
- `--no-build`: Applies all matching candidates without invoking the compiler verification loop.

## order

Puts each class's out-of-line definitions in the order its header declares them.

```bash
refactor.order Source/UI/Bars/Titlebar.cpp
refactor.order Titlebar
refactor.order all --dry-run
refactor.order all --check
```

The header is the source of truth. A class's definitions follow its member function declarations
from top to bottom, across its access sections, so however the header groups its declarations the
`.cpp` reads in the same order. Free functions declared in another header follow that header's
declaration order. The file is parsed by libclang with its compile flags, and a file clang cannot
parse is refused rather than ordered from partial references.

A file-local helper (an internal function, a constant or an anonymous namespace) must be declared
before use, so it sits directly above its first user. When that user is a constructor or destructor,
the helper goes above the class's run instead. Comments and an opening `#if` above a definition
travel with it, and so do the `#else` or `#endif` closing it. Any other text between definitions, or
a conditional block spanning several definitions, refuses the file.

Headers are never rewritten.

Only text moves, so nothing is reformatted. Like the other editing commands it builds afterwards,
restores every file if the build fails, and records itself for `refactor.undo`. Running it again on
its own output changes nothing. `--check` prints each file out of order, changes nothing and exits 1
when there is any. `readability.sh` checks the same order on the lines a turn added, without a
parse.

## undo

Puts the last `refactor.encap`, `refactor.decap`, `refactor.replace`, or `refactor.const_exper` back.

```bash
refactor.undo
refactor.undo --list
```

Every successful `refactor.encap`, `refactor.decap`, `refactor.replace`, `refactor.rewrite`,
`refactor.order` and `refactor.const_exper` records the exact text of every file it rewrote, before
and after, onto a stack kept per project in the user's cache
(`~/.cache/refactor-tools/<project>-<hash>/history.json`, or `$XDG_CACHE_HOME`), so it never reaches
the project's git, unless the `history` setting names another path — fifty deep. `refactor.undo`
takes the newest record off that stack, so running it again goes back a further step, and it names
the command, the time it ran and the lines each file got back. If a recorded file has changed since
the refactor, undoing it would discard those edits, so `refactor.undo` names the file and stops. It
drops a record only once the build that follows has passed. `--list` prints the stack newest first
and changes nothing.

## smell

Reports the design-rule violations that need a real AST to see: a function whose body is a single
forwarding call (except an override of a virtual declared outside the source tree, such as a JUCE
`resized` or `ValueTree::Listener` callback, which the framework dictates; an override of the
project's own virtual is still reported, since that is the shell the virtual rule forbids), a public
method whose whole body hands out a non-public field, and raw pointers. It reports and never
rewrites.

```bash
refactor.smell
refactor.smell wrappers
refactor.smell all
refactor.smell accessors Source/UI
refactor.smell ArrowWindow.h
refactor.smell ArrowWindow
refactor.smell pointers Source/UI fields
```

The words are order-free. `wrappers`, `accessors` and `pointers` pick a rule, `owning`, `fields` or
`every` sets how far `pointers` reaches (`owning` when none is given), `all` means the whole tree,
and anything else says what to scope to, in one of three forms. A word carrying a separator, or
naming an existing path, is a path — a file or a directory, resolved against the working directory
first and the project root second, so `Source/Graph`, `/Source/Graph` and a full absolute path all
name the same folder. A directory stands for every C++ file beneath it. A bare `Name.cpp` or
`Name.h` is a file name, found by its basename anywhere under `Source/`. Anything else is a class
name, which scopes to the files holding that class's function definitions and filters the findings
down to the functions it owns, so a `.cpp` carrying more than one class reports only the one asked
for. With no scope word at all, `refactor.smell` takes the file open in the editor.

The report opens with how the scope was resolved — `from the editor`, `from the name ArrowWindow.h`,
or `from class ArrowWindow` — and the files it settled on, so the scope is visible rather than
assumed. Below that come the counts and then one section per rule, each finding written as where it
is and what it is, then the `refactor.decap` or the member move that would resolve it. A rule with
nothing to report is left out, and a run with nothing at all says `no findings`. A file name that
matches more than one file, and a class name that owns no definition, are refusals rather than
guesses.

`refactor.smell` runs `clang-query` over the real translation units, against
`cmake-build-debug/compile_commands.json`, so it sees through macros, resolves overloads, and knows
a field's actual access specifier. The two matchers live in `smell.py` as `WRAPPER_MATCHER` and
`ACCESSOR_MATCHER`. The wrapper matcher is a `functionDecl` whose body is one statement that is a
call or a `return` of a call, excluding constructors, destructors, implicit functions and lambda
call operators. The accessor matcher is a public `cxxMethodDecl` whose one statement returns a
`memberExpr` over a `fieldDecl` that is not public. Both are fenced to `Source/`, so JUCE's inline
functions stay out of the results.

The `pointers` rule has three levels, each reporting everything the one before it does. `owning` is
`OWNING_MATCHER`: every `delete`, every `malloc`, `calloc`, `realloc`, `free` and `strdup`, and
every `new` whose value does not go straight into an owner - a `std::unique_ptr`, `std::shared_ptr`
or `juce::ScopedPointer` constructor, a smart pointer's `reset`, a `juce::OwnedArray` or `OwnedSet`
insertion, any method whose name ends in `Owned`, or the `return` of an override, whose raw-pointer
signature the base class chose. A `new` returned from a free function is dropped too when that
function is also declared outside `Source/`, as JUCE declares `createPluginFilter`; that takes a
second `clang-query` over the unit, run once per such function. `owning` also runs
`OWNED_PARAMETER_MATCHER`: a raw-pointer parameter the function body passes to one of those owners,
`delete`s, or hands to `free` or `realloc` is taking ownership through its signature, and is
reported at its declaration - unless its function is an override, whose signature the base class
chose. `fields` adds `FIELD_MATCHER`, every raw-pointer member except a lambda's captures. `every`
adds `SIGNATURE_MATCHER`: raw-pointer parameters, return types and locals. The matchers for a level
run in one `clang-query` process, so a unit is parsed once however many there are. A finding is
written as its line of code and what kind of raw pointer it is.

A header is scoped the same as anything else, through one of three routes to a translation unit.
`unit_holding` takes the implementing file beside the header where there is one; failing that it
walks the project include graph built by `project_includes` - quoted `#include` and `import` lines,
each found beside the file or under a folder the build searches - for a unit that reaches the
header, which is
what lets a header-only class such as `AudioUIBridge` be scoped; and failing that — a header nothing
includes and no target builds — `header_database` writes a compile database that names the header as
its own unit, with the flags of a representative `Source/` entry and `-x c++`, so it parses
standalone. `all` covers those unreachable headers too, appending them to the `.cpp` units rather
than leaving them unread. Findings are filtered back to the files named afterwards, so parsing a
wider unit never widens the report. Because a header parses once per translation unit that includes
it, findings are deduplicated by the function they resolve to. Locations come back from
`clang-query`; the function name and owning class come from `cxx_scan.scan_functions`, which is what
lets each wrapper carry the `refactor.decap` that would dissolve it and each accessor name the
member and its declaration site. A matcher `clang-query` rejects is a refusal, never an empty result -
including one it rejects silently, which is caught by every matcher having to answer with its own
`N matches.` line - so a gate cannot pass on a matcher that never ran.

`refactor.smell` reports every finding the matchers produce, with nothing held back, but a wrapper
declared in `core_purpose_api` carries `declared core purpose (core_purpose_api) - kept` instead of
a `refactor.decap`, so the report never recommends dissolving API the owner chose to keep. An entry
is `<file>:<name>` and matches whether the file is the header that declares the function or the file
that defines it. `design-rules.sh` reads that mark from the porcelain rows rather than matching the
list itself, lists those rows under `[EXEMPT]`, and fails on every entry of `core_purpose_api` or
`kept_small_classes` whose file no longer exists or no longer mentions the name, since a file move
otherwise switches an exemption off without a word.

`--porcelain` emits tab-separated rows — rule, then the finding — which is the form `design-rules.sh` parses.

Homebrew's `clang-query` is newer than the compiler the compile database was written for, and
rejects constructs in libc++ and in one JUCE header that Apple's clang accepts. It recovers from
those and still builds a correct AST for `Source/`, so `parse_blocker` in `smell.py` tolerates them,
treating only a fatal error or an error originating inside `Source/` as grounds to refuse.

## find

Lists the things of one kind that match a condition, and changes nothing.

```bash
refactor.find function 'numlines > 10'
refactor.find function 'numlines > 80' all
refactor.find function 'numlines > 40' Source/Audio
refactor.find function 'numlines > 20' Arrow
refactor.find function int all
refactor.find function 'n > 10 and int' Source/Audio
refactor.find function 'numlines > 200 or returns == double' all
refactor.find function 'const_juce::String&' all
refactor.find function protected all
refactor.find function 'private and n > 40' Source/Graph
refactor.find repeating 'numlines > 10' Source/Audio
refactor.find repeating 'count >= 3' all
refactor.find repeating 'numlines > 10 and const' all
refactor.find repeating 'private and static' Source/Audio
refactor.find repeating shape 'numlines > 12' all
refactor.find together 'count >= 2' all
refactor.find together 'count >= 2 and groups >= 3' Source/Editor
```

The first argument is the kind of thing to report, then the condition, then the scope words. The
kinds are `function`, `repeating`, `cloned` and `together`; the parser rejects anything else and
lists what it will take.

`together` (`reporting/together.py`) reports the data members a class handles as one unit while its
header declares them in different groups: members its functions write in one unbroken run of writes
(assignments, increments and the resetting calls `clear`, `reset`, `fill` and `assign`, blank lines
allowed between them), matched to the class's data members as `grouping.member_runs` reads them,
blank-line groups included. It answers `count` (the runs that write the whole set), `members` and
`groups` (the header groups the set spreads over), and each entry prints where every member is
declared and where every run writing them stands. The candidate sets are each run's members and what
any two runs of one class share; a set a larger one covers in every run it appears in is dropped, so
a concept is reported once at the size it is written at. A local or parameter named like a member
hides it. Members only read together are not seen. It is the measure behind the style rule that one
concept's members nest in a struct named for it: it finds the concept by use, which a scan for shared
name words cannot, since that finds the members whose names already relate them. `take_kind` then reads one further word as a variant of that kind — `repeating shape` is the
only one — and hands the rest to `take_condition`, so a variant takes the same condition and the
same scope words as the kind it narrows, and `KIND_WORDS` keeps the two-word keys out of argparse's
choices.

A condition is one comparison or several, and it has to survive the shell: `>` and `<` are
redirects, and an unquoted `numlines > 10` writes the report into a file called `10`. A comparison
may be spread across one, two or three arguments — `'numlines > 10'`, `numlines '>' 10` and
`numlines'>'10` all parse the same. The operators are `>`, `>=`, `<`, `<=`, `==`, `=`, `!=` and
`has`, and `COMPARISON` refuses a value beginning with an operator character, so `>=` cannot
backtrack into `>` with the value `=`. A value that spells a number is compared as one and anything
else as text; comparing the two kinds is a refusal rather than a `TypeError`, as is asking a number
for `has` or asking a list of words for anything else.

A written value is one argument, so a type whose name holds a space is written with an underscore
where the space is: `'returns == const_int&'`. `holds` reads underscore and space as the same
separator on both sides of a text comparison rather than rewriting either, so `const_iterator` and
`size_t` still answer to themselves and no type has to be spelt differently from the way the code
spells it — the row prints the type exactly as the signature wrote it. `ALIASES` holds the short
name a field may also be asked for by, which is `n` for `numlines`; the report prints back the full
name whichever was typed.

Several comparisons are joined by `and` and by `or`. `read_condition` reads them as groups — `and`
adds to the group being built, `or` closes it and opens the next — so `'numlines > 10 and int or
returns == double'` is `(numlines > 10 and returns == int) or (returns == double)`, and `matching`
keeps a subject the moment one whole group holds of it. There is no bracketing and no precedence to
remember beyond that: `and` binds, `or` separates.

A word written on its own is a comparison too. `Kind.bare` is how a kind reads one — `function_bare`
for a `function`, `repeating_bare` for a segment. `function_bare` answers with a field and an
operator: a word in `FUNCTION_KEYWORDS` is a keyword a declaration can carry, so `protected` means
`keywords has protected`, and anything else is a type, so `int` means `returns == int` and
`refactor.find function int all` is the whole of a condition. The type match is on the type as the
signature spells it, so `int` finds what is written `int` and not `int*` or `std::vector<int>`,
which are asked for by their own spelling. `BARE_VALUE` is what a word has to look like to be read
this way — a name, optionally qualified, templated, and starred or ampersanded — which is what keeps
`Source/Audio` and `Arrow.cpp` scope words rather than types.

`repeating_bare` answers the same way for the words in `REPEATING_KEYWORDS`, so `const` means
`keywords has const`, and refuses anything else where `function_bare` would have read a return type:
a segment hands nothing back, so there is no field for a word that is not one of its keywords to be
read against. That refusal names the six keywords and the two other fields, and it is the same
refusal a scope word gets when it stands where a comparison has to begin.

`take_condition` takes the *longest* leading run of arguments that reads as a whole condition and
leaves the rest for the scope. Longest rather than shortest because a bare word is a condition on
its own: every comparison after the first has to be joined to what stands before it by `and` or
`or`, so a scope word standing where a joiner would have to be ends the condition instead of being
swallowed by it, and `refactor.find function int Arrow` scopes to the class.

The scope words are resolved by `resolve_scope` in `refactor.py`, the same function `refactor.smell`
uses, so a path, a bare file name, a class name, `all`, and the bare command reading the file open
in the editor all mean here exactly what they mean there. A class name filters the findings to the
functions that class owns.

What a kind is, and what it can be asked, lives in one table. A `Kind` holds the noun for a pile of
them, the function that collects them over a list of files, the fields a condition may test, the
field a bare word is read as a value for, and the function that writes one out; `KINDS` maps the
word typed on the command line to one. `function_subjects` collects functions by handing
`cxx_scan.scan_functions` the scoped files, and `FUNCTION_FIELDS` names what a function answers —
`numlines`, the count of lines from the signature through the closing brace, taken from the
scanner's own `start` and `end`, and `returns`, the type it hands back. A second kind is a `Kind`
entry with a collector beside `function_subjects`, a field table, and a renderer beside
`function_rows`; a second field is a line in the field table. None of them needs the condition
parser or the filter to change, because a field is read through whatever the table holds, against
the row each `Subject` carries.

`returns` and `keywords` reach the table from the scanner. `cxx-scan.awk` already built the
signature text to take the name and the owning class out of it, and now prints it as a twelfth
column. `cxx_scan.declaration_head` cuts that text back to what stands before the function's own
name, dropping the tail of a statement sharing the line, an access label, a template header and the
class the name is qualified by; `return_type` then drops the words that only say where the
declaration lives — `static`, `virtual`, `explicit` and their like — and what is left is the type.
`declaration_keywords` collects exactly those dropped words, and adds the qualifiers standing after
the parameter list, `const`, `noexcept`, `override` and `final`; the `const` of a const return type
belongs to the type, so only what follows the parameters is read for a trailing one. A constructor
returns nothing, and a row with nothing to show prints `-`. The first eleven columns are untouched,
so `refactor.smell`, `readability.sh` and `design-rules.sh` read exactly what they read before.

An access specifier is written on the declaration rather than on the definition, so
`function_subjects` reads it from `cxx_scan.scan_members` and puts it in front of the keywords the
signature spelt: `keywords public const`. It reads the headers in scope and the header beside each
scoped `.cpp`, which is what lets `refactor.find function protected Bar.cpp` answer at all. The rest
of `keywords` is what that definition's own signature says, so a `static` or `virtual` member
function defined in a `.cpp` carries neither word there, C++ forbidding their repetition — those two
are found where they are written, in the class.

The report opens with the kind, the condition and how the scope was resolved, then the count, then
the kind's own rows. The condition is written back comparison by comparison, so a bare `int` reads
as `returns == int` and an aliased `n` as `numlines`. A `function` is one row — where it sits, what
it is called, and the value of every field the condition asked about, in the order it asked — so the
numbers behind each match are visible rather than implied. A run with nothing to report says `no
findings`. Unlike `refactor.smell`, a finding carries no command that would resolve it, because a
line count is a question rather than a verdict: `refactor.find` says what is long, not what is
wrong.

### repeating

`repeating` reports code written more than once anywhere in the scoped files. Its fields are
`numlines`, the height of the segment, `count`, how many copies there are, and `keywords`, what the
function lifted from it would carry, so `'numlines > 10'` asks what the user asks for, `'count >=
3'` asks what has been written three times over, and `'numlines > 10 and const'` asks which of the
tall ones would become a `const` member.

Findings are formatted as numbered, color-coded entries with C++ syntax-highlighted snippets,
clickable location paths, and metadata badges. With `--interactive` (`-i`) in a terminal, it renders
a compact overview table and prompts to select an entry by number (`1-N`), expand `[a]ll`, or
`[q]uit`; without it, as in every agent's shell, it never waits for input. Individual entries can be
selected directly via `--select <N>` (or `-s <N>` or inline `select <N>`), `--all` expands all
entries without prompt, and `--summary` displays the compact summary table.


Two stretches of code are the same segment when they are the same run of tokens — the notion
`encapsulate.duplicate_pattern` already uses to retire repeats, so a finding is code
`refactor.encap` would actually collapse. `TokenStream` reads every scoped file into one list of
tokens with the file and line each came from, dropping comments, keeping string literals whole so
two different strings do not match, and laying a marker between files that matches nothing, so no
segment spans two of them. Segments are not confined to function bodies; a repeated include block or
run of member declarations is reported like anything else.

`maximal_repeats` buckets every window of `ANCHOR_TOKENS` tokens by hash and then refines each
bucket one token at a time: a bucket whose copies still agree grows, and a bucket whose copies
disagree has reached its right-hand limit and splits into the subgroups that carry on. A group whose
copies all share the token before them is dropped, because the longer run containing it is bucketed
at that token and reported instead. What survives is every left- and right-maximal repeat, at every
length that still repeats, which is why `largest_findings` is needed afterwards rather than here —
maximality is per number of copies, so the whole of a stretch twice and its first half three times
are both maximal and both arrive. The eight-token floor is what keeps `}` and `return;` out of the
results, and it costs nothing at the sizes worth asking about. The whole tree is 136k tokens and
runs in about half a second.

`TokenStream.whole_statement_tokens` then trims the run back to the statements it holds in full,
because a maximal run routinely starts on the tail of one statement and stops in the middle of
another, and a segment beginning at a stray `;` or at the `}` of a loop opened further up reads as
noise. Three things come off together: a line any copy covers only in part, a token whose statement
began before the run or carries on past it, and a brace whose partner stands outside. Cutting one
can expose the next — trimming a half statement orphans the brace its partner has just left — and an
orphaned brace splits the run in two, so both sides are measured and the longer one is reported.
That is what keeps the body of a loop whose header the run only half covers: the header goes, the
body stays. The line trim is taken as the *intersection* across the copies rather than per copy, so
every copy that gets reported carries the same tokens; where two copies are wrapped differently, the
wider one's first or last line carries a little extra code beside the shared part. Copies are held
tallest first, so the code shown is always the copy the block's `numlines` describes, and `Repeat`
carries them as file and line numbers rather than as text so that `largest_findings` can compare
them.

`largest_findings` is the last word on what is reported. One pattern is found at every length and
every subset of its sites that still repeats — the whole of it twice, its first half three times,
that half again without its last statement — and printing them all buries the pattern under its own
shadows: on this tree the plain search collected 1061 findings to print 19 worth reading, and the
shape search 6669. Findings are taken largest first — tallest, then most copies, then the order they
were collected, which is a total order, so of two findings covering one another exactly one survives
— and a finding whose copy shares a line with a copy of one already taken is the same pattern read
shorter and is dropped. It is a line set per file rather than an interval search because every copy
is short and the marking is linear in the lines the findings cover. What it costs is the site a
larger finding does not reach: where a seven-line stretch repeats three times and two of those sites
carry ten matching lines, the ten-line pair is reported and the third site is not.

`lifted_keywords` fills the third field, and it answers for the lift rather than for the code:
`holding_function` finds the innermost definition holding a copy in full — the containment
`refactor.encap` demands before it will lift a range at all, so a segment standing among member
declarations is held by nothing and answers no keyword — and `copy_keywords` reads the access and
the `noexcept` straight off that function, because `encapsulate.enclosing_signature` hands the
lifted function the enclosing `noexcept` and `declare_beside_enclosing` declares it in the enclosing
function's own access section. `static` is read from the code instead: a copy that names no member
of its class and never says `this` needs no object, so the lift could be written `static`. A copy
inside a free function answers the qualifiers alone, `static` meaning linkage there rather than
independence. The answers are then *intersected* across the copies, because one function stands for
all of them — a copy in a function that cannot be `const` and a copy in one that can have in common
that the lifted function cannot be `const`. The tables all of this reads — the functions per file,
the access per class, which member functions are written `const`, which names `const` cannot be
added to, and the declared type of a class's members — are a `Scope`, built once per search over the
scoped files and the header beside each scoped `.cpp`.

`const` is the word with two ways of being true, and `const_reading` is where they meet. A copy
inside a `const` member function answers it outright, because that is what the lift would write. A
copy inside one that is *not* `const` answers it when `const_available` finds nothing in that
function standing in the way, and the finding then carries a notice naming the functions that would
have to be made `const` first. That reading is a text reading and errs towards silence.
`const_barred_names` drops any name a header declares `virtual`, `override` or `static`, none of
which a `.cpp` definition repeats and none of which `const` can be added to. `mutated_targets` reads
back from every `=`, compound assignment, `++` and `--` through the subscripts, calls and member
accesses on its left to the name the target was reached through, so `density[layer] = 0` counts
against `density`; `reference_bindings` adds the names a non-const reference or pointer was bound to
something of, which is how `Trail& trail = trails[id]` is caught. A member the class holds by value
has to be read and nothing else, while a member held by reference or pointer is waved through, the
constness of an object saying nothing about what it points at — which is why a function that writes
the whole canvas through a `NodeCanvas&` member is reported as one `const` could be written on, and
why the notice names it rather than the report simply asserting it. Handing a member to a function
that might take it by non-const reference is the hole left open, because refusing that would silence
nearly every reading worth having.

The keywords and the notice are filled in after `largest_findings` rather than in
`repeating_subjects`'s loop, because reading them is the costly part and one pattern arrives as a
pile of candidates of which exactly one is kept: over the whole tree the shape search reads a dozen
survivors rather than six thousand candidates, and the plain search runs in about a second against
the half second it takes without the field.

Only whole lines are reported: a run of tokens that begins on the tail of one line or ends partway
through another is trimmed to the lines it covers in full, so a segment never starts at a stray `;`
left over from the statement above it. A segment anchored on fewer than eight tokens
(`ANCHOR_TOKENS` in `find.py`) is never reported, which keeps `}` and `return;` out of the results.
A `function`'s access keyword comes from the class declaration, read from the headers in scope and
the header beside each scoped `.cpp`; every other keyword is what that definition's own signature
says.

### repeating shape

`repeating shape` finds repeated subtrees as the C++ parser sees them (`compound_statement`,
`function_definition`, `if_statement`, `for_statement`, `while_statement`, etc.), blinded to
identifier names and literals, and finds near matches within a given edit distance using
Deckard-style characteristic vector analysis.

An optional distance argument at the end or via `--near` / `--distance` specifies how near the near
matches can be (e.g. `1` for subtrees that differ by 1 node edit, such as an inserted, deleted, or
substituted statement or expression):

```bash
refactor.find repeating shape 'numlines > 5' Source/Audio         # exact subtree clones (dist 0)
refactor.find repeating shape 'numlines > 5' Source/Audio 1       # exact clones + near matches 1 away
refactor.find repeating shape --near 2 'numlines > 8' all        # near matches up to 2 edits away
refactor.find repeating shape 'numlines > 5 and dist == 1' all   # only near matches with dist == 1
```

Its fields are `numlines`, `count`, and `distance` (or `dist`). In the report, each copy that
differs from the representative subtree shows its edit distance `(dist N)`, and groups with near
matches display `dist N` in their header. Subtrees nested inside larger reported clone groups are
filtered out so that only outermost repeating subtrees are reported.

## help

Lists the commands and their specific syntax.

```bash
refactor.help
refactor.help find
```

`refactor.help` lists out the specific syntax, description, and usage examples for each command in
the refactoring suite. Naming one command prints that command's own arguments instead — the same
text as `refactor.find --help`, reachable without remembering which shim it hangs off. The prefix is
optional, so `refactor.help encap` and `refactor.help refactor.encap` are the same request. A name
that is not a command is a refusal listing the ones that are.

## Refusals

Every one of them refuses rather than guesses, and a refusal names the blocker.

`refactor.encap` and `refactor.decap` refuse on a range that both returns a value and jumps without
one, a range that jumps out of itself while also leaving a value live behind it, a `goto`, a jump
the compiler cannot be asked about because libclang is out of reach or stops on a fatal error in the
file, a count of jumps that disagrees with the range's own text, more than one value live after the
range, a type that cannot be named because it is `auto` or because the expression's is not
inferable, an expression selection carrying `return`, `break` or `continue`, a selection that does
not close the brackets it opens, a virtual function, a name defined in more than one class, an
address taken, an argument that would be evaluated more than once, or a body that would reach a
non-public member from another class. Where the blocker is visibility, the refusal names which
member would have to become public.

`refactor.replace` refuses when the replacement is not the selection with names changed - a
differing literal, operator or token count - when a name is respelled in one place and kept in
another, when two names would be merged into one, when one name in the selection covers two symbols,
and when nothing changed at all. The rest are clangd's own words, relayed as they come: a new name
that conflicts with something already in scope, a new name that is a keyword, and a position
carrying no symbol. A rename reaching a file outside `Source/` is refused and names the file.

`refactor.undo` refuses when there is nothing recorded, and when a recorded file has changed since the refactor.

`refactor.smell` refuses when `clang-query` is not installed, when there is no
`compile_commands.json`, when a translation unit fails to parse in `Source/`, and when the editor
has not yet reported a file to the selection watcher.

`refactor.find` refuses when the words it was given do not read as a condition, when the condition
names a field the kind does not answer, when a word on its own is not one the kind reads — any word
at all for a `repeating` segment that is not one of its six keywords — and when a field is asked
something its values cannot answer — a number asked for `has`, or a list of words asked for `==`,
which names `has` as the operator meant. All of them name what was expected instead, and the fields
differ by kind: `numlines`, `returns` and `keywords` for a `function`, `numlines`, `count` and
`keywords` for a `repeating` segment. Its scope refusals are `refactor.smell`'s, because they are
the same function: a file name matching more than one file, a class name that owns no definition, a
path outside the project, and an editor that has not reported a file yet.

## Building and reporting

`refactor.encap`, `refactor.decap`, `refactor.replace`, `refactor.rewrite` and `refactor.undo` each
build the project's `build_target` afterwards, and the `test_targets` of any tree a rewritten file
lies under, and restore every file they touched if the build fails, stamping the restored files with
the current time so the next build recompiles them rather than trusting objects built from the
rejected version. `--dry-run` reports without writing and `--no-build` skips the verification; both
flags are on all five. `refactor.smell` and `refactor.find` neither write nor build, so they have
neither flag.

The four rewriting commands report what they changed by file, with the lines added, the lines
removed, and where in the rewritten file those lines now sit, so the size and the location of an
edit are visible without reading the diff.

## Editor integration

`refactor.encap`, `refactor.decap`, `refactor.replace` and `refactor.smell` read the CLion editor
when their argument is omitted: `refactor.encap <name>` with no range, `refactor.decap` with no
target, `refactor.replace '<the new text>'` with no range, and `refactor.smell` with no path. Each
prints what it resolved before touching anything.

`refactor.decap` takes a `Class::name` on the selected line, else a selected name with or without
its `()`, from the definition's signature or a call site alike, else the function enclosing a
multi-line selection; it refuses a name defined in more than one class and a selected name that is
no function at all. An overloaded function takes `--at <file>:<line>`, a line inside the definition
to dissolve; the declaration removed is the one whose parameter types match that definition's, and
the call sites are the ones clangd resolves to it, so an overload is refused outright when clangd is
unavailable.

Behind all four is `watch-selection`, a long-lived process started on demand that follows the IDE's
`selection_changed` notifications over its JSON-RPC socket. It records two things: the file, on
every notification that carries one, and the full selection with its text, only when the selection
is non-empty. `current_file` returns whichever of the two is newer, which is how `refactor.smell`
follows both the file that is open and the file last clicked in. Because the watcher is long-lived,
it runs whatever code it started with until it is killed.

`commands/`, installed as part of the `codebox` Claude Code plugin, holds the editor-facing
equivalents: `/encapsulate <name>`, `/decapsulate`, `/replace '<the new text>'`, `/undo`, `/smell`
and `/find`. `/encapsulate` turns the selection into `<file>:<line>:<column>-<line>:<column>`,
widening it only when a statement selection stops short of the braces it opens; `/decapsulate` and
`/undo` run their commands bare and read the resolved name or the restored files back; `/replace`
passes the retyped selection through in single quotes and runs bare, so the script reads the range
itself; `/smell` and `/find` pass their arguments through and read the findings back, `/find`
quoting the condition so the shell cannot eat the operator.

## Related gates

`design-rules.sh` and `readability.sh` print the exact invocation beneath each finding.
`design-rules.sh` delegates its wrapper and accessor checks to `refactor.smell --porcelain`, and
says so in its report when `clang-query` is missing rather than passing silently.

`refactor-gate.sh` is a `PreToolUse` hook that denies an `Edit` or `Write` that moves an existing
body into a new function, or deletes a definition while call sites remain. A definition the class's
header declares `virtual` or `override` is not checked for call sites: calls to it dispatch through
the base, so removing it is not a decapsulation, and `refactor.decap` refuses virtuals anyway. It sees only those two
tools; an edit made through a shell command is stopped instead by `edit-tools-check.py`, the
`edit-tools` route check, which sends it to `refactor.edit` and the other commands, and those pass
each change past `refactor-gate.sh`.
