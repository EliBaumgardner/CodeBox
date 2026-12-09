### How to Systematically Solve Problems 
**These are negotiable principles for solving problems in the project but generally should always be adhered to**

- Verify that you have fully applied of these principles after applying them
- Carefully analyze the entire API the code affects
- Closely observe the structure of the API the code affects
- Understand the data flow of the relevant API section
- Verify that the relevant code follows all rules in the Key Design Rules section, first when the edit list or a recommended edit is written and again on the finished code. The gates machine-check only some of the rules, and only after the code exists, so their silence is never this verification
- Build the design the owner stated. When the owner has said what a concept is or where it belongs, the plan puts it there and the state that represents it follows from it. That the requested behaviour works without it, or that a step saves work, is never a reason to build it differently: a departure is argued on what the design is for, and asked about before the edit, not disclosed in the report afterwards
- Verify that the relevant code does not change behavior unexpectantly, or introduce new bugs
- Analyze the broader API the smaller section of the API affects (a class is composed in another class, both should be understood)
- Closely observe the general design of the broader API and verify the relevant code follows it fully
- Reapply the same principles from the second step to the broader API and repeat

### Working With the Key Design Rules

**The Key Design Rules state what the code must look like. This section states what to do about them.**

- If you think a short function is justified because it names a larger process, **ask before writing it**; do not grant yourself that exception to the wrapper rule.
- A function that is the class's core purpose is exempt from the wrapper rule only when it is **declared, not self-certified** - add the entry to `core_purpose_api` under `[gates]` in the project's `.claude/refactor.toml` so the gate exempts it and the list stays readable as the class's sanctioned API, and **ask before adding one**.
- Layout is decided while the code is written, never left for a gate to find. Before a run of declarations is finished, read the names and initializers in it and stand apart the ones that share a word, a call or one concept, as the grouping rule says; the same goes for every other layout rule. A gate reads the code afterwards and sees only part of what a reader sees, so a block written as one run because the gate would accept it is a block written wrong, and regrouping it later costs a second pass.
- `refactor.find together 'count >= 2'` lists the member sets a class writes as one unit across its header's groups, which is how a concept is found by use for the grouping rule.
- If you are about to flag a rule deviation in your report, **stop and ask instead**. A disclosed violation is still a violation; reporting it is not permission, and the design-rule hook only machine-checks some of these rules - its silence on the rest is coverage, not a verdict.
