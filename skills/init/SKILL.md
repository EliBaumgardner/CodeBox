---
name: init
description: Set up CodeBox in the current project in one pass — create the context folders, write .claude/research.toml from the configured build, and draft and write the analyst profile and the research tools file from the codebase — then report once. Use when the user runs /codebox:init or asks to set CodeBox up in a project.
disable-model-invocation: true
allowed-tools: Bash(research-init)
---

# /init — set CodeBox up in this project

Setup runs start to finish without stopping for approval; the owner reviews the one report at the end. Nothing that already exists is overwritten — a file already there is reported, and left for the owner.

## 1. Create what can be detected

Run `research-init` from the project root with the Bash tool. It:

- creates the context folders: `.claude/context/Analysis/{Unreviewed,Reviewed}/{ProgramAudits,ResearchReports}/` `.claude/context/Proposals/{Unimplemented,Implemented}/` and `.claude/context/Features/{FeatureDescriptions,TechnicalImplementation}/`;
- writes `.claude/research.toml`, with `build_dir`, `build_trees`, `build_target` and `[test_targets]` read off the CMake trees already configured in the project (it never configures one);
- adds `.claude/research.local.toml` to `.gitignore`, unless git already ignores it;
- creates skeletons for the analyst profile (`analyst_profile`, default `.analyst/profile.md`) and the research tools file (`tools_file`, default `.claude/research-tools.md`);
- reports missing tools, and a `python3` too old to read the config.

## 2. Fill in the skeletons

Only files `research-init` reported as **created** are filled in. Read the codebase, its CLAUDE.md and its build files, then write each one directly:

- **The analyst profile** — each section of the skeleton, from what the code and CLAUDE.md actually say. Leave a section out rather than guess.
- **The research tools file** — its four sections, from the tools the project really has: what its CLAUDE.md names, what is on `PATH` (read each tool's own help, such as `refactor.help`, rather than recalling it), and any rules files those tools inject. The skills name no tool themselves; this file is where the project names them.
  - **Design Rules** — where the project's rules beyond CLAUDE.md live, how an agent outside Claude prints them, and a short summary of them.
  - **Measurement** — read-only commands for size, duplication and structure, and how to read their output.
  - **Verification** — the checks every changed file is run through.
  - **Mechanical Edits** — the commands that extract, inline, rename or rewrite; say that the analysis agent never runs them.
  - Leave a section empty, with one line saying the project has nothing for it, rather than invent a tool.

If `build_target` was chosen from several candidates, check the choice against the project's CLAUDE.md or build notes (a documented fastest full-link target wins) and correct `.claude/research.toml` if they disagree.

## 3. Report once

Under headers: what was created and what already existed; the build target and test targets written, and from which candidates; a short outline of each drafted file, section by section; what the owner may want to change (for example `[pipeline]` models, or a per-machine override in `.claude/research.local.toml`); and missing tools with how to install them. Say that the research pipeline runs as `/codebox:research <subject>`.
