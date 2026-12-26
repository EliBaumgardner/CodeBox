---
name: realign
description: After a worker fails - a refuted or missed claim in a review of the analysis agent or a research subagent, a revised or rejected delegated build, a post-merge fix, an overturned refutation, an owner turn Claude labelled 0 - diagnose why, change the system that produced the failure (its brief, profile, required steps, route or tool), replay the failing case to confirm the change fixes it, and leave the change to be re-evaluated on the rows that follow. Use when the Stop's realign tree holds a turn, when the user runs /realign, or when the eval line reports failures unaligned.
argument-hint: "[on | off | status | subject prefix or alignment id]"
---

# /realign — change the system after a worker's failure, and confirm the change

A failure in the eval ledger is evidence about the system that produced it, not only about one output. This skill turns a failure into a change of that system and then tests the change twice: once offline, by replaying the failing case, and once online, on the rows the worker earns afterwards. The ledger and its commands are `"${CLAUDE_PLUGIN_ROOT}/bin/tree-eval" ledger` and `tree-eval align`; run them from the project root.

Arguments: `$ARGUMENTS`

## 0. The switch

When the arguments are `on`, `off` or `status`, run `"${CLAUDE_PLUGIN_ROOT}/bin/tree-eval" realign <argument>` from the project root (no argument for `status`), report its one line, and stop: nothing below runs. The switch is `[evals] realign` in `.claude/research.local.toml`, so it is per machine and takes effect on the next prompt with no restart. Switching realignment off disables automatic repair prompts. Turn grading stays enabled independently. Set `grading = false` under `[evals]` to silence both `label-turn ask` and `label-turn check`. Replays always suppress those prompts. Ledger rows already filed stay, and `/realign` with any other argument still runs the steps below by hand.

## 1. Collect the failures

- `tree-eval ledger failures --unaligned [--subject <prefix>]` lists them: row id, subject (`analyst:`, `worker:`, `builder:`, `coordinator:`, `orchestrator:`), kind, label, severity, cause and where.
- An `orchestrator:claude` `turn` row labelled 0 is Claude's own failure on an owner's prompt, filed by `label-turn file` with a cause and a note. Its evidence is the note, the owner's next message and the turn's record: the prompt row in the session-data hub (`per-prompt/by-session/<session>.jsonl`, row id `<session>-<index>`) and the turn record under `treejev-turn-records/`, which keeps each tree's path, state and effects. Diagnose it as a system failure first: a tree that routed the prompt wrong, an instruction that never reached Claude, a gate that held too late, a missing tool. Only when the system gave the right route and instructions is the change in what Claude is told (a directive, a rule, a skill step). A turn cut by the owner, a usage limit or a compaction is noise and is waived.
- `tree-eval align status` lists earlier alignments. Check the subject, original failure key and recorded exposure before calling a later failure a recurrence.
- Group the failures by subject, cause and specific failure mechanism. One alignment answers one group; never one per row.

## 2. Diagnose

Read each failure's evidence before deciding anything: the reviewed report's ledger row and correction, or the delegated run's diff and review leads (`delegate-step.sh --leads <run>`). Fix a cause that was recorded wrong with `tree-eval ledger add ... --supersedes <id>`.

A cause is a claim about the failure and is settled the way *How to Analyse* settles a behavioural claim: by reproducing it, before a cause is filed, refiled or acted on. When a tool, tree or check took part in the failing case (it judged, routed, held or measured it), run it on the smallest input whose right result you know, one that should pass and one that should fail. A tool that gets that wrong is the cause (`tooling`), whatever the worker also did; only a tool that gets it right leaves the cause with the worker.

Before any cause is filed, ask of every hold, gate, check or trigger that took part in the failing case what it is for, and whether its test is a fact about that purpose or a fact about the process. A gate that asks whether a worker ran, a tree ran, a command was issued, a file was touched, a count or size was reached or a word appeared is a proxy: it fires on every case where the process was not needed and says nothing about the cases where the work was wrong. A gate tests the principle when it judges the work itself - the answer rests on every site it names, the code builds to the owner's stated model, the diff meets the design rules. The failure of a proxy belongs to the gate, never to the worker it held or passed, and is answered by removing the proxy and putting the principle where the decision is made, never by tuning its threshold, widening its exemptions or adding the failing case. The first node of `realign_plan` asks this.

Then run the agent-run tree `realign_plan` (`mcp__treejev__treejev_evaluate` with `tree_id` `realign_plan`) with state:
- `subject`: the worker, as the ledger names it
- `failures`: each failure in one line: what it claimed or changed, what was true, and where
- `cause`: the cause the group shares
- `recurred`: `yes` when `tree-eval align status` shows an alignment for this subject and cause that did not stop it, `no` otherwise

Its action says what level the change belongs at. Follow it.

## 3. Change the system

The change goes into what the worker reads or runs, never into a list of its past mistakes.

- **Never add the failures as examples** to a brief, a profile or a tree ("do not claim X again"). A reviewer trained on its labels learns the labels, not the context behind them. Give it the fact, the step or the tool that would have let it see the truth itself, stated as a fact about the project.
- **Fix the class, not the case.** The change must stop every failure of this kind, and the failures in the group are examples of it.
- **Put the principle where the decision is made.** Find the tree node that decides whether the work needs the mechanism and give it the premise it was missing (a question that is general knowledge has no material to collect, so nothing is handed to a worker); judge the work on what it rests on by the checks that read it (`answer_check`, the design-rule and readability gates, a test). A step in `flows/` whose input only counts what the agent did is removed together with the tree it ran and with the `owed` effects that point at it, not tuned.
- **Where changes go:** the analysis agent's brief (`analyst/ANALYST.md` in codebox) or the project profile (`analyst_profile`); the delegation brief rules in `skills/implement/SKILL.md` and the checks in `delegate-step.sh`; the model or route in `.claude/research.toml` (`analyst_model`, `implement_writer_model`) or the `delegate_build` tree; the tool that misled the worker; the review skill, when the coordinator was wrong. A change to codebox bumps `version` in its `plugin.json`.
- A change to how the worker is routed or which model runs it is made in the same turn, like every other change here, and named in the report; the owner is not asked first. The orchestrator's own model is the session's, so its route is changed by passing the judgement that failed through a check tree the engine judges, as `realign_plan`'s route actions say. Realignment runs whenever the Stop's realign tree holds, without waiting for the owner to ask for it.
- **Noise** is waived, not aligned: `tree-eval align open --subject <s> --failures <ids> --cause noise --waive "<reason>"`.

## 4. Open the alignment

`tree-eval align open --subject <s> --failures <ids or all> --cause <cause> --mechanism <exposure> --finding <failure-key> --change "<what changed, in a few short sentences, one point to a sentence>" --files <changed files, comma-separated> --replay "<how the failing case is replayed>"`

Choose a stable exposure such as `tree:answer_check` or `step:reply-paths` and a specific failure key such as `bad-revision-citation`. Group only failures of this mechanism. Use explicit row ids when one cause covers more than one mechanism. Turn grades capture the original start time and executed trees and steps from the matching history record. Use `label-turn file ... --finding <failure-key>` on a matching failure. For other measured work supply `--started-at <RFC3339> --exposure <exposure>` on `ledger add` from the actual execution log. Omit uncertain exposure. Missing evidence cannot support an online comparison.

## 5. Replay the failing case

The replay runs the changed system on the same input that failed, at the same commit, in the session scratchpad, never in the repository.

- **Analysis agent or a research subagent:** rerun it on the failed claims' part of the Subject, through `/codebox:analyst` or the same worker type, with the changed brief, at the commit the review was made at (a scratch worktree), and check each failed claim's area.
- **Builder:** rerun `delegate-step.sh` on the same brief in a scratch copy at the run's starting commit, with `cmake-build-debug/` excluded in `.git/info/exclude` and nothing installed, and review the result as `/implement` does.
- **Coordinator:** re-review the overturned claim with the changed review method.
- **The orchestrator on an owner's prompt** (a `turn` row labelled 0, or a change to the flow, a tree, a rule or a skill meant to fix one): build a suite with `tree-eval replay suite`, and replay the failing prompt and a few prompts the same change could reach with `tree-eval replay run --split dev --arm current --task <unit>`, once per `--task` (the failure row's `unit`, `turn-<session>-<turn>`, or a prompt row id), which puts back the commit, the uncommitted work and the conversation the prompt arrived with. Use only `dev` tasks: if the failing prompt's session is in `test`, preserve it and leave the repair unconfirmed. The `test` split is run once per change, with `--final`, after the change is settled, and its result is never used to shape the change, so a change that fixes the failing prompt by breaking others shows up there. A tree-only change is replayed first with `tree-eval replay trees --tree <id>`, which reruns the tree on the states its past runs recorded.

Use `tree-eval align replay <alignment> <row-id> fixed --evidence <results.jsonl>` for each repaired case. Replay an independent previously successful case of the same subject, then use its original row id and `held --evidence <results.jsonl>`. Keep original and protected cases distinct. Use `repeated` or `broke` for failures. Never write a positive result by hand.

The replay runner emits a JSON line per attempt with `unit`, `pass` and `error`. For other workers use the corresponding verification output with the original row id or unit. All attempts for the unit in that file must pass without errors. Keep the file with the run. The ledger records its path and SHA-256. Missing evidence leaves the repair unconfirmed.

Recorded runs require the original project snapshot, setup and matching tool revisions, patches and installed runtime. Current runs check their pinned environment before and after each attempt. Do not substitute a current run for a recorded comparison. A historical draft path alone is unverifiable. Optional local draft retention uses `TREEJEV_REPLAY_DRAFTS` set to an absolute private directory outside the repository in both processes. Sensitive matches are omitted. Restrict retention to material suitable for local storage.

If any replay is `repeated` or `broke`, the change failed: revert it, record `tree-eval align revert <alignment> --note "<why>"`, and go back to step 2 with what the replay showed.

## 6. Re-evaluation

After every target is verified and at least one protected success holds, compare the first `min_n` distinct later observations of the same subject and exposure against the scoped baseline. Use the time the request started. Noise, missing times and replay grades are excluded. Both samples need at least `min_n` observations. A 95% Wilson interval entirely above or below the baseline interval gives `improved` or `regressed`. Overlap or missing comparison evidence gives `inconclusive`. A recurrence requires a matching failure key. Treat these as monitoring results. Use independent paired tests for promotion decisions.

The Stop line shows alignments still under evaluation, and any that regressed or failed replay.

## 7. Report back

Two parts, short. First an overview of a few lines: what failed, what the change does, whether the replays fixed it, and what is left to reach the goal. Then the changes, one bullet each, naming the file, the function, section or setting, and the concrete change, and for each group the failure it answers: what the worker claimed and what was true. Every reference must stand on its own, never a category ("the briefs", "the scripts") or a label in place of the thing. Leave out tables of every row and per-row inventories unless asked.
