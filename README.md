# CodeBox

CodeBox is a Claude Code plugin for working on large C++ codebases with AI agents. It began on a C++ audio plugin, where agents kept making the same kinds of mistakes: restructuring code by copying and pasting it, drifting from the project's conventions, and reporting guesses about the code as findings. The plugin answers each of those with tooling rather than with longer prompts.

It has five parts:

- a suite of `refactor.*` commands that make structural C++ changes with compiler tooling and verify them with a build
- hooks that give the agent the project's rules and check its edits against them
- end-of-turn checks that look at everything a turn changed
- a research pipeline in which one agent's analysis is checked by another before anything is built
- an evaluation package that records how the agents perform and replays old prompts as regression tests

The plugin holds tools and procedures only. A project keeps its own rules, settings, reports and plans, and CodeBox creates the folders for them.

## Refactoring commands

`pip install -e` puts the commands on your `PATH`. Each command finds the project it is run in by walking up to the nearest `.claude/refactor.toml`, and reads the source tree, build directory and test targets from it. They need a `compile_commands.json` from the project's CMake build.

### Commands that change code

| Command | What it does |
| :--- | :--- |
| `refactor.encap` | Lifts a selected range into a new function. Parameters and the return value come from the data flow: what the range reads, what it writes that is used afterwards, and any `return`, `break` or `continue` inside it, which is carried back to the call site. Identical copies of the same code elsewhere are replaced with calls too. |
| `refactor.decap` | Dissolves a function into its call sites and deletes it once nothing calls it. Overloads are told apart by clangd. Virtual functions are refused, since removing one changes dispatch. |
| `refactor.replace` | Renames by retyping: you give a line rewritten with new names, and the rename of each changed name is carried to its other uses through clangd, so a different variable with the same spelling is left alone. |
| `refactor.rewrite` | Structural search and replace over the syntax tree, e.g. `'($T) $X'` to `'static_cast<$T>($X)'`. `$X` matches one node and `$$$X` a run of them, and `--where` filters matches by type. |
| `refactor.edit` | Applies a batch of exact-text edits across several files, all or none. Modes for replacing all occurrences, matching a regex, or inserting before or after an anchor are available. |
| `refactor.order` | Reorders a class's `.cpp` definitions to follow its header's declaration order; `--check` reports files that are out of order. |
| `refactor.constexpr` | Adds `constexpr` to constants, constructors, operators and functions that qualify. |
| `refactor.tidy` | Runs the house rules that clang-tidy already implements, and fixes them with `--fix`. |
| `refactor.undo` | Puts back the last change from any of the above; `--list` shows the history. |
| `refactor.init` | Writes `.claude/refactor.toml` from the source tree and the CMake build trees already configured in the project. |

Each writing command goes through the same transaction:

1. **Formatting.** The lines the command changed are run through `clang-format` with the project's own style file. Lines it didn't touch stay as they were, so a refactor doesn't come with unrelated whitespace changes. `refactor.edit`, `rewrite`, `order` and `replace` skip this step and keep the text they were given.
2. **Backup and write.** The original files are saved, then the new text is written.
3. **Build.** The project's build target is built, plus the test target of any test tree the change reached. If the build fails, the files are restored and stamped with the current time, which makes the next build recompile them.
4. **History.** The change is recorded for `refactor.undo`, in `~/.cache/refactor-tools/` rather than in the repository.
5. **Report.** The output says which files changed, how many lines were added and removed, and where in each file they ended up, so the reader doesn't need the diff to judge the size and location of an edit. `refactor.edit` also reports when the code it wrote repeats code that already exists elsewhere.

`--dry-run` reports without writing, and `--no-build` skips the build.

### Commands that read code

| Command | What it answers |
| :--- | :--- |
| `refactor.find function '<condition>'` | Functions matching a condition, e.g. `'numlines > 80'` |
| `refactor.find repeating` | Runs of identical tokens across the tree; `repeating shape` finds code with the same syntax-tree shape under different names, including near matches |
| `refactor.find together` | Data members a class writes as one unit but declares apart, which usually means they belong in a struct |
| `refactor.smell` | One-line forwarding functions, accessors that hand out private fields, and raw pointers, found in the AST |
| `refactor.refs` | References to a symbol, grouped by file, with whether each one declares, calls, reads or writes it |
| `refactor.callers` | Functions that call a function, from clangd's call hierarchy |
| `refactor.reach` | The functions a function can end up running, through calls and virtual overrides; `--to` prints the chain to one target |
| `refactor.show` | The definition of a function, or the declaration of a class, with line numbers |
| `refactor.turn` | Lines added and removed under the source tree since the current prompt arrived |

### What sits underneath

Different questions need different compiler tools, and each command uses the one that answers its question:

- **clangd** keeps an index of the project. It resolves which symbol a name refers to for renames, references, callers and reachability, and it names the declaration, definition and call sites when a function's parameters change.
- **libclang** reports the real type of an expression. `encap` uses it to decide whether a parameter should be passed by value or by reference, and to find what a `break` or `return` inside a range actually jumps to.
- **clang-query** matches AST patterns for `smell`.
- **clang-tidy** runs the checks that `tidy` delegates to it.
- **clang-format** formats the lines an edit wrote.
- **tree-sitter** gives a fast parse that `rewrite` matches patterns against and that `find repeating shape` compares subtrees with.
- An **awk scanner** lists declarations fast enough to run after an edit, and a token scanner finds repeated code.

When `encap` refuses a range, `clang-refactor` can be asked for a second opinion on whether the range is extractable.

### Editor integration

In CLion, `encap`, `decap`, `replace` and `smell` can read the current editor selection in place of a range argument. A background watcher follows the IDE's selection over its JSON-RPC socket and remembers the last file and selection. The plugin's slash commands (`/codebox:encapsulate`, `/codebox:decapsulate`, `/codebox:replace`, `/codebox:smell`, `/codebox:find`, `/codebox:undo`) are the same commands driven from Claude Code.

### Units for judgement calls

Some rules can't be settled by a pattern match. Whether a function should be split into phases, or whether a block of statements is grouped correctly, needs judgement about each case. `refactor.units`, `refactor.grouping`, `refactor.decompose` and `bin/home-units.py` measure the facts for each candidate (the enclosing function and class, whether a constructor runs it, which blocks could be lifted and with how many parameters, where a header declaration's users sit and which constant may hold the same quantity) and write them out as JSON units. A decision-tree runner (TreeJev) then judges each unit, so the measuring is done by code and only the judgement is left to a model.

## Context given to the agent

The agent can only follow rules it has read, so CodeBox puts the rules in front of it at the points where they apply:

- **Design rules.** When a session starts, `session-rules.sh` assembles `rules/style.md` (general C++ design rules) and `rules/systematic.md` (a procedure for working through a change), then adds the project's own rules section and procedure file. These are added to the session's context. With `rules_delivery = "turn"`, they are written to a file instead, which the agent is told to read before its first edit of a turn that involves code.
- **The analysis method.** On research turns, `analysis-method.sh` points the agent at `rules/analysis.md`, which covers how to support claims with evidence, how to judge a design idea, and how to shape the answer. After the first time, a one-line reminder replaces the full text.
- **Deep review on request.** Putting `-deep` in a prompt (the trigger is configurable) asks for the full verification pass on that turn.
- **Size and token status.** `source-lines.sh` shows the size of the source tree at the end of a turn, and `turn-tokens.sh` reports the tokens a turn used. When a new piece of work starts in a session whose context is already large, `context-size.sh` suggests clearing or compacting first. `compact-at-end.sh` types `/compact` into the tmux pane when a turn ends past a set limit.

## Checks on edits

### Before an edit is applied

- `refactor-gate.sh` stops an `Edit` or `Write` that moves an existing function body into a new function by hand, or that deletes a definition while call sites remain. Both are jobs for `encap` and `decap`. `base-declares.py` lets it tell an inlined function apart from one pulled up into a base class, where the remaining calls still resolve.
- `edit-tools-check.py` stops shell commands that write into the source tree by hand (a Python or Perl script, `sed -i`, a redirect, a copy). The edit then goes through `refactor.edit` or the Edit tool, where the checks and undo history apply.
- When an approved plan hands a step to another agent, `delegate-gate.py` holds Claude's own edits to that step's files until the step has run or been declined, and `delegate-guard.sh` keeps the delegated agent out of the test folder and, while its run is alive, keeps Claude out of the source and test folders the run compares, since the run takes every difference there as its writer's.
- `detach-check.py` stops a worker runner from being started with a trailing `&`, so the harness hears about the run when it finishes rather than when it starts.

### After an edit

`design-rules.sh` and `readability.sh` run on the changed files and report only problems on lines the turn added. Each finding names the command that reproduces or fixes it.

The design-rule check covers:

- `inline` functions and ternary operators
- comments other than a header's documentation block, and blocks without braces
- one- and two-line functions, forwarding wrappers and accessors, using `refactor.smell`
- raw pointers, at the strictness set by `pointer_level` (owning pointers, fields, or all)
- classes too small to own anything, and named states held in a `bool` or a bare `int` where an enum belongs
- exemptions in the settings that name something that no longer exists
- any extra regex checks the project defines in `refactor.toml`

The readability check covers:

- functions over the length limit (80 lines by default), with a suggested split point
- helpers that take more than four parameters
- more than one class implemented in a `.cpp`
- definitions out of header order
- member variables and functions interleaved, and access sections opened twice
- constructor initializer lists not laid out one per line in an aligned column, with `initializer-lists.py` printing the batch that fixes them
- calls that compute values inside their own argument lists, from `call-arguments.py`

### At the end of a turn

When a prompt arrives, `turn-scope.sh` takes a snapshot of the working tree. Comparing against that snapshot separates the turn's own changes from uncommitted work that was already there, and it does so in each repository the turn touched. `each-repo.sh` runs a check in each of those repositories. Against that snapshot:

- `turn-tests.sh` runs the project's CTest targets when source files changed.
- `systematic-check.sh` gathers the turn's diff, the functions it changed and their callers outside the changed files, for a review of the whole change rather than of single edits.
- `repeat-check.sh` reports new code that duplicates code already in the tree.
- `unit-check.sh` runs the unit measurements above through their decision trees.

The checks stay off until a project adds a `[gates]` table to `.claude/refactor.toml`. That table also holds the project's rule file and heading, the procedure file, `pointer_level`, the length and parameter limits, and two exemption lists: `core_purpose_api`, for short functions that are a class's actual purpose, and `kept_small_classes`. `flows/codebox.json` sets out the same checks as steps that a flow runner can sequence and gate per turn.

## Research pipeline

The pipeline turns a question about the code into an approved and built change. A review step catches wrong claims before they turn into work.

1. **Analysis.** An analysis agent (Antigravity's `agy` by default, or Gemini CLI or Claude) works from a brief (`analyst/ANALYST.md`), the project's analyst profile and the project's tools file. It audits code or researches a question and writes a report under `.claude/context/Analysis/Unreviewed/`. Each claim cites `path:line` and quotes the exact text it rests on, and `treeval/claims.py` checks that the quoted text is really at the cited place.
2. **Review.** Claude checks each claim against the current code, corrects or removes the ones that don't hold, critiques the reasoning, and files the corrected report under `Reviewed/`. `/codebox:second-opinion` runs the same review in a fresh agent with none of the session's context, so the session that commissioned a report isn't also its grader.
3. **Proposal.** What survives becomes a numbered plan in `Proposals/Unimplemented/`, with the decisions that need the owner listed apart from the steps.
4. **Implementation.** After the owner approves the plan, `/codebox:implement` checks it for drift against the current code and builds it step by step. A step marked `Writer: delegate` is handed to another agent through `delegate-step.sh`: Claude writes the tests first, the delegate writes code until they pass, and Claude reviews the diff.

`/codebox:research <subject>` runs analysis, review and proposal in the background. New features have their own entry point: `/codebox:feature` asks about anything the description leaves open, writes a feature description for the owner to confirm, then writes a technical plan for `implement`.

Two lighter tools handle single questions. `/codebox:inquiry` sends a collection task to a background agent, such as listing all callers of a function, and gets back one item per line with its location and no conclusions. `/codebox:analyst` asks for an independent judgement on one part of a question. Claude writes down its own position first and keeps the final decision. Both write to a scratch folder outside the repository.

`agy-run` wraps Antigravity calls. When the chosen model is out of quota, it records the reset time, carries the call on with a fallback model, and returns to the first model once the quota resets.

## Evaluation (`treeval/`)

`treeval` records how the agents perform, so that changes to the setup can be judged by results:

- **Ledger.** Review verdicts on analyst claims and outcomes of delegated builds are stored as rows, with confidence intervals per worker and route. `/codebox:realign` takes a failure, traces it to the brief, rule or route that produced it, changes that, and replays the failing case.
- **Turn labels.** `label-turn` records whether each response succeeded on the first try. The judgement is made when the owner's next message arrives, since only then is their reaction known.
- **Session data.** `session-data` collects transcripts, turn records and version fingerprints (the commits of the project, CodeBox and the flow runner) into a private repository after each turn.
- **Replay.** `snapshot.py` saves the state each prompt arrived in, uncommitted work included. `replay.py` re-runs past prompts against the current setup, with a fixed split between development and test prompts and a headless Claude as judge, so changes are measured on prompts they weren't tuned on.
- **Document checks.** `paths.py` confirms that file paths named in a reply exist, and `claims.py` checks cited quotes.

`bin/skill-bench` runs A/B comparisons of skill versions on chosen tasks, and `bin/tree-eval` runs decision trees over ledger rows.

## Other tools

- `bin/app-capture.sh` launches or finds an app, performs clicks and drags at window coordinates, and captures that app's window alone, for checking UI changes in a running app.
- `bin/sync-live` makes the working copies of the plugin and the flow runner the ones that run: it rebuilds the runner when its source is newer and bumps and reinstalls the plugin when its files changed.

## Install

```bash
claude plugin marketplace add EliBaumgardner/CodeBox
claude plugin install codebox@codebox --scope user
pip install -e CodeBox    # from a clone; installs the refactor.* commands
```

Then run `/codebox:init` in your project. It creates the context folders, writes `.claude/research.toml` from the CMake build trees already configured there, and drafts the analyst profile and the tools file from the codebase. `/codebox:refactor-init` sets up the refactoring commands and asks whether the checks should run.

Requirements:

- Python 3.11 or later, `git` and `jq`
- For the refactoring commands: LLVM (`clangd`, `clang-query`, `clang-tidy`, `clang-format`, `libclang`), `tree_sitter` with `tree_sitter_cpp`, and a `compile_commands.json` from the project's build
- For the pipeline: the `claude` CLI and the analysis agent you choose

## Configuration

`.claude/research.toml` configures the pipeline: build directory and target, test targets, analysis agent and models, and fallback models. `.claude/refactor.toml` configures the refactoring commands and checks: source and test folders, build trees, and the `[gates]` table. A `.local.toml` beside either overrides it for one machine and is kept out of git.

The tools file (`.claude/research-tools.md`) names the commands a project uses to measure, verify and edit its code, under four headings the pipeline stages look for: Design Rules, Measurement, Verification and Mechanical Edits. The stages read the file instead of assuming particular tools, so a project that doesn't use the refactoring commands can still run the pipeline.

## Repository layout

| Path | Contents |
| :--- | :--- |
| `refactor/` | The refactoring package: `reading/` (questions about the code), `editing/` (commands that rewrite it), `reporting/` (searches and measurements) |
| `bin/` | The checks, hook scripts and worker runners |
| `lib/` | Settings readers shared by the scripts |
| `hooks/` | Claude Code hook definitions |
| `skills/`, `commands/` | Pipeline stages and slash commands |
| `analyst/` | The analysis agent's brief, procedure and prompt templates |
| `rules/` | Design rules, procedures and the analysis method given to the agent |
| `treeval/` | The evaluation package |
| `flows/` | The flow definition for a flow runner |
| `codebox_core/` | Settings and CMake discovery shared by the Python packages |

`REFACTORING.md` documents each refactoring command and setting in full, and `CLAUDE.md` describes the refactoring package's internals.
