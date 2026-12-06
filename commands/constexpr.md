---
description: Automatically apply constexpr to constants, constructors, operators, and functions
argument-hint: [path|file|class|all]
allowed-tools: Bash(refactor.constexpr:*), Read
---

Automatically analyze and apply `constexpr` to constants, constructors, comparison operators, accessors/getters, and static helper functions where compile-time evaluation is valid.

Pass `$ARGUMENTS` through as it stands:

    refactor.constexpr $ARGUMENTS

This is an alias for `refactor.const_exper`.
