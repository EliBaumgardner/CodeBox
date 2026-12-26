---
name: implement
description: Implement an approved proposal from .claude/context/Proposals/Unimplemented, or an approved feature plan from .claude/context/Features/TechnicalImplementation — a quick drift check against HEAD, then carry out its plan step by step, and file the finished proposal under Proposals/Implemented. Use when the user runs /implement or asks to implement a proposal.
argument-hint: "[proposal file name]"
---

# /implement — build a proposal

A proposal is the plan; this skill is the only place it becomes code. Its job is implementation. The analysis was verified by `/review` and the plan was built on that by `/propose` against the code, with the API surface, invariants and rule checks already worked out, so none of that is redone here. The only check before building is whether the code has moved since the proposal was written.

Arguments: `$ARGUMENTS`

## 0. Pick the proposal

- Proposals waiting to be built live in `.claude/context/Proposals/Unimplemented/`. Finished ones live in `.claude/context/Proposals/Implemented/` and are never implemented again.
- A feature's technical implementation, written by `/feature` in `.claude/context/Features/TechnicalImplementation/`, is a proposal too, built the same way. It stays in that folder for good; its Status line, not its folder, records that it is finished, and one whose Status is `Implemented` is never implemented again.
- If `$ARGUMENTS` names a proposal or a feature, use it. If it is empty, list the files in `Unimplemented/` and the technical implementations whose Status is not `Implemented`, with their Status line and title, and ask which to implement.
- If the named proposal is in `Implemented/`, or the named feature's Status is `Implemented`, say so and stop.
- A feature's plan builds only from a description whose Status is `Confirmed`. If it is still `Draft`, say so and stop.
- A `.claude/research.local.toml`, if present, overrides `.claude/research.toml` key by key for this machine; read both.
- Read the whole proposal before anything else, then the project's tools file (`tools_file` in `.claude/research.toml`, default `.claude/research-tools.md`), if it keeps one: its *Design Rules*, *Verification* and *Mechanical Edits* sections govern generation.
- Its **Decisions for the Owner** must be settled before generation. A proposal whose Status is `Approved` has accepted every recommendation the owner did not answer otherwise, so apply those and ask nothing. If the proposal is not yet approved and decisions are open, ask them now as questions (AskUserQuestion, one per decision, the proposal's recommendation first) and record the answers under that section.

## 1. Drift check

Do this yourself, inline — no subagent, no re-audit of the analysis, the API surface or the plan's soundness.

- Run `git log --oneline <written-at>..HEAD -- <files the plan touches>` (and `git status --short` on the same files).
- If nothing touched them, go straight to generation.
- If something did, re-read only the `file:line` locations the plan's steps edit in those files. If they still say what the plan expects (a moved line number is fine), note the new locations and continue. If the code the plan depends on has changed shape, tell the owner what changed and ask whether to adjust the step or send it back to `/propose`.
- Whatever the log says, check each step's stated gain against the lines it edits: the members it bundles are handled as one unit, the duplication it removes is there, the caller it simplifies exists. A step whose gain those lines do not show is a mismatch, not drift to build through: say which step, what the code shows, and ask whether to drop it.

Add `> Built from <commit>; drift: none | <one-line summary>` under the proposal's header.

## 2. Generation

Set the proposal's Status line to `In progress`. Then, for each step of the Plan, in order:

1. **Explain before editing** — state the step's goal, the exact changes, and its behaviour delta, in a few lines. Do not edit until that is said.
2. **Make the changes** — extracts, inlines, renames and multi-site rewrites go through the commands the tools file lists under *Mechanical Edits*, as the step names them; never by hand when the tools file has a command for it. Every new source file is registered with the build (for CMake, listed in `CMakeLists.txt`). The project's design rules — CLAUDE.md's and the tools file's *Design Rules* — bind every line.
3. **Build** — the step's only check is that the `build_target` still builds, so a commit per step compiles. A `refactor.*` command run with `--build` already did that; otherwise build once into the project's existing build trees (`build_trees`), never a new one. Add the test the step names, but do not build or run the `[test_targets]` or the tools file's *Verification* checks here.
4. **Stop on surprise** — if the code does not match what the plan said, the build fails for a reason the step did not predict, or a step would need a rule deviation, stop and ask. If a `refactor.*` command gives wrong output, stop and report it as a defect in that command; do not redo the step another way. Do not improvise a different fix, and do not flag a deviation in your report in place of asking.
5. **Note the step** — what changed (`file:line`) and the manual or visual check the step lists, which only the owner runs. Gather these for the report rather than stopping to report each step.

### Delegated steps

When `implement_writer` is set under `[pipeline]`, a step may be written by that agent instead of by you, and you judge its work. When it is empty, skip this section.

- **Which steps.** Delegate a step only when its edits are fully named (file, function, change), it needs no design choice, and tests can pin its behaviour. Build it yourself when it touches real-time or threading code, ownership, constructor parameters, or anything where a call site's meaning has to be judged. A step's `Writer: claude` or `Writer: delegate` line in the proposal settles it, and its `Files:` line names the files it owns. While a delegated step has neither a run nor a decline in the log, the flow's delegate gate refuses your own edits to its files (not to `Tests/`, and not to a file a `Writer: claude` step of the same plan also lists). If reading the code shows the step cannot be delegated after all (no test can fail first, or the edits need a design choice), record why with `delegate-step.sh --decline <plan>#<N> "<reason>"`, where `<plan>` is the plan's file name without `.md`, and build it yourself.
- **Tests are yours.** Write the step's tests yourself, register them with the build, and run them to show they fail on the current code. A step with no test that fails first is not delegated. The writer never writes, edits or deletes a test, and the brief never asks it to. A test written to steer the writer is not kept for that alone: after the verdict, keep the ones the project's own test rule keeps and delete the rest.
- **Brief.** Write the brief to the scratchpad. Its first line is `Step: <plan>#<N>`, which the log records and the delegate gate reads. Then give the goal, a `## Edit list` section, the tests by name and the behaviour to preserve. List every editable file under that heading, one row per target in the form `path | symbol | new lines | change`. Include new files and build registration. Put read-only context under a separate heading. The runner checks these paths against the initial snapshot after every round. Legacy prose lists still require manual review. For every file, setting or service the step's code reads, the brief says what happens when it is missing, unreadable or malformed (stop with a message, or skip and why): a writer left to choose swallows the error, and the code then answers wrongly without a sign.
- **Run.** Run `"${CLAUDE_PLUGIN_ROOT}/skills/implement/delegate-step.sh" <brief>` in the background (a run can outlast the Bash timeout) and wait for it to finish. It snapshots `Source/`, `Tests/` and `CMakeLists.txt` and runs the writer with `CODEBOX_DELEGATE` set, so the flow's guard denies any edit to `Tests/`. Then it builds, runs the tests and the design-rule and readability gates on what the writer added, and sends failures back to the writer at most twice. Exit codes: 0 passed; 1 gates still failing (changes left in place); 3 the writer touched `Tests/` (everything restored); 4 it wrote outside the guarded paths; 5 it changed nothing. Exit 6 means the diff fell outside the edit list or the snapshot comparison failed. Inspect the saved starting files and the changes before continuing. The runner leaves them intact. Exit 7 means agy is out of quota on every model (`bin/agy-run` exits 75 and says until when): its run row releases the step, so build the step yourself at once, from the brief, and never stop to wait for the reset or to ask the owner.
- **Review.** Start from the summary's review leads: every constant the writer added or changed, and every function it edited that the brief does not name. A writer that cannot make a test pass tends to change something the brief never asked for (a limit, a neighbouring function) rather than stop, and the file check cannot distinguish edits within the same file. Then, on a pass, read only the diff of the files the summary lists, for what the tests and gates cannot see: what each call site means, ownership, threading, and any behaviour change the step did not ask for. Read further only where the diff reaches.
- **Verdict.** Record it with `delegate-step.sh --verdict <run> accepted|revised|rejected "<note>" [cause]`. Revised means you fixed the writer's code yourself. Rejected means `delegate-step.sh --restore <run>`, then build the step yourself. On revised or rejected, give the cause: `context` (the brief lacked a fact the project holds), `misread` (it misread the code it had), `coverage` (it examined only part of the set or of the code path that decides the result), `invented` (it used code or APIs that do not exist), `scope` (it changed what the brief did not ask for), `reasoning` (facts right, change wrong), `tooling` (a gate or tool misled it) or `noise` (quota, crash, a flaky test). The verdict also goes to the eval ledger as a `builder:<model>` row, and an accepted or revised run's added lines are fingerprinted so a re-edit within the post-fix window shows up later. A revised or rejected verdict is a failure the Stop's realign tree holds the turn for: run `/codebox:realign`. The log (`delegation_log`) and the ledger are how the owner judges whether delegating pays.
- **Notes.** Record each delegated step's run id, result and verdict in the proposal's Implementation Notes.

Run the steps one after another without pausing, unless one is blocked. A step's reading is one batched command, not a series of small reads. Never commit unless asked; when asked to commit per step, commit after the step's build.

When every step is built, verify once over the whole change: build and run the `[test_targets]` named in `.claude/research.toml` (in its `build_dir`) and run the tools file's *Verification* checks on every changed file. Where the project's hooks already run these when the turn ends, leave them to the hooks rather than running them twice.

## 3. File the proposal

When every step is done and verified:

- set the Status line to `Implemented`, and add `> Implemented <YYYY-MM-DD> at <commit or "uncommitted">.` under it;
- add an `## Implementation Notes` section at the end: per step, what was built, where it differed from the plan and why, and the manual checks still owed;
- move the file from `Proposals/Unimplemented/` to `Proposals/Implemented/` — it is removed from `Unimplemented/`, not copied. A feature's technical implementation is not moved; its Status line is the record;
- if the proposal resolves an entry in the project's issues file, mark it resolved there, citing the proposal.

If the work stops part-way, the proposal stays in `Unimplemented/` with Status `In progress` and an `## Implementation Notes` section recording which steps are done, so the next `/implement` resumes at the first unfinished step (the drift check covers only the remaining steps).

## 4. Report back

Under headers: the drift check's result, each step's result, the end-of-work tests and gates as they ran, the manual and visual checks the owner still needs to do, where the proposal was filed, and the total added/removed line tally.
