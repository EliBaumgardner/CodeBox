---
name: research
description: Run the whole research pipeline on one subject in the background — the analysis agent writes the audit or research report, Claude reviews it (/review), then turns what survives into a proposal (/propose). Use when the user runs /research <subject>.
argument-hint: "[--tier <name>] <subject>"
disable-model-invocation: true
allowed-tools: Bash(*/skills/research/run-pipeline.sh *)
---

# /research — analyze, review and propose in one background run

Subject: `$ARGUMENTS`

This skill conducts the three stages of the codebox pipeline (see the plugin's README). It does not do any stage itself. `run-pipeline.sh`, next to this file, runs each stage as its own process, so each one reads only what the stage before it filed:

1. The analysis agent (`analyst` and `analyst_model` under `[pipeline]` in `.claude/research.toml`; by default `agy` on `gemini-4-hydrogen-high`; `/codebox:analyst` runs the same agent on one question into a scratch folder; on agy a model out of quota hands the call to `agy_fallback_model` until its reset time passes) runs the prompt from the plugin's `analyst/analyze.toml`, with the subject, the analyst brief (`analyst/ANALYST.md`), *How to Analyse* (`rules/analysis.md`), the project profile (`analyst_profile`, default `.analyst/profile.md`), the project's tools file (`tools_file`, default `.claude/research-tools.md`) and the analysis skill (`analyst/analysis/SKILL.md`) filled in, since the analyst tools do not read `.toml` commands the same way, and writes one new report into `Analysis/Unreviewed/`. The script creates any missing context folder first, and stops if the project has no profile.

   The report's shape is corrected, not fatal. The script counts every new `.md` under `Unreviewed/` except `tracker.md`. A report saved outside `ProgramAudits/` and `ResearchReports/` is moved into the folder its `> Type:` line names. Anything still wrong, such as no report, more than one, no verbatim subject, no Subject Ledger or no Claims section, goes back to the same analysis agent with `analyst/correct.toml`, which asks it to merge, move or complete the files without redoing the research. It does this at most twice, logging each round as `correction N/2` with `analyze-correction-N.log`, and stops only if the problem outlasts both.
   Every stage holds the same standard (*How to Analyse*, `rules/analysis.md`, *The project's rules*). The model invariants are hard constraints. The design and style rules are readability heuristics with reasons: an idea is judged by what a rule protects, not by its wording, and a rule that is out of date is argued for updating rather than quoted. When the subject proposes an idea or names a criterion, it is applied where it gives the most value by that criterion.
2. `claude -p "/codebox:review <that report>"` on `review_model` — files the reviewed report in `Analysis/Reviewed/` and deletes the original.
3. `claude -p "/codebox:propose <the reviewed report>"` on `propose_model` — writes the proposal(s) into `Proposals/Unimplemented/`.

Between stages the script checks that the stage wrote where it should and nowhere else. `git status` outside the pipeline's own folders (`.claude/context/Analysis/` and `.claude/context/Proposals/`, which a project may commit) must be unchanged, and the analysis agent may touch nothing under `.claude/` or the profile's folder outside `Unreviewed/`. Those write guards are not corrected: a stage that writes outside its folder, or an analysis agent that removes a report already in `Unreviewed/`, stops the run. On any failure it stops and reverts nothing. One subject per run; the pipeline never loops.

## 1. Launch

- If `$ARGUMENTS` is empty, ask for a subject and stop. Do not pick one.
- If the subject designs or judges the agent system itself (the TreeJev trees and flow, the gates, the rules, this pipeline, the eval ledger and realignment), it is the orchestrator's work, not the analysis agent's: do not launch it. Say so in one line and answer it in the turn as a research question, sending `/codebox:inquiry` only the parts a measurement or a code read settles, since gathering those facts is collection, not judgement.
- Run it with the Bash tool, `run_in_background: true`, from the project root:

  ```bash
  "${CLAUDE_PLUGIN_ROOT}/skills/research/run-pipeline.sh" <subject, quoted>
  ```

- `--tier <name>` before the subject runs all three stages on the models of the `[tiers.<name>]` table in `.claude/research.toml` (its keys replace the `[pipeline]` keys of the same name for this run); with no flag the `[pipeline]` settings apply, and an unknown name exits 2. Pass it only when the owner names a tier or the subject is open-ended in a strict domain; the deep tier spends the Claude subscription on all three stages.
- Reply in one or two lines: the subject, that it is running in the background, and that you will report when it finishes. Do not wait on it, poll it or sleep. You are re-invoked when it exits.

## 2. When it exits

The script's output lists every step, starting with `logs: <run dir>`. That directory holds `summary.txt`, `analyze.log`, `review.log` and `propose.log`.

**On success**, read the reviewed report and each proposal it names, then report under headers:

- **Goal** — first, whenever the subject names a goal or criterion. A table with one row per item the subject names: now, after every proposal lands (recount from the proposals' plans, never copy a summary), and whether that meets the goal. Then the items still short, in one plain sentence each. If any are short, say the run has not reached the goal, and offer one follow-up run on exactly those items. Never present proposals as resolving a subject they leave short.
- **Report** — the reviewed report's path and its `Verdict:` line.
- **Subject Coverage** — every row of the review's Subject Coverage table that is not Answered, quoted in the owner's words. If every row is Answered, say so in one line.
- **Review** — claim counts by verdict from the Claim Ledger, and the top *What Survives* findings with `file:line`. Put any P0 first.
- **Proposal** — each proposal's path, its summary, and its number of steps.
- **Decisions for the Owner** — only the owner's choices (a visible behaviour change, a rule change, designs that serve the goal differently), each with its recommended answer, stated as what will happen on approval. Never turn implementation details into questions.

If no proposal was written, say why, quoting `propose.log` (for example, nothing survived review).

**On failure**, name the stage, quote the relevant lines of `summary.txt` and the tail of that stage's log, and say what was left on disk. For example, an unreviewed report that still needs `/review`, or files a stage wrote outside its folder. Do not revert anything, re-run a stage, or finish a stage by hand. The owner decides.

Do not start implementing anything a proposal describes.
