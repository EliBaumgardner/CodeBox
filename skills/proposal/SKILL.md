---
name: proposal
description: Turn findings from reviewed analysis (.claude/context/Analysis/Reviewed) into a detailed, step-by-step plan of action written to .claude/context/Proposals/Unimplemented. Use when the user runs /propose or asks for a proposal or implementation plan based on a reviewed report.
argument-hint: "[reviewed report, finding, or topic]"
---

# /propose — a plan of action from reviewed analysis

A proposal turns what a review established into a plan the owner can approve and Claude can then carry out step by step. It is judged on one thing above all: **does it show a complete, correct understanding of the problem** — the mechanism, the code it lives in, the data that flows through it, and every consequence of changing it. A plan built on a shallow understanding is worse than no plan.

You write the proposal. You do **not** change any code while writing it. Implementation happens later, one approved step at a time.

Arguments: `$ARGUMENTS`

## 0. Choose what the proposal addresses

- Proposals draw only on **reviewed** analysis: the *What Survives* sections of reports in `.claude/context/Analysis/Reviewed/ProgramAudits/` and `.../Reviewed/ResearchReports/`, and the rows of their *Design Ideas* tables judged Better (or Better but not urgent, when the owner asks for that idea). Never build a proposal on an unreviewed report — if the user points at one, say it needs `/review` first.
- Read the reviewed report's Subject section and its Subject Coverage table. The owner's subject is what the proposals serve, and its permissions bind the proposal too: what the owner said may be redesigned or replaced is a legitimate thing to plan to redesign or replace. If the surviving findings cover only part of the subject, say in the summary which of the owner's asks no proposal addresses and why (the row was Missing or Narrowed in review, or nothing on it survived).
- If `$ARGUMENTS` names a reviewed report, a finding, or a topic, find the surviving findings it covers. Several findings that share a root cause belong in one proposal; unrelated findings belong in separate ones.
- If `$ARGUMENTS` is empty and this session wrote, reviewed or discussed a report, that report is the subject: propose its *What Survives* findings without asking. Group them by root cause into one proposal per group and write them all. Do not list other reports' findings or offer a menu of groupings; the owner already chose by running `/propose` after that report.
- If `$ARGUMENTS` is empty and the session has no report in view, list the surviving findings across all reviewed reports with their priority and ask which to propose. Name each finding by its code (function, file:line) and the change it calls for, never by a number or letter alone.
- Check `.claude/context/Proposals/Unimplemented/` and `.../Implemented/` for an existing proposal on the same problem. Extend or supersede an unimplemented one; do not write a duplicate. A problem an implemented proposal already addressed is proposed again only if the review shows that fix fell short, and the new proposal cites it. This check is housekeeping: do it silently, and mention an existing proposal to the owner only when it changes what you write (you extended or superseded it).
- Check the issues file (`issues_file` in `.claude/research.toml`, default `.claude/notes/ongoing-issues.md`), if the project keeps one: an issue already resolved there is not proposed again.
- A `.claude/research.local.toml`, if present, overrides `.claude/research.toml` key by key for this machine; read both.
- Read the project's tools file (`tools_file` in `.claude/research.toml`, default `.claude/research-tools.md`), if it keeps one. Its *Design Rules*, with the Project Design Rules (in CLAUDE.md, or in the file `rules_file` names under `[gates]` in `.claude/refactor.toml`), are the project's design rules every approach is held to; its *Measurement*, *Verification* and *Mechanical Edits* sections name the commands the plan uses.

## 1. Understand the problem completely

Work through every item below against the code at `HEAD` — the review verified the finding at an earlier commit, so re-read every site now. Record `git rev-parse --short HEAD`.

- **API surface** — every function, type and member the problem touches, and every caller of each (use clangd or the tools file's *Measurement* commands, not memory).
- **Structure** — which classes own the pieces, how they are composed, and which part of the architecture the project's CLAUDE.md assigns each to.
- **Data flow** — how data reaches the problem site and where it goes after: which thread, which callback, which shared state.
- **Mechanism** — step by step, how the defect or missed opportunity actually arises, with a concrete input that exposes it.
- **Broader API** — the classes that compose the ones involved, and the design they follow. Repeat the pass one level up.
- **Invariants touched** — which of the model invariants the project's CLAUDE.md states the problem or the fix touches.

If the finding turns out to be wrong or already fixed at `HEAD`, stop and say so instead of proposing.

## 2. Decide the approach

- Lay out the realistic approaches, not every conceivable one. For each: what it changes, what it buys (measured where a measurement can be made), what lasting trade-off the finished design carries, what it risks, whether it keeps the model invariants (hard constraints), and how it stands against what each design rule it touches protects. The design rules are readability heuristics with reasons, so an approach is never dropped only because it departs from a rule's wording.
- Choose between approaches on the finished designs. The work of the change (files, call sites, how much is rewritten) sizes the Plan and is stated in the Summary; it never decides between approaches, and an approach is never dropped or ranked down for it.
- When a plan touches a feature gate (see the Key Design Rule on feature gates), each approach states what it does to the cost of the gate's next feature. An approach that adds a feature's states or handlers to the gate says so outright, and the decomposition it postpones goes under *Decisions for the Owner*.
- Recommend one, and say why.
- **Decide what the owner's goal and the rules' reasons already settle.** Which member to keep, how an initializer reads, whether a stale doc-block sentence is corrected, which of two equivalent spellings to use: choose, say why in *Approaches Considered*, and plan it. Asking about these makes the owner micromanage.
- **Decisions for the Owner are only for choices that are truly the owner's:** a change in behaviour a user of the program would notice, a change to the project's written rules (with what the rule protects, why the change serves that better, and the wording proposed), or a choice between designs that serve the owner's goal differently. Each one carries a recommended answer. Approving the proposal without answering accepts the recommendations. A proposal never plans a rule change or a visible behaviour change without listing it here.

## 3. Write the proposal

Write `.claude/context/Proposals/Unimplemented/<snake_case_topic>.md` in this shape:

```
# <Proposal title>

> Status: Draft | Approved | In progress | Implemented | Superseded
> Written <YYYY-MM-DD> at <commit>. Sources: Reviewed/<subfolder>/<file> (findings #…), …

## Summary
Three to five sentences: the problem, why it matters, the recommended fix, and its size.

## The Problem
### Mechanism
Step by step, with real functions and file:line, how the problem arises. Include the concrete input that exposes it.
### Evidence
What confirms it: the review's ledger entries, code read at HEAD, a test that fails or a test that would.
### Why It Matters
The consequence for the project's users, and the invariant or goal it breaks. Priority P0–P3.

## Current Design
### API Surface
Every function, type and member involved, with its callers.
### Structure
Owners and composition, and the directory responsibility each piece falls under.
### Data Flow
The path through threads, callbacks and shared state, as a short diagram if it helps.

## Approaches Considered
Each realistic approach: what it changes, what it buys (measured where it can be), the lasting trade-off of the finished design, risk, the invariants it keeps, and its fit with what the project's design rules protect. The work each takes is listed for planning and is not a reason for the choice. Then the recommendation and why, ranked by the owner's own goal and criterion where the subject names one.

## Plan
Numbered steps, ordered so the minimal fix lands first and cleanups follow. Every step leaves the tree building and the tests passing. For each step:

### Step N — <name>
- **Goal:** what this step achieves on its own.
- **Changes:** files, functions and members, and exactly what changes in each. Code sketches, where given, follow the project's design rules.
- **Writer:** only when `implement_writer` is set under `[pipeline]` in `.claude/research.toml`. `delegate` when the step's edits are fully named, need no design choice, can be pinned by tests written first, and stay off real-time, threading, ownership and constructor-parameter code; `claude` otherwise.
- **Files:** with a Writer line, every file the step edits, comma-separated. `/implement`'s delegate gate refuses Claude's own edits to a delegated step's files until the step has been delegated or declined.
- **Mechanical edits:** any extract, inline, rename or multi-site rewrite done with a command the tools file lists under *Mechanical Edits*, named with its arguments.
- **Behaviour delta:** for each class of input the code handles, what it does before and after. Any difference not required by the goal is called out.
- **Invariants:** for anything the project's invariants constrain (a real-time path, a thread boundary, an ownership rule), why the step keeps them.
- **Verification:** the build target and test targets from `.claude/research.toml`, the tools file's *Verification* checks, the new or changed test (including any test the project's CLAUDE.md requires for this kind of change), and the manual check, with what to look for.
- **Rollback:** how to back the step out on its own.

## Risks
What could go wrong, how likely, how it would show up, and how the plan guards against it.

## Out of Scope
Related problems deliberately left for another proposal, and why.

## Goal
Only when the subject names a goal or criterion: for each item this proposal touches, where it stands now, after this proposal, and after every proposal from the same report. Name each item still short of the goal, and say that it needs a further research round.

## Decisions for the Owner
Only the owner's choices (§2), each with the options and a recommended answer. Approving the proposal accepts the recommendations unless the owner answers otherwise.
```

Depth is the point. Name the real functions at every step; a step that says "update the listener" without saying which listener, which callback and what it does differently is not finished.

## 4. Report back

In your reply give the proposal's path, its summary, the number of steps, its *Goal* section's items still short of the owner's goal (first, when there are any), and the *Decisions for the Owner* with their recommended answers. Do not start implementing. When the owner approves, set the Status line to `Approved`; implementation is `/implement`'s job, which checks only for drift since the proposal was written before building it — so the verification has to be done here.
