#!/usr/bin/env python3
"""Say whether a base class of a class declares a function, so refactor-gate.sh can tell a member
pulled up into a base class from a function inlined by hand: when the name is still declared in a
base, the calls that remain resolve through it and nothing was decapsulated.

Run as `base-declares.py <project root> <header> <class> <name>`. The header is the file that
declares the class, a header or a module interface unit; its base classes are looked up by file name in the project's include
directories and in the folders of the files it compiles, where a module unit sits (both from the
first compile_commands.json found under the project), skipping third-party trees, and searched recursively through their own bases. It exits 0 and prints the
header that declares the name, or exits 1 and prints nothing."""

import glob
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from codebox_core.cxx_files import HEADER_SUFFIXES, MODULE_SUFFIXES

SKIPPED_TREES = ("/JUCE/", "/Catch2/", "/cmake-build", "/generated-includes", "/JuceLibraryCode", "/opt/", "/Applications/")
SEARCH_DEPTH = 3
BASE_DEPTH = 4


def read(path):
    """The text of a file, or nothing when it cannot be read."""
    try:
        with open(path, encoding="utf-8") as handle:
            return handle.read()
    except OSError:
        return ""


def include_directories(root):
    """The folders a base class's file is looked for in, from the first compile_commands.json
    under the project: its own include directories, then the folder of every file it compiles,
    which is where a module unit is found since no include directory leads to one."""
    pattern = os.path.join(root, "cmake-build*", "compile_commands.json")
    for database in sorted(glob.glob(pattern)):
        try:
            with open(database, encoding="utf-8") as handle:
                entries = json.load(handle)
        except (OSError, ValueError):
            continue
        found = []
        for entry in entries:
            for flag in re.findall(r"-I(\S+)|-isystem\s+(\S+)", entry.get("command", "")):
                directory = os.path.normpath(flag[0] or flag[1])
                if directory not in found and not any(tree in directory + "/" for tree in SKIPPED_TREES):
                    found.append(directory)
        for entry in entries:
            directory = os.path.dirname(os.path.normpath(os.path.join(entry.get("directory", ""), entry.get("file", ""))))
            if directory not in found and not any(tree in directory + "/" for tree in SKIPPED_TREES):
                found.append(directory)
        return found
    return []


def find_header(name, directories):
    """The path of the header or module unit named `name` under the directories, searched a few
    levels down, or nothing."""
    for directory in directories:
        base_depth = directory.rstrip(os.sep).count(os.sep)
        for current, subdirectories, files in os.walk(directory):
            if current.count(os.sep) - base_depth >= SEARCH_DEPTH:
                subdirectories[:] = []
            for suffix in HEADER_SUFFIXES + MODULE_SUFFIXES:
                if name + suffix in files:
                    return os.path.join(current, name + suffix)
    return ""


def base_names(text, class_name):
    """The unqualified names of the classes `class_name` derives from in `text`."""
    declaration = re.search(r"\b(?:class|struct)\s+" + re.escape(class_name) + r"\b[^{;]*?:\s*([^{;]*)\{", text, re.S)
    if declaration is None:
        return []
    names = []
    for part in declaration.group(1).split(","):
        part = re.sub(r"\b(public|protected|private|virtual)\b", "", part)
        part = re.sub(r"<.*", "", part).strip()
        if part:
            names.append(part.split("::")[-1])
    return names


def declaring_header(root_header, class_name, function_name, directories, depth):
    """The header of a base of `class_name` that declares `function_name`, or nothing."""
    if depth <= 0:
        return ""
    declared = re.compile(r"\b" + re.escape(function_name) + r"\s*\(")
    for base in base_names(read(root_header), class_name):
        header = find_header(base, directories)
        if header and declared.search(read(header)):
            return header
        if header:
            inherited = declaring_header(header, base, function_name, directories, depth - 1)
            if inherited:
                return inherited
    return ""


def main(arguments):
    """Print the header that declares the function in a base class, and report whether one does."""
    root, header, class_name, function_name = arguments
    found = declaring_header(header, class_name, function_name, include_directories(root), BASE_DEPTH)
    if found:
        print(found)
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]) if len(sys.argv) == 5 else 2)
