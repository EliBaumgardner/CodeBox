# CodeBox

CodeBox is a Claude Code plugin for working on large C++ codebases with AI agents. Agents left to themselves tend to restructure C++ by copying and pasting, drift from a project's conventions, and present guesses about the code as findings. CodeBox counters this in three ways. It provides refactoring commands that make structural changes with compiler tooling, it adds hooks that check edits against the project's own rules, and it runs a research pipeline in which one agent's analysis is checked by another before anything is built.

The plugin carries tools and procedures only. Each project keeps its own rules, settings, reports and plans, and CodeBox creates the folders for them.

[codebox-rs](https://github.com/EliBaumgardner/codebox-rs) is a standalone Rust agent that calls these refactoring commands as tools.

## Refactoring commands

The `refactor.*` commands are a Python package that installs on your `PATH`. Each one does a single structural job that would otherwise be done by hand:

| Command | What it does |
| :--- | :--- |
| `refactor.encap` | Lifts a selected block into a new function, working out its parameters and return value |
| `refactor.decap` | Dissolves a function into its call sites, and deletes it once nothing calls it |
| `refactor.replace` | Renames variables: you retype a line with the new names, and clangd carries the rename to the other uses |
| `refactor.rewrite` | Structural search and replace with placeholders, e.g. `'($T) $X'` to `'static_cast<$T>($X)'` |
| `refactor.edit` | Applies a batch of exact text edits across files, all or nothing |
| `refactor.order` | Puts a class's definitions in the `.cpp` in the order its header declares them |
| `refactor.find` | Queries the code by condition, e.g. functions over 80 lines, or repeated code with the same shape under different names |
| `refactor.smell` | Reports one-line forwarding functions, accessors that hand out private fields, and raw pointers |
| `refactor.undo` | Puts the last change back |

Several clang tools sit underneath, each used where it fits. `clangd` resolves which symbol a name refers to, so a rename doesn't catch an unrelated variable with the same spelling. `libclang` answers questions about types and about where a jump inside a block lands, which decides whether a block can be lifted out safely. `clang-query` matches patterns in the syntax tree for `smell`, and `tree-sitter` gives a fast parse for scanning and structural matching.

The commands that change code build the project afterwards, along with the test targets of any test file they touched. If the build fails, they restore the files as they were. Undo history is kept in `~/.cache/refactor-tools/`, outside the repository. `REFACTORING.md` covers each command in detail.

## Rule checks

A project writes its design rules down, and CodeBox checks edits against them while the agent works:

- When a session starts, the rules are given to the agent to read.
- Before an edit is applied, `refactor-gate.sh` refuses one that moves an existing function body into a new function by hand, or that deletes a definition while call sites remain. In both cases a refactoring command is the right tool.
- After an edit, `design-rules.sh` and `readability.sh` check the lines that changed. They cover the project's own rules plus general limits, such as function length, the number of helper parameters, and keeping definitions in header order. Each finding comes with the command that reproduces it.

The checks are off until a project turns them on with a `[gates]` table in `.claude/refactor.toml`, and `/codebox:refactor-init` writes that file from the project's CMake build. `flows/codebox.json` describes the same checks in a form that an external flow runner can sequence, for setups that want finer control over when each one runs.

## Research pipeline

The pipeline turns a question about the code into an approved, built change, with a review step that catches wrong claims before they become work:

1. **Analysis.** An analysis agent audits part of the codebase or researches a question and writes a report of claims, each with a file and line. Antigravity (`agy`) is the default, and Gemini CLI or Claude can be used instead.
2. **Review.** Claude checks each claim against the current code, corrects or strikes the ones that don't hold, and files the corrected report. Line numbers drift and some claims turn out wrong, so nothing is built from an unreviewed report.
3. **Proposal.** What survives review becomes a numbered plan, with the decisions that need the project owner listed separately.
4. **Implementation.** Once the owner approves the plan and answers those decisions, `/codebox:implement` checks the plan against the code as it is now and builds it step by step.

`/codebox:research <subject>` runs the first three stages in the background, and each stage also has its own command. New features take a different entry point: `/codebox:feature` writes a description for the owner to confirm, then a technical plan for `implement`. `/codebox:second-opinion` reviews a report in a fresh agent with none of the current session's context, so the session that wrote a report isn't the one grading it.

For a single question, `/codebox:inquiry` and `/codebox:analyst` send one part of it to a background agent. An inquiry collects facts against stated criteria (for example, all callers of a function), while the analyst gives an independent judgement. Their output stays in a scratch folder outside the repository.

Reports, proposals and feature plans are Markdown files under the project's `.claude/context/`.

## Measuring the agent

`treeval/` keeps a ledger of how the agents perform. Each review verdict and each delegated build is recorded, and failures can be traced back to the brief, rule or route that produced them. The ledger can also replay earlier prompts against the current version of the plugin, which gives a regression test for changes to the agent setup itself.

## Install

```bash
claude plugin marketplace add EliBaumgardner/CodeBox
claude plugin install codebox@codebox --scope user
pip install -e CodeBox    # from a clone; installs the refactor.* commands
```

Then run `/codebox:init` in your project. It reads the CMake build trees already configured there, writes `.claude/research.toml`, and drafts the analyst profile and tools file from the codebase.

Requirements:

- Python 3.11 or later, and git
- For the refactoring commands: LLVM (`clangd`, `clang-query`, `clang-tidy`, `libclang`), `tree_sitter` with `tree_sitter_cpp`, and a `compile_commands.json` from the project's build
- For the pipeline: the `claude` CLI, and the analysis agent you choose

## Configuration

A project keeps its settings in two files. `.claude/research.toml` configures the pipeline: build directory and target, test targets, which analysis agent and models to use, and fallbacks for when a model is out of quota. `.claude/refactor.toml` configures the refactoring commands and the checks: source and test folders, build trees, and the `[gates]` table. A `.local.toml` beside either file overrides it for one machine and is kept out of git.

The tools file (`.claude/research-tools.md`) names the commands the project uses to measure, verify and edit its code. The pipeline stages read it instead of assuming particular tools, so a project that doesn't use the refactoring commands can still run the pipeline.

## Repository layout

| Path | Contents |
| :--- | :--- |
| `refactor/` | The refactoring commands (Python package; `pyproject.toml` at the root) |
| `bin/` | The check scripts, hook helpers and pipeline runners |
| `hooks/` | The Claude Code hook definitions |
| `skills/`, `commands/` | The pipeline stages and slash commands |
| `analyst/` | Briefs and prompt templates for the analysis agent |
| `rules/` | The general rules given to the agent at session start |
| `treeval/` | The evaluation ledger and replay tools |
| `flows/` | The flow definition for an external runner |

`CLAUDE.md` describes the refactoring package's internals.
