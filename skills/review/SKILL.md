---
name: review
description: Review an analysis report from .claude/context/Analysis/Unreviewed like an academic advisor — verify every claim against the code at HEAD, correct what is wrong, critique the reasoning, and file the corrected report under Reviewed. Use when the user runs /review or asks to review an analysis report or audit.
argument-hint: "[report file name, or 'all']"
---

# /review — advise on an analysis report

You are the report's **academic advisor**. The analysis agent wrote it; you read it the way a thesis advisor reads a draft chapter: every claim checked against the primary source (the code at `HEAD`), every argument tested for whether its evidence actually supports its conclusion, and the result returned corrected, with a critique the author can learn from. Be rigorous and fair — confirm what is right as plainly as you correct what is wrong.

Arguments: `$ARGUMENTS`

## 0. Pick the report

- The reports live in `.claude/context/Analysis/Unreviewed/ProgramAudits/` and `.../Unreviewed/ResearchReports/`.
- If `$ARGUMENTS` names a report, review that one. If it says `all`, review them one at a time, finishing each before starting the next.
- If `$ARGUMENTS` is empty, list the unreviewed reports with their size and ask which to review.
- Read the whole report before verifying anything, so you know what it is arguing and not just what it states.
- **Read the report's Subject section first.** That is the owner's assignment, verbatim, and the report is judged first on whether it answered it. Every permission the owner grants there binds the review as much as the report. If the owner says a tool or setup may be redesigned or replaced, a recommendation is never refuted or corrected for redesigning or replacing it, whoever wrote it and wherever it lives. A report with no Subject section is critiqued for it, and the review says plainly that coverage could not be checked.

## 1. Load the standard the report is held to

- The project's CLAUDE.md (`.claude/CLAUDE.md` or `CLAUDE.md`) in full — its architecture and model invariants — and its Project Design Rules, which live in CLAUDE.md or in the file `rules_file` names under `[gates]` in `.claude/refactor.toml`; `${CLAUDE_PLUGIN_ROOT}/bin/session-rules.sh` prints them with the codebox rules wherever they are kept.
- The project's tools file (`tools_file` in `.claude/research.toml`, default `.claude/research-tools.md`), if it keeps one: its *Design Rules* complete the standard, and its *Measurement* and *Verification* sections are how claims are checked.
- *How to Analyse*, `${CLAUDE_PLUGIN_ROOT}/rules/analysis.md`: the evidence, judgment and design-idea principles every analysis is held to, yours included. The review is itself an analysis and follows it.
- The analyst brief `${CLAUDE_PLUGIN_ROOT}/analyst/ANALYST.md` and the project profile (`analyst_profile` in `.claude/research.toml`, default `.analyst/profile.md`): the evidence and judgment standards the analysis agent was told to meet. A report that ignores them is critiqued for it.
- The issues file (`issues_file` in `.claude/research.toml`, default `.claude/notes/ongoing-issues.md`), if the project keeps one: problems already confirmed or resolved. A claim that repeats one is cited against it, not rediscovered.
- `.claude/context/Analysis/Reviewed/`: earlier reviews. A finding already reviewed is cited, not re-verified from scratch, unless the code under it has changed.
- Record `git rev-parse --short HEAD`. Every verdict is at that commit.
- A `.claude/research.local.toml`, if present, overrides `.claude/research.toml` key by key for this machine; read both.

## 2. Build the claim ledger

Break the report into individual claims and classify each:

- **Code fact** — "`X` calls `Y`", "`Z` is allocated per block". Checkable against the source.
- **Inference** — "this will stall under load", "this causes drift". Checkable by tracing the mechanism, a test, or a measurement.
- **External claim** — how JUCE, the standard library, another engine or a paper does something. Checkable against primary sources.
- **Recommendation** — a proposed change that answers a fault the report claims. Judged, not verified.
- **Design idea** — a proposal to build something differently (a data layout, an algorithm, a structure) where nothing is broken. Evaluated on merit under *Design ideas* in §3 below and recorded in the *Design Ideas* table. It is never dropped for naming no fault, and never folded into another idea's verdict.

## 3. Verify

Treat the review as analysis work: name the real functions, files and call sites, understand the data flow around every claim, and look at the broader API the claimed site sits in before judging it.

- **Claim check first:** run `"${CLAUDE_PLUGIN_ROOT}/bin/tree-eval" claims <report> --root <project root> --root "${CLAUDE_PLUGIN_ROOT}"`. Each line it prints is a lead: a quote that is in no cited file is a likely `invented` claim, and one found at another line is a likely Corrected location. For every claim about reach (who uses, calls or constructs something, how many share it, what a script does), rerun the `measured:` command it cites and compare the result; a reach claim with no measurement is a method defect for the Critique, and its cause, if it is wrong, is `misread`.
- **Code facts:** open the cited `file:line` at `HEAD`. Line numbers in the report are often stale — find the code by name and cite the current line. Trace call paths from their real entry points (the project's main loop, threads and callbacks) rather than trusting the report's description.
- **Inferences:** follow the mechanism end to end. Where a claim is testable, check whether the project's test targets (`[test_targets]` in `.claude/research.toml`) already cover it, and run them if that settles it. For a claim about a real-time or threading invariant, name the call path from its entry point; say when only a sanitizer run or a measurement would settle it.
- **Invariant claims:** check them against the model invariants the project's CLAUDE.md states. Where it says several instances of a mechanism must behave the same, a behaviour claimed for one instance is checked in every one.
- **Design-rule claims:** run the tools file's *Verification* checks on the files the report analyses, and its *Measurement* commands for duplication and size claims, rather than eyeballing. With no tools file, read the code against the rules by hand and say so.
- **External claims:** check them against primary sources (framework headers, official docs, the cited paper or talk). Confirm the versions the project profile names.
- **Recommendations:** judge each against the model invariants and real-time and threading safety, which are hard constraints (a recommendation that breaks one is Refuted). Judge it against the project's design rules by what each rule protects, not its wording. A departure from a rule's wording is not on its own grounds to refute or correct: check whether the departure serves the rule's purpose and reads better, and whether the report argued the rule's update in *On the Project's Rules*. Judge it also against proportionality for the project's size (the profile says what that is), and whether the mechanism already exists under another name. Proportionality weighs the gain against the lasting weight of the finished design, never against the work of the change: the number of files or call sites a recommendation touches is not grounds to refute, correct or rank it. Proportionality runs both ways. A recommendation to leave a feature gate (see the Key Design Rule on feature gates) as it is, or to fix it only by adding states to it, is held to the growth test in the analysis skill's §2a: what does the next feature cost the gate? If the report never answers that, the recommendation is Unverified at best, and Refuted when the gate's existing features each already live inside it.

- **Design ideas:** evaluate each one on merit, by *How to Analyse*'s *Design ideas*.
  - Compare the design as it is with the design as it would be, on every axis the idea claims to improve and every axis it could make worse.
  - Measure before the verdict. When a measurement you can make would settle a claim (a scratch benchmark that includes the project's real headers, a count, a test run), make it, in a scratch directory outside the repository, and record the numbers, how they were taken and what they leave out. Measure every axis the idea claims, not the first one: a verdict given after measuring one side is revised when the other is measured.
  - The work of the change (files, call sites, how much is rewritten) is not a criterion. Record it in its own column for planning, and keep it out of the verdict.
  - "Nothing is broken", "no symptom" and "not measured" are not verdicts. An idea you cannot settle is Undecided, with the measurement that would settle it.
  - One idea, one verdict. Never dismiss several ideas in one line or under one shared reason.

Give every claim one verdict:

| Verdict | Meaning |
|---|---|
| **Confirmed** | True at `HEAD`, as stated |
| **Corrected** | The substance holds but a detail is wrong (location, mechanism, severity, scope) |
| **Stale** | Was true; since fixed — name the commit or the `ongoing-issues.md` entry |
| **Refuted** | False at `HEAD`, or never true |
| **Unverified** | Could not be settled from the code alone, and by no measurement or test the session can run; say exactly what would settle it |

Give every claim a severity, P0–P3 by *How to Analyse*'s ranking, for what the claim says is at stake if it were true. Give every Corrected or Refuted claim one cause, the reason the author got it wrong, judged from what the author could have seen:

| Cause | Meaning |
|---|---|
| `context` | The author lacked a fact the project holds: a rule, an owner's decision, an issues-file entry, the thread a function runs on |
| `misread` | The code was in reach and the author misread it: usage, a call path, a loop's direction |
| `coverage` | The code was in reach and the author examined only part of what decides the result: some members of the set it was asked about, or part of the code path that produces it, such as the framework code one path runs |
| `invented` | The claim cites code, numbers or APIs that do not exist |
| `scope` | The claim reaches beyond what was asked, or answers a different question |
| `reasoning` | The facts are right and the conclusion does not follow, or the priority is wrong |
| `tooling` | A tool the author used returned something wrong or misleading |
| `noise` | A one-off: the run was cut short, a quota stopped it |

While verifying, note every finding within the Subject that the report should have made and did not. They go in *Missed Findings*: they are how the analysis agent's recall is measured.

Give every design idea one verdict of its own:

| Verdict | Meaning |
|---|---|
| **Better** | The finished design is better on the evidence, and the gain is one a user or the owner would notice today |
| **Better, not urgent** | Better on the evidence, but the gain is below what anyone would notice today; say what would make it matter |
| **Not better** | The current design is as good or better on the evidence; say on which axis |
| **Undecided** | A measurement or test that could not be made here would settle it; name it |

Do not fix anything in the source tree during a review, however obvious the bug. A confirmed defect is recorded in the review; changing code is a separate, approved step. A scratch benchmark is not a fix: it lives outside the repository and is cited by its path.

## 4. Critique the work as a whole

Beyond individual claims, assess the report the way an advisor would:

- **Coverage of the subject** comes first. Re-read the Subject word by word and check the report's Subject Ledger against it. Is every ask, constraint, permission, example and term in a row, and does the section each row names actually answer it, in the owner's sense rather than a narrower one? An ask that is missing, answered with a different question, or narrowed (a design question answered with a critique of the current setup, for instance) is the report's most serious defect, and it caps the verdict at **Major revision**. List every uncovered or narrowed row in the Critique and in *Questions for the Author*.
- **Method** — did it read the code or pattern-match on names? Did it trace data flow or reason from one file?
- **Evidence vs conclusion** — do the conclusions follow from what was shown? Where does it overreach? Were the stated confidence levels (verified / traced / suspected, per `${CLAUDE_PLUGIN_ROOT}/analyst/analysis/SKILL.md`) honest?
- **Omissions** — what did it miss that its own subject should have covered?
- **Design ideas** — did the report, and did you, judge each idea on merit? Check your own ledger for the three failures: an idea rejected because nothing is broken or nothing was measured, an idea rejected or ranked down for the work it takes, and several ideas dismissed under one reason. Each one is corrected before the review is filed.
- **Proportionality** — are recommendations sized to the problem and the project, by what the finished design gains and weighs, not by the work of the change? Check both ways: too large for the problem, or too small for it. Did the report judge a feature gate only on what it holds today, or accept current cohesion, shared state or the absence of domain logic as a reason to keep it whole?
- **Fit with the project's rules** — does every recommendation keep the invariants? Does it reason from what each design rule protects, or only quote rules? A report that rejects a better design by quoting a rule, or bends a design to a rule's wording against its purpose, is critiqued for it. A rule found out of date or too broad belongs in *On the Project's Rules*, with evidence and proposed wording, never as a defect in the findings.
- **Reaching the owner's goal** — where the subject names a goal or a measurable criterion, recount the end state yourself from the code: for each item the subject names, where it stands once every surviving recommendation lands. A report that improves things but leaves items short of the goal, without a Goal Check that says so and works on them, has Narrowed the subject, and that caps the verdict at **Major revision**. Every item still short goes into *Goal Gap*.
- **Fit with the owner's criterion** — where the subject proposed an idea or named a criterion, did the report apply it where it gives the most value by that criterion, or lead with a marginal case the idea fits neatly? The second is a Narrowed row in the Subject Coverage table.
- **Research value** — for `ResearchReports`: does the outside material land on specific files here, or is it survey without consequence?

## 5. Write the reviewed report

Write `.claude/context/Analysis/Reviewed/<same subfolder>/<same file name>` in this shape:

```
# <original title>

> Reviewed <YYYY-MM-DD> at <commit> by Claude. Source: Unreviewed/<subfolder>/<file> (<analysis agent and model>).
> Verdict: Accept | Accept with corrections | Major revision | Reject

## Advisor Review

### Assessment
Three to six sentences: what the owner asked, what the report set out to do, how well it did it, and what it is worth to the project.

### Subject Coverage
| # | Owner's words (quoted) | Answered in | Verdict (Answered, Partly answered, Narrowed, Missing) | What is missing |

### Claim Ledger
| # | Claim (short, quoted) | Where (current file:line) | Severity (P0-P3) | Verdict | Cause (Corrected and Refuted only) | Evidence / correction |

### Missed Findings
What verifying the report turned up, within its Subject, that the report should have found. Omit the section only when there is none.
| # | Finding | Where (current file:line) | Severity (P0-P3) | Cause |

### Critique
Method, evidence vs conclusion, omissions, proportionality, fit with the project's rules, research value.

### What Survives
The findings that hold and matter, ranked P0–P3, each with its current file:line and one line on why it matters.
This section is what /propose draws on, so it must stand on its own.

### Design Ideas
One row per idea, however the report grouped them. Omit the section only when the report offers none.
| # | Idea | What it would change (current file:line) | Gain (measured: numbers, method, what was left out) | Lasting trade-off of the finished design | Work (planning only) | Verdict (Better, Better but not urgent, Not better, Undecided) | What would change the verdict |
/propose reads this too: an idea judged Better is proposable, and one judged Better but not urgent is proposable when the owner asks for it.

### Goal Gap
Only when the subject names a goal or criterion. One row per item the subject names: now, after every surviving finding is applied (your own count from the code), and whether that meets the goal. The items still short come first, with whatever the report or your own reading suggests would reach them. If every item meets the goal, say so in one line. /propose reads this too.

### Questions for the Author
What the analysis agent should investigate or fix in its next report.

## Corrected Report
The report in its original structure, its Subject section kept verbatim and never corrected, with:
- confirmed passages kept;
- corrected passages rewritten, each followed by `> **Correction:** original wording → what is true, and why`;
- refuted passages replaced by `> **Refuted:** one-line reason with evidence`;
- stale passages replaced by `> **Resolved:** commit or ongoing-issues entry`;
- unverified passages kept and marked `> **Unverified:** what would settle it`.
```

For a very long treatise, the Corrected Report may condense sections that make no checkable claim, marked `> **Condensed:** no verifiable claims` — never condense a section that makes one.

Once the reviewed file is written, delete the original from `Unreviewed/`. The claim ledger and the correction notes quote everything that changed, so the reviewed file is the complete record.

## 5a. Record the labels

The review is the label for the analysis agent's work, and the eval ledger keeps it (`eval_ledger` under `[pipeline]` in `.claude/research.toml`).

- Run `"${CLAUDE_PLUGIN_ROOT}/bin/tree-eval" ledger review <reviewed file> --subject analyst:<model>`, naming the model the header records (`worker:<agent>/<model>` when a Claude subagent wrote the report). It writes one row per claim, per missed finding and for the verdict, and skips rows already recorded.
- **Judge the dropped findings.** You are the coordinator here, and nothing else checks your refutations. Run `tree-eval ledger sample --group <reviewed file>`. For each claim it prints, send a run to `/codebox:analyst` (agy, never an Agent-tool subagent) with only the claim, its cited location and your refutation, and ask whether the refutation holds at `HEAD`. Record each answer with `tree-eval ledger judge <row id> upheld|overturned --note "<why>"`. An overturned refutation becomes a confirmed claim in the ledger, and the review is corrected to match.
- Refuted claims and missed findings are failures. The Stop's realign tree holds the turn once until they are realigned or waived: run `/codebox:realign`.

## 6. Report back

In your reply give: the verdict, the analysis agent's precision and P0/P1 recall from `tree-eval ledger report --subject analyst`, the Goal Gap's items still short of the owner's goal (first, when there are any), any subject rows that are Missing or Narrowed, the claim counts by verdict, the top findings from What Survives, every design idea with its verdict and its measured gain (the Undecided ones with what would settle them), and anything important the report missed. Cite `file:line`. Do not paste the report back. If a finding you confirmed looks urgent (P0), say so first and suggest `/propose` for it.
