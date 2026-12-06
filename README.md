# CodeBox

CodeBox is a Claude Code plugin for working on large C++ projects with AI agents. It does three things:

- **Refactoring commands.** `refactor.*` commands extract, inline, rename and rewrite C++ code using clang and tree-sitter, so structural changes are made by a tool rather than by hand.
- **Checks on every change.** Each edit the agent makes is checked against the project's own design and readability rules, and the agent is held until the problems are fixed.
- **A research pipeline.** A second agent audits the code or researches a question, Claude reviews its report and corrects it, turns what holds up into a step-by-step proposal, and builds the proposal once you approve it.

Each project keeps its own rules, settings and reports. The plugin only provides the tools.

## Install

```bash
claude plugin marketplace add EliBaumgardner/CodeBox
claude plugin install codebox@codebox --scope user
pip install -e CodeBox    # from a clone, for the refactor.* commands
```

Then run `/codebox:init` in your project. It reads your CMake build and writes the project's settings.

## Requirements

- Python 3.11 or later, and git
- For the refactoring commands: LLVM (`clangd`, `clang-query`, `clang-tidy`, `libclang`), `tree_sitter` with `tree_sitter_cpp`, and a `compile_commands.json` from your build
- For the research pipeline: the `claude` CLI, plus an analysis agent (`agy` by default, or `gemini` or `claude`)

## Using it

- `/codebox:research <subject>` runs the whole pipeline in the background: analysis, review, then proposal.
- `/codebox:review`, `/codebox:propose` and `/codebox:implement` run one stage at a time.
- `/codebox:feature <description>` writes up a new feature for you to confirm, then plans it.
- `/codebox:refactor-init` sets up the refactoring commands and checks for a project.
- `refactor.help` lists the refactoring commands, and `refactor.help <command>` explains one.

Reports, proposals and feature plans are written as Markdown under the project's `.claude/context/` folder.

## Configuration

A project's settings live in `.claude/research.toml` (the pipeline) and `.claude/refactor.toml` (the refactoring commands and checks). A `.local.toml` file beside either one overrides it for one machine. The checks only run in a project whose `refactor.toml` turns them on.

## More

- `REFACTORING.md` describes every refactoring command, setting and check.
- `CLAUDE.md` describes how the plugin's code is laid out.
