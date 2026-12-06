---
description: Automatically apply constexpr to constants, constructors, operators, and functions
argument-hint: [path|file|class|all]
allowed-tools: Bash(refactor.const_exper:*), Read
---

Automatically analyze and apply `constexpr` to constants, constructors, comparison operators, accessors/getters, and static helper functions where compile-time evaluation is valid.

Pass `$ARGUMENTS` through as it stands:

    refactor.const_exper $ARGUMENTS

The argument can be a file path, directory, bare file name, class name, or `all`:

    refactor.const_exper Source/Audio/TraversalLogic.h    one file
    refactor.const_exper /Source/Audio/AudioUIBridge.h   leading slash resolved to project root
    refactor.const_exper NodeStateTable.h               found by basename
    refactor.const_exper NodeStateTable                 found by class name
    refactor.const_exper Source/Audio                   all files under directory
    refactor.const_exper all                            every translation unit in project
    refactor.const_exper                                file open in the editor

Options:
    --dry-run      Print what would be rewritten without modifying files
    --no-build     Apply candidates without compiler verification

Every rewrite is formatted with `clang-format`, verified by building the project's `build_target`, and recorded to history so `refactor.undo` can revert it.
