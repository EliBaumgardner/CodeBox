---
name: feature
description: Turn the owner's description of a new feature into two documents under .claude/context/Features — a feature description (what the feature is, in the owner's terms, confirmed with them) and a technical implementation plan that /implement builds from. Use when the user runs /feature or describes a new feature they want written up before it is built.
argument-hint: "<the feature, described in your own words>"
---

# /feature — write up a new feature

A feature arrives as the owner's own description of something the project does not do yet. This skill turns it into two documents, in order:

1. **The feature description** — what the feature is and how the user works with it, in the owner's terms. It is written only after the questions it raises have been asked, and it is confirmed by the owner before anything technical is written.
2. **The technical implementation** — the components the feature needs and a numbered plan to build them, at the same depth as a `/propose` proposal. `/implement` builds from it directly; there is no separate proposal stage.

```
.claude/context/Features/
├── FeatureDescriptions/<FeatureName>.md        what the feature is
└── TechnicalImplementation/<FeatureName>.md    how it is built, step by step
```

Both documents of one feature share a file name, in PascalCase with no spaces or underscores (`Ornaments.md`). You do **not** change any code while running this skill.

Arguments: `$ARGUMENTS`

## 0. Name the feature and check it is new

- If `$ARGUMENTS` is empty, ask the owner to describe the feature and stop.
- Pick a short name for the feature from the description.
- Look through `.claude/context/Features/FeatureDescriptions/` and `.../TechnicalImplementation/` for a document with that name **or about the same feature under another name** — read the titles and summaries, not only the file names. If one exists, **stop**: tell the owner the feature already exists, give both paths and the description's Status line, and do nothing else. Never overwrite, extend or duplicate an existing feature's documents.
- Create the two folders if the project does not have them yet.
- A `.claude/research.local.toml`, if present, overrides `.claude/research.toml` key by key for this machine; read both.

## 1. Understand the request

- Read the owner's description closely. Separate what they stated from what you would be assuming.
- Read the project's CLAUDE.md for the model the feature lands in: its architecture, its invariants, and the vocabulary its users and owner already use. Read enough of the code the feature would sit beside to ask questions grounded in it.
- If the owner split the feature into parts or phases (for example *creation first, deployment later*), keep that split. Note which part they want worked on now.

## 2. Ask before writing

Ask about everything the description leaves open that would change what gets built. Use AskUserQuestion: one question per open point, at most four per call, your recommendation first and marked as such.

- Ask in the owner's terms, with a concrete example from the product (what the user would see or hear). No coined jargon, and never re-ask something the owner already settled.
- **When the request maps onto several mechanics or several reasonable designs, ask which one** — never pick silently.
- Never offer an option that changes how existing work behaves (for example, how an existing project sounds or looks) unless the owner asked for that change.
- Points that only matter for a later phase can wait: list them under *Open Questions* instead of asking now.

Keep asking until you could explain the feature back to the owner without guessing.

## 3. Write the feature description

Write `.claude/context/Features/FeatureDescriptions/<FeatureName>.md` in this shape:

```
# <Feature name>

> Status: Draft | Confirmed
> Written <YYYY-MM-DD> at <commit>.

## In the Owner's Words
The owner's description, quoted verbatim.

## Summary
Three to five sentences: what the feature is, who uses it, and what it adds to the product.

## Parts
Each part or phase of the feature, what it covers, and which one is being worked on now.

## How the User Works With It
A step-by-step walkthrough of the feature in use, with a concrete example (for instance, building one specific thing with it from start to finish).

## Behaviour
The rules the feature follows: what it produces, what it changes, what it never changes, and its edge cases.

## Settled Decisions
Each question asked in step 2 and the owner's answer.

## Open Questions
What is still undecided, and which part it blocks.

## Out of Scope
What the feature deliberately does not do, and why.
```

Describe the feature, not the code: no classes, files or functions here. Then give the owner the path and a short summary, and ask them to confirm it or correct it. Make every correction they ask for. When they confirm, set the Status line to `Confirmed`. Do not write the technical document until then.

## 4. Understand where the feature lands in the code

Work through every item below against the code at `HEAD`, for the part being worked on now. Record `git rev-parse --short HEAD`.

- **API surface** — every existing function, type and member the feature touches or extends, and every caller of each (use clangd or the *Measurement* commands of the project's tools file — `tools_file` in `.claude/research.toml`, default `.claude/research-tools.md` — not memory).
- **Structure** — which classes would own the new pieces, how they are composed into what exists, and which part of the architecture the project's CLAUDE.md assigns each to.
- **Data flow** — how the feature's data is created, stored, saved and restored, and how it reaches every thread that reads it.
- **Invariants touched** — which of the model invariants in CLAUDE.md and the Project Design Rules (CLAUDE.md, or the file `rules_file` names under `[gates]` in `.claude/refactor.toml`) the feature or its plan touches, and how each is kept.
- **Broader API** — the classes that compose the ones involved, and the design they follow. Repeat the pass one level up.
- **Comparable code** — anything existing that already does part of the job, so the plan reuses it instead of building it again.

## 5. Write the technical implementation

Lay out the realistic approaches before choosing one. For each, give what it adds, what it costs, what it risks, and whether it can be written under the project's design rules. When a plan touches a feature gate (see the Key Design Rule on feature gates), each approach says what it does to the cost of the gate's next feature. The new feature arrives as classes of its own that the gate routes to, never as new states and handlers written into the gate. Recommend one approach. Anything with several reasonable designs, and anything the design rules say to ask about first, goes under *Decisions for the Owner*. It is never planned as settled.

Write `.claude/context/Features/TechnicalImplementation/<FeatureName>.md` in this shape:

```
# <Feature name> — Technical Implementation

> Status: Draft | Approved | In progress | Implemented
> Written <YYYY-MM-DD> at <commit>. Describes: FeatureDescriptions/<FeatureName>.md (part: <part being built>)

## Summary
Three to five sentences: what gets built, the recommended approach, and the plan's size.

## Components
Every new piece the feature needs — classes, data (document properties, saved state), audio-side data, UI components, script or file formats — each with its one job, its owner, and the directory it belongs in.

## Where It Lands
### API Surface
Every existing function, type and member the feature touches or extends, with its callers.
### Structure
How the new components are composed into the existing owners.
### Data Flow
How the feature's data is created, stored, saved, restored and read, thread by thread, as a short diagram if it helps.
### Invariants
Each model invariant or project rule the feature touches, and how the plan keeps it.

## Approaches Considered
Each realistic approach: what it adds, cost, risk, fit with the project's design rules. Then the recommendation and why.

## Plan
Numbered steps, ordered so each one leaves something the owner can try and the tree building with the tests passing. For each step:

### Step N — <name>
- **Goal:** what this step achieves on its own.
- **Changes:** files, classes, functions and members, new and existing, and exactly what each gets. Code sketches, where given, follow the project's design rules. New source files are registered with the build.
- **Writer:** only when `implement_writer` is set under `[pipeline]` in `.claude/research.toml`. `delegate` when the step's edits are fully named, need no design choice, can be pinned by tests written first, and stay off real-time, threading, ownership and constructor-parameter code; `claude` otherwise.
- **Files:** with a Writer line, every file the step edits, comma-separated. `/implement`'s delegate gate refuses Claude's own edits to a delegated step's files until the step has been delegated or declined.
- **Mechanical edits:** any extract, inline, rename or multi-site rewrite done with a command the tools file lists under *Mechanical Edits*, named with its arguments.
- **Behaviour delta:** what the user can do after this step that they could not before, and confirmation that nothing existing behaves differently.
- **Invariants:** for anything the project's invariants constrain (a real-time path, a thread boundary, an ownership rule), why the step keeps them.
- **Verification:** the build target and test targets from `.claude/research.toml`, the tools file's *Verification* checks, the new tests (including any test the project's CLAUDE.md requires for this kind of change), and the manual check, with what to look for.
- **Rollback:** how to back the step out on its own.

## Risks
What could go wrong, how likely, how it would show up, and how the plan guards against it.

## Later Parts
The parts of the feature this plan does not build, and what this plan leaves in place for them.

## Decisions for the Owner
Every open choice, with the options and your recommendation. Implementation does not start until these are answered.
```

Depth is the point. Name the real functions at every step. A step that says "add it to the canvas" without saying which class owns it, who constructs it and what it receives is not finished.

## 6. Report back

Under headers: both documents' paths, the technical summary, the number of steps, and the *Decisions for the Owner* as questions. Do not start implementing. When the owner approves, set the technical document's Status line to `Approved`. `/implement <FeatureName>` builds it.
