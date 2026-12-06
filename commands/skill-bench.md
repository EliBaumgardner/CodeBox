---
description: Run, evaluate, compare, or scaffold modular A/B skill benchmarks across any skill and repository via CodeBox and TreeJev.
argument-hint: "<eval|run|compare|scaffold> [options]"
allowed-tools: Bash(*/bin/skill-bench *)
---

# /codebox:skill-bench

Modular iterative A/B skill benchmark runner powered by `TreeJev` (`treejev bench skill-eval`, `skill-compare`, `skill-scaffold`) and exposed to MCP agents via `treejev_skill_eval`, `treejev_skill_compare`, and `treejev_skill_scaffold`. Works for any skill (`research`, `review`, `refactor`, `proposal`, etc.) and tracks git revisions across codebase changes.

## Usage

**1. Scaffold a new benchmark suite for any skill:**
```bash
"${CLAUDE_PLUGIN_ROOT}/bin/skill-bench" scaffold --skill review --out /path/to/TreeJev/benchmarks/review-skill-suite.jsonl
```

**2. Evaluate existing paired reports (any custom prefix or default):**
```bash
"${CLAUDE_PLUGIN_ROOT}/bin/skill-bench" eval \
  --repo /path/to/repo \
  --reports /path/to/repo/.gemini \
  --skill-name research \
  --suite /path/to/TreeJev/benchmarks/research-skill-suite.jsonl \
  --out /path/to/TreeJev/benchmarks/out/skill-eval \
  --note "iteration-1"
```

**3. Clean, run live Control vs. Skill passes, and auto-evaluate:**
```bash
"${CLAUDE_PLUGIN_ROOT}/bin/skill-bench" run \
  --repo /path/to/repo \
  --suite /path/to/TreeJev/benchmarks/research-skill-suite.jsonl \
  --skill "${CLAUDE_PLUGIN_ROOT}/analyst/analysis/SKILL.md" \
  --skill-name research \
  --out /path/to/repo/.gemini \
  --eval-out /path/to/TreeJev/benchmarks/out/skill-eval \
  --agent agy \
  --clean \
  --note "iteration-2"
```

**4. Compare two saved runs (Skill v1 vs. v2 or Commit A vs. Commit B):**
```bash
"${CLAUDE_PLUGIN_ROOT}/bin/skill-bench" compare --a <runA_dir> --b <runB_dir>
```

Run `"${CLAUDE_PLUGIN_ROOT}/bin/skill-bench" $ARGUMENTS` and present the resulting Markdown scorecard.
