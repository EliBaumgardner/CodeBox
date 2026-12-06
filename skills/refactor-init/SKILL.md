---
name: refactor-init
description: Set the refactoring suite up in the current project — write .claude/refactor.toml from the source tree and the configured CMake build, choose whether the design-rule gates run, and keep refactor.local.toml out of git. Use when the user runs /codebox:refactor-init or asks to set the refactor tools up in a project.
disable-model-invocation: true
allowed-tools: Bash(refactor.init), Bash(refactor.init --gates), AskUserQuestion
---

# /refactor-init — set the refactoring suite up in this project

## 1. Ask one question

Ask whether the design-rule, readability and deep-pass gates should run in this project (AskUserQuestion). Recommend on for a C++ project the owner means to hold to the Key Design Rules, off for one they only want the commands in. If `.claude/refactor.toml` already exists and has a `[gates]` table, skip the question: the gates are already on.

## 2. Run it

From the project root, run `refactor.init --gates` if they want the gates, otherwise `refactor.init`. It detects everything itself and never overwrites an existing config:

- `sources` and `edit_roots` from the directories that exist (`Source`, `src`, ... and `Tests`, `tests`, ...);
- `build_trees` from every directory with a `CMakeCache.txt`, debug first, and `build_dir` as the first of them — build trees are only ever read, never configured;
- `build_target` from the targets the top-level CMakeLists declares: a JUCE `_Standalone` if there is one, else the target named after the project, else the first declared;
- `[test_targets]` from the targets CTest runs, keyed by the tests directory;
- `.claude/refactor.local.toml` added to `.gitignore`, unless git already ignores it.

The undo history lives in the user's cache (`~/.cache/refactor-tools/`), never in the project.

## 3. Report

Show the output as it came. If it names several build-target candidates, say which one was chosen and why, and that `build_target` is one edit away. If no CMake tree was found, say that edits are not build-verified until one is configured and `build_target` is set.

Say what belongs where: `refactor.toml` holds the project's decisions — build targets and `[gates]` (`core_purpose_api`, `kept_small_classes`, `[[gates.checks]]`) — and is committed with the code it describes; `refactor.local.toml` overrides it key by key for one person or one machine (a different `build_dir`, `gates_dir`, a `[gates.deep]` trigger) and stays out of git.
