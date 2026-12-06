---
description: Structural search and replace for C++ syntax trees
argument-hint: '<pattern>' '<template>' [path|file|class|all] [--where '<conditions>'] [--dry-run]
allowed-tools: Bash(refactor.rewrite:*), Read
---

Structural search and replace: a C++ pattern with placeholders, matched against the syntax tree tree-sitter builds for every file in scope, and rewritten through a template.

Pass `$ARGUMENTS` through with the pattern and template quoted:

    refactor.rewrite '($T) $X' 'static_cast<$T>($X)' Source Tests
    refactor.rewrite '($T) $X' 'static_cast<$T>($X)' all --where 'T not in juce::PixelARGB*' --dry-run
    refactor.rewrite 'static_cast<int>($X)' 'toInt($X)' Source/Graph --where 'X type juce::var'
    refactor.rewrite 'call($$$ARGS)' 'invoke(0, $$$ARGS)' Source/Audio

`$NAME` matches exactly one node (an expression, a type, a statement) and `$$$NAME` matches a run of sibling nodes, such as the arguments of a call. A name used twice must match the same tokens both times, and `$_` matches anything without binding.

The pattern is parsed as C++, matching by AST structure rather than raw text. Matches nest, and template placeholders automatically respect operator precedence and shed redundant parentheses.

`--where` narrows matches by placeholder content, with conditions joined by `and`:
- `T in int,float,double` or `T not in bool` (token-level matching)
- `X kind call_expression` (tree-sitter node kind)
- `X type juce::var` (libclang type resolution)

Scope can be paths under `Source/` or `Tests/`, file names, class names, or `all`. With none, it targets the file currently open in the editor.

Always recommend `--dry-run` first when exploring rewrites to print what would change without modifying files.

Every rewrite is verified by building the project's build target and recorded in history for `refactor.undo`.

If the script refuses, report the blocker verbatim and stop. Never fall back to manual text editing or regex search-and-replace.
