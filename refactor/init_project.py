"""refactor.init: write the project's refactor.toml from what the project already shows - its source
tree, the CMake build trees configured in it, and the targets CMake declared there - and keep the
local settings file out of git. A config the project already has is never overwritten."""

import json
import os
import subprocess
import tomllib

from codebox_core.cmake import (
    TEST_ROOT_NAMES,
    configured_trees as _configured_trees,
    ctest_targets as _ctest_targets,
    declared_targets as _declared_targets,
    main_target,
    project_name as _project_name,
)
from refactor.workspace import CONFIG_FILE, ROOT

SOURCE_NAMES = ("Source", "src", "source", "lib")
LOCAL_CONFIG = os.path.join(".claude", "refactor.local.toml")


def configured_trees():
    return _configured_trees(ROOT)


def declared_targets(tree):
    return _declared_targets(tree, ROOT)


def ctest_targets(tree, declared):
    return _ctest_targets(tree, declared, ROOT)


def project_name(tree):
    return _project_name(tree, ROOT)


def detect():
    """Every setting refactor.init can read off the project, and what it read each one from."""
    sources = next((name for name in SOURCE_NAMES if os.path.isdir(os.path.join(ROOT, name))), ".")
    test_root = next((name for name in TEST_ROOT_NAMES if os.path.isdir(os.path.join(ROOT, name))), "")
    trees = configured_trees()
    found = {"sources": sources, "edit_roots": [sources], "build_dir": "", "build_trees": trees,
             "build_target": "", "test_targets": {}, "candidates": []}
    if test_root:
        found["edit_roots"].append(test_root)
    if trees:
        declared = declared_targets(trees[0])
        tests = ctest_targets(trees[0], declared)
        found["build_dir"] = trees[0]
        found["candidates"] = [name for name in declared if name not in tests]
        found["build_target"] = main_target(declared, tests, project_name(trees[0]))
        if tests:
            found["test_targets"] = {test_root or sources: tests}
    return found


def config_text(found, gates):
    """refactor.toml for what was detected, with an empty [gates] table when the gates are wanted."""
    lines = ["sources      = %s" % json.dumps(found["sources"]),
             "edit_roots   = %s" % json.dumps(found["edit_roots"]),
             "build_dir    = %s" % json.dumps(found["build_dir"]),
             "build_trees  = %s" % json.dumps(found["build_trees"]),
             "build_target = %s" % json.dumps(found["build_target"]),
             "",
             "[test_targets]"]
    for tree, targets in found["test_targets"].items():
        lines.append("%s = %s" % (tree, json.dumps(targets)))
    if gates:
        lines += ["", "[gates]"]
    return "\n".join(lines) + "\n"


def ignore_local():
    """Keep the local settings file out of git: already ignored, newly ignored, or no repository."""
    probe = subprocess.run(["git", "check-ignore", "-q", LOCAL_CONFIG], cwd=ROOT,
                           capture_output=True)
    if probe.returncode == 0:
        return "already ignored by git"
    if probe.returncode != 1:
        return "not in a git repository, nothing to ignore"
    ignore = os.path.join(ROOT, ".gitignore")
    lead = ""
    if os.path.isfile(ignore):
        with open(ignore) as fh:
            text = fh.read()
        if text and not text.endswith("\n"):
            lead = "\n"
    with open(ignore, "a") as fh:
        fh.write(lead + LOCAL_CONFIG + "\n")
    return "added to .gitignore"


def cmd_init(opts):
    """Write refactor.toml from what the project shows, or leave an existing one alone - adding an
    empty [gates] table to it when --gates asks for the gates and it has none."""
    report = []
    if CONFIG_FILE is not None:
        rel = os.path.relpath(CONFIG_FILE, ROOT)
        with open(CONFIG_FILE, "rb") as fh:
            existing = tomllib.load(fh)
        if opts.gates and "gates" not in existing:
            with open(CONFIG_FILE, "a") as fh:
                fh.write("\n[gates]\n")
            report.append(("updated", "%s (an empty [gates] table turns the gates on)" % rel))
        else:
            report.append(("exists", "%s (left unchanged)" % rel))
    else:
        found = detect()
        path = os.path.join(ROOT, ".claude", "refactor.toml")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as fh:
            fh.write(config_text(found, opts.gates))
        report.append(("created", os.path.relpath(path, ROOT)))
        report.append(("sources", "%s, edit roots %s" % (found["sources"], ", ".join(found["edit_roots"]))))
        if found["build_trees"]:
            report.append(("build", "%s in %s (trees: %s)" % (found["build_target"] or "nothing",
                                                              found["build_dir"],
                                                              ", ".join(found["build_trees"]))))
            report.append(("targets", "build_target chosen from: %s" % ", ".join(found["candidates"])))
        else:
            report.append(("build", "no configured CMake tree found - build_target is empty, so "
                                    "edits are not build-verified until it is set"))
        for tree, targets in found["test_targets"].items():
            report.append(("tests", "%s, built when a file under %s/ changes" % (", ".join(targets), tree)))
        if opts.gates:
            report.append(("gates", "on - an empty [gates] table"))
        else:
            report.append(("gates", "off - run refactor.init --gates to turn them on"))
    report.append(("local", "%s: %s" % (LOCAL_CONFIG, ignore_local())))
    print("refactor.init in %s" % ROOT)
    for label, text in report:
        print("  %-9s %s" % (label, text))
    return 0
