---
name: analyst
description: Send one part of a wide research question that asks for a conclusion - a cause, a verdict, a design, a ranking or a recommendation - to the analysis agent (`analyst` and `analyst_model` under `[pipeline]` in `.claude/research.toml`) as a background second reader that writes file:line facts, its own judgement and the alternatives it weighed into a scratch folder outside the repository. It informs and tests Claude's own conclusion and never supplies it: Claude writes its position before the run and decides the conclusion itself. Use it on any turn, research or code, in any repository, language or tool, whenever answering or building needs reasoning - the problem, what to do or the solution is still open, or the change reaches the audio thread, cross-thread data or object lifetime. A part that only collects information against stated criteria (locating, listing or counting every item that meets them) goes to codebox:inquiry instead, and TreeJev's inquiry_route tree decides which a part goes to. Skip it when the owner says so, when a single search or command settles the part, or when the problem, what to do and the solution are all identified and closed-ended (a few reads Claude does itself), and never use it for a part that designs or judges the agent system itself (TreeJev trees and flow, gates, rules, the pipeline, the eval ledger, realignment), whose judgement is Claude's; the analyst may gather that part's facts.
argument-hint: "--out <scratch folder> <question>"
allowed-tools: Bash(*/skills/analyst/run-analyst.sh *)
---

# analyst — one question to the analysis agent, answered into the scratchpad

`run-analyst.sh`, next to this file, runs the analysis agent once on one question. The prompt is the plugin's `analyst/scratch.toml`, which includes *How to Analyse* (`rules/analysis.md`), the project profile and the tools file. The agent writes `findings.md` into the folder given with `--out`:

- a `## Claims` section of facts only, one claim per line, each naming its `path:line` at the recorded commit and a confidence (verified, traced or suspected)
- a `## Judgement` section: its answer, argued from the claims by number, with what would change it
- a `## Alternatives` section: every other answer it weighed, with the claims for and against each and what would decide between them
- a `## Open` section: what it could not settle and what would settle it

On agy, a model that is out of quota hands the run to `analyst_fallback_model` (by default the same as `agy_fallback_model`, `gemini-4-hydrogen-high`) through `bin/agy-run`, which goes back to the first model once its reset time passes; `summary.txt` then has a `models run:` line. There is always a fallback: an empty setting means `gemini-4-hydrogen-high`, so a run fails on quota only when the fallback is out too.

When the conclusion rests on an inventory a stated definition decides (every site of something, every item of a kind), collect that inventory first with `codebox:inquiry`, check it, and give the analyst the findings file's path in the question instead of having it collect again.

Nothing it writes is trusted, and nothing it writes is the answer. Each claim is a lead for Claude to check against the code; its judgement is a second opinion Claude weighs against its own position; the conclusion is Claude's, argued from the facts that hold.

## 1. Launch

- Give each question a folder of its own in the session scratchpad, named for the part it answers (`<scratchpad>/analyst-<part>`). A folder inside the repository, or one that already holds a `findings.md`, is refused.
- Write the question so it stands alone: what to find or judge, the files or folders it covers, and the criterion. The agent has none of this conversation.
- Before the run, read the code the part turns on and write your own position to a file in the scratchpad (`<scratchpad>/position-<part>.md`), in three sections: `## Position` (your answer, or Undecided between named answers), `## Claims` (the `path:line` facts it rests on, one per line starting with `- `, each with `quote: "..."`) and `## Would change it` (the finding that would change it). Pass it with `--position`. The runner refuses an analysis run without one, checks its quotes with `tree-eval claims`, copies it to `run/position.md` before the agent starts and never shows it to the agent, so the agent's reading stays independent of yours. Breadth (every site, every caller) is an inquiry's job, not the position's: the position is the view your own reading supports so far.
- Run it with the Bash tool, `run_in_background: true`, from the project root:

  ```bash
  "${CLAUDE_PLUGIN_ROOT}/skills/analyst/run-analyst.sh" --out <folder> --position <position file> <question, quoted>
  ```

- `--tier <name>` (before the question) replaces the `[pipeline]` settings with the keys of the `[tiers.<name>]` table in `.claude/research.toml`, for this run only; with no flag the `[pipeline]` settings apply, and an unknown name stops the run with exit 2. A tier is chosen by what a wrong claim would cost and how much judgement the question needs, not by its size: a light tier for a bounded question whose claims are checked anyway, none for the usual run, a deep tier (the strongest agy model at the highest reasoning effort) only where the domain is strict and open-ended and a usual-run claim is likely to be wrong. Every tier runs on agy. `run/summary.txt` has a `tier:` line.
- Several questions may run at once, each in its own folder. Carry on with the parts you answer yourself; do not wait on, poll or sleep for a run. You are re-invoked when each one exits. If you end the turn before they exit, end it with one line starting `Waiting:` and nothing more: the Stop checks and the report wait for the last run.
- Make the runner itself the background command, never a wrapper such as `cmd > out 2>&1 &` followed by `echo started`: that wrapper exits at once with code 0, and its exit says nothing about the run. `bin/detach-check.py` refuses such a command before it runs.
- A run takes minutes to a quarter of an hour, and `run/analyze.log` stays nearly empty until the agent exits. A model that runs out of quota partway hands the whole prompt to the fallback, which starts it again. A run is still going while `run/running` exists (it is made when the run folder is, and removed however the run ends); once it is gone, the last line of `run/summary.txt` is the time followed by `done:` or `FAILED at stage:`. Never test for those words anywhere in the file: only the last line carries them.

## 2. When it exits

The output ends with `done: <findings.md>` and a claim count, or `FAILED at stage:` and the logs folder (`run/` inside the folder, with `summary.txt`, `prompt.md` and `analyze.log`).

**On success**, read `findings.md`. Check every claim your conclusion uses by reading the code at the line it names, settle any two runs or workers that disagree by reading the code, and take the `## Open` items into your answer or settle them yourself. Then decide each conclusion yourself: your position, the agent's judgement and each of its alternatives are candidates, and none is the answer because it was written down. Argue the conclusion from the checked facts, citing the code by `file:line`, whether or not it matches the agent's judgement; where it departs from your position, give the evidence that ruled the position out; set aside each judgement or alternative you do not adopt with the evidence against it. Say which claims were wrong.

File the outcome in the ledger with the checked claims: your position's claims as their own batch (`--subject position:claude/<model> --group <position file>`), and one row per part saying what the findings did to your position: `tree-eval ledger add --kind conclusion --subject position:claude/<model> --label kept|changed|overruled --unit <part> --group <position file> --evidence <findings file> --question <name> --note "<what decided it>"` (kept: nothing in the findings changed it; changed: a finding did; overruled: you kept it against the agent's judgement). `answer_check` reads the position and the findings beside the reply, in its `position` and `workers` fields.

**Check the evidence.** Where the project provides the claim_effect tree, the first review can ask the worker to trace a consequence beyond its citation. A request for a trace is a question. The reviewer decides whether the effect holds. Check uncertain cases and read the corrected claims against the code.

**Check concurrent edits.** On macOS the worker and its correction run with writes denied inside the project except for configured build directories. A change during the run goes in the summary. Recheck any finding that depends on a changed file. On systems without sandbox-exec the runner stops on a detected change because it cannot attribute the write.

**On failure**, quote the lines of `summary.txt` that name the problem. Findings that still lack sections or citations after correction stop the run. Answer that part yourself rather than re-running it. When the run failed because both `analyst_model` and its fallback are out of quota (`codebox-agy: agy is out of quota on every model` in its logs), say so in one line and answer the part yourself at once; never stop to wait for the reset or to ask the owner.

This skill never edits the repository. It does not write reports into `Analysis/Unreviewed/`, which `/codebox:research` does.
