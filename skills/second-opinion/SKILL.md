---
name: second-opinion
description: Review an analysis report from .claude/context/Analysis/Unreviewed in a fresh agent that has none of this session's context, so the reviewer is not the report's author grading their own work. Runs the review skill's method unchanged and files the result under Reviewed. Use when the user runs /second-opinion, or asks for a report or audit to be checked independently, by another instance, or with a fresh context.
argument-hint: "<report file name>"
---

# /second-opinion — review a report in a fresh context

`/review` is the right method for checking a report, but it runs in whichever session calls it. When that session wrote the report, or argued about it, the review inherits its reasoning and tends to agree with it. This skill runs the same review in a **fresh agy run** that sees only the report and the repository, so every claim is checked by a reader who has not seen the argument that produced it.

You are the dispatcher, not the reviewer. You pick the report, launch the reviewer, and relay what it found. You never review the report yourself, and you never pass the reviewer your own view of it.

Arguments: `$ARGUMENTS`

## 1. Pick the report

- The reports live in `.claude/context/Analysis/Unreviewed/ProgramAudits/` and `.../Unreviewed/ResearchReports/`.
- If `$ARGUMENTS` names a report, use that one. If it is empty, list the unreviewed reports with their size and ask which to review. One report per run.
- If the session has just written the report, check it is saved there in the analysis skill's layout (`${CLAUDE_PLUGIN_ROOT}/analyst/analysis/SKILL.md` §4), with the owner's request verbatim as its Subject. The reviewer judges coverage against that Subject, so it must be the owner's words, not a summary.

## 2. Launch the reviewer

The reviewer is a fresh agy run, never an Agent-tool subagent. Run it with the Bash tool, `run_in_background: true`, from the project root:

```bash
"${CLAUDE_PLUGIN_ROOT}/skills/second-opinion/run-second-opinion.sh" <report>
```

`<report>` is the report's path from the project root. The script starts one agy session on `review_model` (or `analyst_model`) that sees only the report and the repository, runs the review skill on it and files the result under `Reviewed/`. Add nothing to it: no summary of the report, no hint of which claims you doubt or trust, nothing from this conversation.

Wait for the exit notification; do not poll, and do not start reviewing while it runs. The output ends with `done` and the reviewed file's path, or `FAILED at stage:`.

## 3. Relay the result

- Give the owner the reviewer's verdict, subject rows that are Missing or Narrowed, the claim counts by verdict, the top What Survives findings and anything it says the report missed, citing `file:line` as it did, and the path of the reviewed file.
- Report its verdicts as its own. If the session wrote the report and you disagree with a verdict, say so in a separate, labelled *Author's response* after the relay, with the evidence, and leave the reviewed file unchanged. The owner decides.
- If the reviewer failed or wrote nothing to `Reviewed/`, say so and leave the report in `Unreviewed/`.
