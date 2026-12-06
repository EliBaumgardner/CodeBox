---
name: analysis
description: How to write a program audit (inward, findings about this codebase) or research report (outward, external research mapped back onto the codebase) into .claude/context/Analysis/Unreviewed. Use whenever asked to audit, analyze, critique or research the codebase, its architecture, or its use of its frameworks and tooling.
---

# Analysis — writing program audits and research reports

This is stage one of three. You write a report; Claude reviews it as your advisor, checking every claim against the code and marking it Confirmed, Corrected, Stale, Refuted or Unverified; then the proposal stage turns the surviving findings into a plan of action. **Only what survives review reaches the code.** A report is worth the number of important findings that survive, not its length.

Everything here applies *How to Analyse* (evidence, judgment, design ideas, respect for the project's rules), which follows the analyst brief in your prompt, and the project profile. This skill is the procedure.

## 0. Choose the report type

| | Program audit | Research report |
|---|---|---|
| Direction | Inward: this codebase | Outward: other systems, frameworks, literature |
| Question it answers | What is wrong, fragile or under-used *here*? | How do others solve this, and what does that mean *here*? |
| Primary source | The code at `HEAD` | Framework source, docs, papers, talks, other engines' code |
| Folder | `Unreviewed/ProgramAudits/` | `Unreviewed/ResearchReports/` |

**One run writes exactly one report file.** The pipeline reviews one report per run and cannot take two, so never split the work into parts, drafts, an appendix or a companion file. If a task needs both directions, choose the type the subject leads with and write that one report; the other direction's findings go in it under their own section (a research report's inward findings under *Findings*, each in the required shape), and each actionable one also becomes a `tracker.md` item. `tracker.md` is the only other file you may write, and it is not a report.

**When the subject asks what to build, redesign or replace, the research report is a design study.** Its question is "what should exist?", not "what is wrong with what exists?". The current setup is the baseline the candidates are measured against, never the subject itself. A design study answers with candidate designs. Each one is grounded in primary research, specified concretely enough to build (for a tool: its schema, its nodes and routes, what each part reads and writes) and landed on the files here that would change or be replaced. Defects in the current setup belong in it only where they bear on choosing between candidates. A design study that comes back with a list of defects in the current setup has answered the wrong question.

## 1. Prepare

0. **Build the Subject Ledger before anything else.** Read the owner's subject word by word and break it into rows, one per:
   - **ask**: each thing the owner wants investigated, designed, compared or explained;
   - **constraint**: each limit on the answer ("not X", "only Y", "without Z");
   - **permission**: each thing the owner says may be changed, replaced or redesigned ("it is my tool, it can be reshaped"). A permission overrides any default in the brief, the profile or this skill that would put that thing out of scope;
   - **example**: each concrete case the owner gives ("when the tree moves to a refactor, inject context"). An example is a requirement the answer has to handle explicitly, not an illustration to skim past;
   - **term**: each named concept, tool or body of research ("Type one classifiers"). If a term has more than one plausible reading, write each reading down, research every plausible one with primary sources, and say which one the report leads with and why.

   Quote the owner's own words in every row. Typos and loose phrasing do not drop a row: read them for their evident meaning and note how you read them. Each row names the section of the report that answers it. The ledger fixes the scope from below: a scope may leave out what the subject did not ask for, never something it did. If a row truly cannot be answered (no access, no source exists), keep the row and say why. Never drop it silently.
1. **Read the project's CLAUDE.md (`.claude/CLAUDE.md` or `CLAUDE.md`) in full.** It is the authoritative architecture, and it holds the model invariants you will be judged against. The Project Design Rules are in CLAUDE.md or in the file `rules_file` names under `[gates]` in `.claude/refactor.toml`; read them there, alongside the design rules the tools file names.
2. **Read `.claude/context/Analysis/Reviewed/`.** For each review, read the *Critique* (what you did wrong last time) and the *Questions for the Author* (your open assignments). Don't raise a reviewed finding again as new.
3. **Read `.claude/context/Proposals/` and the project's issues file** (`issues_file` in `.claude/research.toml`, default `.claude/notes/ongoing-issues.md`), if it keeps one. A problem that already has a proposal or an entry is covered. Reference it; don't rediscover it.
4. **Record the commit:** `git rev-parse --short HEAD`. Every `file:line` in your report is at that commit.
5. **Fix the scope.** Write down in one or two sentences what the report covers, such as a subsystem, a mechanism or a question, and what it deliberately leaves out. The scope covers every row of the Subject Ledger. Narrowness means depth within the owner's asks, never dropping one of them: a report that verifies one ask fully and drops the rest has failed the subject, however well verified it is.

## 2a. Program audit — the procedure

Work subsystem by subsystem inside your scope. For each one:

1. **Map it before judging it.** List the classes and their owners, the public API and its callers, and which thread each part runs on. Trace data from its entry point (the main loop, a callback, an event handler) through to its effect. Keep notes on how it works; the review will test whether you understood it.
2. **Check it against the model invariants** that the project's CLAUDE.md and the profile state. For each one that touches your scope, check every instance of the mechanism it constrains, and name the call path for any claimed violation.
3. **Check the gap between CLAUDE.md and the code.** Where the documentation says one thing and the code does another, report which is wrong.
4. **Check framework and tooling leverage.** Look for hand-rolled code that the frameworks and language version the profile names already provide, and for framework features used incorrectly. Confirm that every facility you name exists by reading its header or the standard. Tooling includes the project's test suite and the read-only commands its tools file lists under *Measurement*.
5. **Find the feature gates in scope and run the growth test.** The Key Design Rule on feature gates says what a feature gate is and how to recognise one, and the profile names the project's known gates. For each one:
   - name the axis it grows along (gestures, canvas features, command kinds);
   - list the features already on that axis, and give each one's share of the gate: its enum states, the dispatch branches that route to it, its functions and its members, with line counts;
   - say what the next feature on that axis would cost the gate, using the costs of the features already there as evidence.

   If every feature is written into the gate, report that as a finding, with a split that follows the existing features: the gate keeps the routing and each feature class owns its handlers and state. A conclusion that a gate should stay whole is an *inference*, not a code fact. It has to show the growth test passing, and current cohesion, shared state or the absence of domain logic do not show that.
6. **Gather evidence mechanically where you can:**
   - the *Measurement* commands in the tools file, for oversized functions, duplication and structure, read the way the tools file says to read them;
   - the test targets (`[test_targets]` in `.claude/research.toml`) to check whether a behaviour is already covered.
7. **Before you write a finding down, re-read its site** and confirm the line number at your recorded commit.

## 2b. Research report — the procedure

1. **Start from the owner's question about this codebase**, not a topic. The research question is the Subject Ledger's asks, not one you substitute for them. "How do established systems do X, and does our class that does X match?" is a research question. So is "what should we build to do X here?" for a design study. "X in general" is a topic, and it produces a survey that lands nowhere.
2. **Establish how the project does it now,** with `file:line`, before reading anything external. You can't compare against something you haven't pinned down.
3. **Collect primary sources:** framework and comparable systems' source code (the profile names the relevant ones), official documentation, papers, and talks by the people who built the systems. Prefer reading an engine's actual source over a description of it. Note the version of everything you cite.
4. **Compare like with like.** For each external approach, state the problem it solves, the constraints it was built under (language, threading model, deployment), and whether those constraints hold here. An approach built for a multi-process server doesn't transfer to a single plugin just because it is well regarded.
5. **Land every conclusion on the codebase.** Each section ends with *what this means here*: the specific file or mechanism, what it does differently, and whether the difference costs anything. If it costs nothing, say so. "The project already does this well" is a valid, useful result.
6. **Promote actionable conclusions:** any conclusion that implies a change also becomes an item in `Unreviewed/ProgramAudits/tracker.md`, which cites the research report.

## 3. Writing each finding

Every finding in either report type uses this shape:

```
### [P1] Short statement of the defect or opportunity
- Where: Source/Audio/Foo.cpp:120 — `Foo::bar` (at <commit>)
- Kind: code fact | inference | external comparison
- Confidence: verified | traced | suspected
- What happens: the mechanism step by step, and a concrete input that exposes it
  (the profile says what inputs mean for this project)
- Why it matters: the invariant, goal or user-visible behaviour it breaks
- Evidence: the call path, test, tool output or measurement, and external sources with links and versions
- Settles it: for anything below "verified", the test, sanitizer run or measurement that would confirm or refute it
- Recommendation: the change, shown to keep the invariants, with what each design rule it touches protects and whether the change serves that
- Buys: the gain, measured where a measurement can be made, with how it was taken
- Leaves behind: the lasting trade-off of the finished design, and the risk
- Work: files touched, for planning only; never a reason for or against
```

- **A design idea is a finding too.** A recommendation to build something differently where nothing is broken uses the same shape, with *What happens* describing the design as it is and as it would be. Judge it by *How to Analyse*'s *Design ideas*: measure before the verdict, give each idea its own verdict, and never count the work of the change for or against it.

- **Confidence levels.** *Verified* means you read the code and it does this. *Traced* means you followed the mechanism end to end but didn't run it. *Suspected* means a pattern worth checking, with a *Settles it* line. Honest confidence survives review; overstated confidence gets refuted.
- **Priority** follows *How to Analyse*: P0 incorrect output, crashes or real-time and threading violations; P1 broken invariants or architecture blocking growth; P2 framework under-use with a concrete payoff; P3 polish.
- **Recommendations keep the invariants and answer to what the design rules protect.** The model invariants in CLAUDE.md are hard constraints. The design rules (the tools file's *Design Rules* and the Project Design Rules in CLAUDE.md) are readability heuristics with reasons (brief §3). Test a recommendation against the reason behind each rule it touches, not its wording. Where the most readable design departs from a rule, recommend it anyway, and argue the rule's update in *On the Project's Rules*: what the rule protects, the evidence from this codebase, and the wording you propose. Never list a rule as a defect in the findings.
- **Apply the owner's idea where it pays most.** When the subject proposes an idea or names a criterion, rank the places it applies by that criterion and lead with the biggest gain. Name the places it gives nothing, and never lead with a marginal case because the idea fits it neatly.
- **Check the end state against the owner's goal.** When the subject names a goal or a measurable criterion (a threshold, a count, a pain point to remove), the report has a *Goal Check*: one row per item the subject names, its state now, its state once every recommendation lands, and whether that meets the criterion. Every row still short gets a further recommendation that reaches the goal, or an argued statement, with evidence, that none can without breaking an invariant, plus the cost of the nearest option. Measure "now" and "after" from the code (for example, count the parameters left in each signature); never carry a number from your own summary.

## 4. Report layout

```
# <Title that states the question or scope>

> Type: Program audit | Research report
> Written <YYYY-MM-DD> at <commit>. Scope: <one or two sentences, including what is out of scope>.
> Answers: <the reviews' Questions for the Author this report addresses, if any>

## Subject
The owner's subject, copied verbatim, character for character, as a block quote. Never paraphrase or correct it here.

## Subject Ledger
| # | Owner's words (quoted) | Kind (ask, constraint, permission, example, term) | How the report reads it | Answered in (section) |

## Summary
The top findings in priority order, one line each, with file:line.

## How It Works Now
Your map of the subsystems in scope: owners, API, threads, data flow. Short, but specific.

## Findings            (program audit)
## Research           (research report: one section per external system or question,
                       each ending in "What this means here")

## Goal Check          (whenever the subject names a goal or criterion: item | now | after
                       every recommendation | meets it? | what reaches it, or why nothing can)

## On the Project's Rules     (any rule found out of date, too broad or in the way: what it protects, the evidence, proposed wording)

## Claims             (every factual claim above, one per line:
                       - path/to/File.cpp:123 - the claim. quote: "the exact text there" measured: `command` -> result (verified | traced | suspected)
                       measured: is required on claims about reach and about what a script does; an outside source is linked instead of a path)

## Sources             (research report: every external source, linked, with version)
```

Name the file for its topic in `snake_case` and put it in the matching `Unreviewed/` subfolder: `Unreviewed/ProgramAudits/` or `Unreviewed/ResearchReports/`, never `Unreviewed/` itself. Begin the file with a `> Type: Program audit` or `> Type: Research report` line under its title.

## 5. Before you submit, review yourself

Run the advisor's checks on your own report:

- Is this the only new report file you wrote, and is it in `Unreviewed/ProgramAudits/` or `Unreviewed/ResearchReports/`? If you wrote more than one, merge them into one before you finish.
- Re-read the subject word by word against the Subject Ledger. Is every ask, constraint, permission, example and term in a row? Does the section each row names actually answer it, in the owner's sense and not a narrower one? Did any default in the brief or profile override a permission the owner gave? A row with no answer is a defect in the report: fix it before saving.
- Re-open every `file:line`. Does the code there still say what you claim, at your recorded commit?
- Does every factual claim in the findings appear in `## Claims`, on its own line, with its `file:line`, the quote it rests on and its confidence, and with `measured:` where it is a claim about reach? Run `tree-eval claims <report> --root <project>` and fix every line it prints.
- For every finding about an invariant, did you check every instance of the mechanism it constrains?
- For every real-time or threading finding, did you name the call path from its entry point?
- For every framework or language facility you recommend, did you confirm it exists in the version the profile names?
- Does every recommendation keep the invariants? For every design rule it departs from, did you say what the rule protects, why the departure serves readability better, and what wording you propose?
- Where the subject proposed an idea or a criterion, did you apply it where it gives the most value by that criterion, rather than where it fits most neatly?
- Where the subject names a goal, does the Goal Check show every item meeting it once the recommendations land? For each one that doesn't, is there a recommendation that reaches it, or an argued reason why nothing can? A report that stops at improvements is not finished.
- For every design idea, did you measure what a measurement could settle, give the idea its own verdict, and keep the work of the change out of the reasons?
- For every feature gate in scope, did you state what the next feature costs it? If you concluded it should stay whole, did the growth test pass, and not just a cohesion argument?
- Is anything already in `Reviewed/`, `Proposals/` or the issues file?
- For a research report, does every section end on a specific file here?
- **Read-before-verdict on every claim:** Did you open and read the exact lines of every function you make a behavioral claim about (including edge cases such as division/modulo by zero, overflow, or error returns), rather than assuming language defaults (e.g. IEEE 754 `inf`/`NaN` or fault codes) or guessing a line number?
- **Invariant & boundary proof on every recommendation:** Before proposing any "polish" or "optimization" change, did you verify boundary conditions (such as `[0, numSamples - 1]` index ranges) and cross-thread memory ordering (such as Dekker store-load `seq_cst` requirements)? If the current code is already sound, say so and omit speculative edits.
- **Strict external-citation hygiene:** Did you verify every author, title, and publication year you cite against a primary source? Never recall bibliography titles or years from memory — either verify and link the primary source, or state the engineering principle directly without a citation.
- Cut every finding that would come back **Refuted** or **Stale**, and every sentence that makes no claim.
