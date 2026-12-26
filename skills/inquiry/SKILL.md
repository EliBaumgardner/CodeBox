---
name: inquiry
description: Send one part of a question that collects information to the inquiry agent on agy - locating, listing or counting every item that meets criteria the part states (every wrapper function in Source/, every caller of a function, every place a document names a tool) - as a background worker that writes one item per line with its file:line, quote and measurement into a scratch folder outside the repository, with how the set was gathered and its near misses. Inquiry collects and draws no conclusions: a part that asks for a cause, a verdict, a design, a ranking or a recommendation goes to codebox:analyst, and an inventory such a part rests on is collected here first. TreeJev's inquiry_route tree decides, part by part, which of the two a part goes to. Skip it when one search or command returns the whole answer.
argument-hint: "--out <scratch folder> <question with its criteria>"
allowed-tools: Bash(*/skills/analyst/run-analyst.sh *)
---

# inquiry - one collection question to the inquiry agent, answered into the scratchpad

An inquiry gathers the information an assessment is made from. It is not analysis: the agent collects every item the part's criteria pick out and says how it gathered them, and it gives no verdict, ranking or recommendation. The method is *How to Collect* (`rules/inquiry.md`); the brief is `analyst/inquiry.toml`. It runs through the analyst's runner with `--brief inquiry`, so the models, tiers, fallback, write guard and findings checks are the analyst's (`skills/analyst/SKILL.md`, sections 1 and 2, hold for it too).

The agent writes `findings.md` into the folder given with `--out`:

- `Criteria:` the part's criteria, quoted
- `## Claims`: one item per line, each with its `path:line`, `quote:`, `meets:` and, for an item a command found, `measured:`
- `## Coverage`: the commands and folders searched, the candidate count, the near misses and what each command could not see
- `## Open`: items whose match depends on how a criterion is read, and any judgement the part asked for, as a question for the analysis that follows

## 1. Launch

- Write the part so it stands alone: the kind of item, where to look, and the criteria an item has to meet, quoted from the owner's words or the rule that defines the thing (for a wrapper, the design rule's definition). A part without criteria is not ready; write them first.
- Give it a folder of its own in the session scratchpad (`<scratchpad>/inquiry-<part>`) and run it with the Bash tool, `run_in_background: true`, from the project root:

  ```bash
  "${CLAUDE_PLUGIN_ROOT}/skills/analyst/run-analyst.sh" --brief inquiry --out <folder> <part, quoted>
  ```

- Make the runner itself the background command, as the analyst skill says: no trailing `&`, no `> log 2>&1 &` wrapper. A detached runner's Bash call exits at once, so its notice fires at launch; codebox's `detach-check.py` refuses such a command before it runs.
- `--tier` works as it does for the analyst. A collection whose items you check anyway usually takes `--tier light`; take the usual run when matching an item against the criteria needs careful reading of the code.

## 2. When it exits

Read `findings.md` and its Coverage. Check every item your answer or the next step rests on at the line it names, and check a sample of the near misses against the criteria, since a wrongly dropped item is the error a collection is most likely to make. File each checked item in the ledger with the subject `inquiry:agy/<model>`, the model taken from the `inquiry agent agy on <model>` or `models run:` line in `run/summary.txt`. When the collection feeds an analysis, give the analyst the checked findings file's path in its question rather than having it collect again.

When the run failed because agy is out of quota on every model (`codebox-agy: agy is out of quota on every model` in its logs), say so in one line and collect the part yourself at once; never stop to wait for the reset or to ask the owner.

This skill never edits the repository and writes no reports into `.claude/context`.
