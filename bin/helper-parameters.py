#!/usr/bin/env python3
"""Functions this turn created that only their own class or file calls, and that take more
parameters than a helper may: a helper needing that much of its caller was never separable from it,
and the code is better split into steps its own caller runs in turn, or the repeating parameters
gathered into a struct. Prints one finding per function, and nothing when there are none.

usage: helper-parameters.py --max N [--touched <file of file:line>] <implementing file> ..."""

import argparse
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from refactor.reading.cxx_scan import parse_params, scan_functions, scan_members
from refactor.workspace import source_files


def touched_lines(path):
    """The set of (file, line) pairs the turn added, or None when every function counts."""
    if not path:
        return None
    added = set()
    with open(path) as handle:
        for row in handle:
            name, _, number = row.strip().rpartition(":")
            if number.isdigit():
                added.add((name, int(number)))
    return added


def is_helper(func, members):
    """A function nothing outside its class or file can call: free in a .cpp, or private."""
    if func.kind == "ctor":
        return False
    if not func.owner:
        return True
    return members.get(func.owner, {}).get(func.name) == "private"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--max", type=int, default=4)
    parser.add_argument("--touched", default="")
    parser.add_argument("files", nargs="*")
    opts = parser.parse_args()
    added = touched_lines(opts.touched)
    members = scan_members(source_files())
    for func in scan_functions(opts.files):
        params = parse_params(func.signature)
        if len(params) <= opts.max or not is_helper(func, members):
            continue
        if added is not None and (func.file, func.start) not in added:
            continue
        name = "%s::%s" % (func.owner, func.name) if func.owner else func.name
        print("  %s:%d  %s takes %d parameters (limit %d)" % (func.file, func.start, name, len(params), opts.max))
    return 0


sys.exit(main())
