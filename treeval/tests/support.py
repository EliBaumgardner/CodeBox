"""Shared fixtures: a project root holding one tree, the stub treejev, dataset rows."""

import json
import os
import stat
import tempfile

STUB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "stub_treejev.py")


def make_root(tree_id="skill_select", body=None):
    root = tempfile.mkdtemp(prefix="treeval-root-")
    trees = os.path.join(root, "treejev", "trees")
    os.makedirs(trees)
    with open(os.path.join(trees, tree_id + ".json"), "w", encoding="utf-8") as handle:
        json.dump(body or {"id": tree_id, "nodes": []}, handle)
    mode = os.stat(STUB).st_mode
    os.chmod(STUB, mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return root


def row(row_id, label, action, split=None, **extra):
    state = {"prompt": f"prompt text for {row_id}", "stub_action": action}
    state.update(extra)
    item = {"id": row_id, "state": state, "label": label}
    if split:
        item["split"] = split
    return item


def write_jsonl(path, rows):
    with open(path, "w", encoding="utf-8") as handle:
        for item in rows:
            handle.write(json.dumps(item) + "\n")


def read_jsonl(path):
    with open(path, encoding="utf-8") as handle:
        return [json.loads(line) for line in handle if line.strip()]
