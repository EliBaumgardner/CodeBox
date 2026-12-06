#!/usr/bin/env python3
"""Stand-in for `treejev run <tree> --state-file <path> --json`.

The state decides the answer: `stub_action` is the final action, `stub_conf` its
confidence, `stub_crash` exits 1, `stub_garbage` prints text that is not JSON.
The tree must exist under ./treejev/trees/ or the run reports status "failed".
When STUB_COUNTER names a file, every call appends one line to it.
"""

import json
import os
import sys


def main():
    args = sys.argv[1:]
    if len(args) != 5 or args[0] != "run" or args[2] != "--state-file" or args[4] != "--json":
        print(f"stub: bad arguments {args}", file=sys.stderr)
        return 64
    tree_id = args[1]
    with open(args[3], encoding="utf-8") as handle:
        state = json.load(handle)

    counter = os.environ.get("STUB_COUNTER")
    if counter:
        with open(counter, "a", encoding="utf-8") as handle:
            handle.write(tree_id + "\n")

    if state.get("stub_crash"):
        print("boom", file=sys.stderr)
        return 1
    if state.get("stub_garbage"):
        print("this is not json")
        return 0
    if not os.path.isfile(os.path.join("treejev", "trees", tree_id + ".json")):
        print(json.dumps({"treeId": tree_id, "status": "failed", "finalAction": None,
                          "confidence": None, "decisionPath": [], "error": "tree not found"}))
        return 0
    print(json.dumps({"treeId": tree_id, "status": "completed",
                      "finalAction": state["stub_action"],
                      "confidence": state.get("stub_conf", 0.9),
                      "decisionPath": ["stub"], "error": None}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
