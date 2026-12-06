"""Write a new .claude/research.toml with the build keys read off the project's configured CMake
trees - the trees, the target that links the whole program, and the targets CTest runs - and
print what was found, in research-init's report format."""

import json
import os
import sys

from codebox_core.cmake import (
    TEST_ROOT_NAMES,
    configured_trees,
    ctest_targets,
    declared_targets,
    main_target as choose_main_target,
    project_name,
)


def main_target(tree, declared, tests):
    """A JUCE Standalone if there is one, else the target named after the project, else the first."""
    return choose_main_target(declared, tests, project_name(tree))


def write(path):
    """research.toml with the detected build keys and every other key at its default."""
    trees = configured_trees()
    build_dir = ""
    target = ""
    tests = []
    candidates = []
    if trees:
        build_dir = trees[0]
        declared = declared_targets(build_dir)
        tests = ctest_targets(build_dir, declared)
        candidates = [name for name in declared if name not in tests]
        target = main_target(build_dir, declared, tests)
    test_root = next((name for name in TEST_ROOT_NAMES if os.path.isdir(name)), "Tests")
    lines = ['analyst_profile = ".analyst/profile.md"',
             'issues_file     = ".claude/notes/ongoing-issues.md"',
             'tools_file      = ".claude/research-tools.md"',
             "",
             "build_dir    = %s" % json.dumps(build_dir),
             "build_trees  = %s" % json.dumps(trees),
             "build_target = %s" % json.dumps(target),
             "",
             "[test_targets]"]
    if tests:
        lines.append("%s = %s" % (test_root, json.dumps(tests)))
    lines += ["",
              "[pipeline]",
              'analyst       = "agy"',
              'analyst_model = ""',
              'review_model  = ""',
              'propose_model = ""',
              'implement_writer       = ""',
              'implement_writer_model = ""']
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as fh:
        fh.write("\n".join(lines) + "\n")
    print("  %-9s %s" % ("created", path))
    if trees:
        print("  %-9s %s in %s (trees: %s)" % ("build", target or "nothing", build_dir, ", ".join(trees)))
        print("  %-9s build_target chosen from: %s" % ("targets", ", ".join(candidates)))
        if tests:
            print("  %-9s %s" % ("tests", ", ".join(tests)))
    else:
        print("  %-9s no configured CMake tree found - set build_dir, build_target and [test_targets] by hand" % "build")


if __name__ == "__main__":
    write(sys.argv[1])
