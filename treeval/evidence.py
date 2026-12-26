"""The evidence measurement: which of a claim's text searches look for a C or C++ name that more than one symbol
declares, so that their lines belong to all of them.

A text search (`rg`, `grep`, `git grep`) for a name lists every line the name is spelt on, and in a C++ tree a member
or function name is often declared by several classes at once: measured on SequenceTree on 2026-11-26 over 241
sampled symbols, `rg -n -w <name> Source Tests` found every site clangd's references found, but only 59% of its lines
for a function name and 13% for a data member were the symbol asked about. A claim about one symbol's uses, callers or
count that rests on such a search therefore rests on other symbols' lines too. This module measures the facts: it
reads each claim's `measured:` commands and keeps the text searches that found lines, span the files of more than one
class of the C or C++ code, and whose pattern is a name on its own - the shape that measurement was of: the name, or
names joined by `|`, with at most word boundaries, anchors and a call's opening parenthesis around it - and whose name
the project's headers and sources declare in two or more scopes (classes, or free functions of different files). A
pattern that pins the symbol by more than its name (`Owner::name`, `object.name(`, `Type name`, an assignment), a
search of one class's files, a search of a pipe's input, a search that found nothing and a search outside the C and
C++ code are left out. Whether the claim takes the kept search's lines as one symbol's uses, rather than only finding
the line it quotes, is a question of meaning, and the claim_evidence tree answers it (treeval/claims.py runs it). The
scopes come from codebox's declaration scanners over each root's edit roots, read once per check.
"""

from __future__ import annotations

import os
import re
import shlex
from collections import defaultdict
from pathlib import Path

MEASURED = re.compile(r"measured:\s*`([^`]+)`\s*(?:->\s*(.*?))?(?=\s*(?:measured:|quote:|\((?:verified|traced|suspected)\)|$))")
EMPTY = re.compile(r"\s*(?:no match|no output|no lines|no results|nothing|none\b|\(none\)|empty|0\b)", re.I)
SEGMENT = re.compile(r"\s*(\|\||\||&&|;)\s*")
RECURSIVE = {"-r", "-R", "--recursive", "--dereference-recursive"}
SEARCHERS = {"rg", "grep", "egrep", "fgrep", "ag", "ack"}
VALUE_OPTIONS = {"-g", "--glob", "-t", "--type", "-T", "--type-not", "-A", "-B", "-C", "-m", "--max-count",
                 "-f", "--file", "--include", "--exclude", "--exclude-dir", "-M", "--max-columns", "--sort"}
PATTERN_OPTIONS = {"-e", "--regexp"}
C_SUFFIXES = (".c",)
DECORATION = re.compile(r"\\[b<>]|\^|\$|\\s\*|\\?\(|\s")
IDENTIFIER = re.compile(r"[A-Za-z_]\w{2,}")
GLOB = re.compile(r"[*?\[]")
KEYWORDS = {"const", "auto", "void", "int", "float", "double", "bool", "char", "return", "if", "else", "for", "while",
            "class", "struct", "static", "override", "virtual", "public", "private", "protected", "new", "delete",
            "this", "true", "false", "nullptr", "std", "juce", "include", "define", "namespace", "using", "template",
            "typename", "noexcept", "nonblocking", "clang", "inline", "constexpr", "unsigned", "long", "short"}


known_workspaces: dict = {}


def workspace_at(root):
    """The refactor suite's reading of the project at root: its file kinds and source folders."""
    key = str(root)
    if key not in known_workspaces:
        from refactor.workspace import Workspace
        known_workspaces[key] = Workspace.from_root(key)
    return known_workspaces[key]


def code_suffixes(root) -> frozenset:
    """Every suffix a C or C++ file may carry in the project at root: the shared lists with what
    the project adds under [files], and C."""
    return frozenset(C_SUFFIXES + workspace_at(root).cxx_suffixes())


def implements(file: Path, roots: list[Path]) -> bool:
    """Whether a file under one of the roots is a C or C++ file that defines what another
    declares: a source file, or a module unit whose module line names the module alone."""
    for root in roots:
        if file.resolve().is_relative_to(root.resolve()):
            if file.suffix in C_SUFFIXES:
                return True
            return workspace_at(root.resolve()).implements(os.path.relpath(file.resolve(), root.resolve()))
    return False


def searches(command: str) -> list[tuple[str, list[str]]]:
    """(pattern, paths) of every text search in a measured command, a pipeline or a chain of commands included."""
    found = []
    parts = SEGMENT.split(command)
    for position in range(0, len(parts), 2):
        segment = parts[position]
        piped = position > 0 and parts[position - 1] == "|"
        try:
            words = shlex.split(segment)
        except ValueError:
            continue
        if not words:
            continue
        program = os.path.basename(words[0])
        rest = words[1:]
        if program == "git" and rest[:1] == ["grep"]:
            rest = rest[1:]
        elif program not in SEARCHERS:
            continue
        pattern, positional, index, literal = None, [], 0, False
        while index < len(rest):
            word = rest[index]
            if literal or not word.startswith("-") or word == "-":
                positional.append(word)
            elif word == "--":
                literal = True
            elif word in PATTERN_OPTIONS and index + 1 < len(rest):
                pattern = rest[index + 1]
                index += 1
            elif word.startswith("--regexp="):
                pattern = word.split("=", 1)[1]
            elif word in VALUE_OPTIONS:
                index += 1
            index += 1
        if pattern is None and positional:
            pattern = positional.pop(0)
        reads_input = not positional and (piped or program in SEARCHERS - {"rg", "ag", "ack"} and not RECURSIVE & set(rest))
        if pattern is not None and not reads_input:
            found.append((pattern, positional))
    return found


def searched_names(pattern: str) -> set[str]:
    """The names a search pattern looks for when it is names alone, or none when it pins more than a name."""
    names = set()
    for alternative in pattern.split("|"):
        bare = DECORATION.sub("", alternative)
        if not IDENTIFIER.fullmatch(bare) or bare in KEYWORDS:
            return set()
        names.add(bare)
    return names


class NameScopes:
    """Which scopes declare each name in the C and C++ code under the roots' edit roots, scanned on first use."""

    def __init__(self, roots: list[Path]):
        self.roots = roots
        self.scopes: dict[str, set[str]] | None = None
        self.folders: list[Path] = []

    def load(self) -> dict[str, set[str]]:
        if self.scopes is not None:
            return self.scopes
        from refactor.reading.cxx_scan import scan_functions, scan_members
        from refactor.workspace import Workspace
        scopes: dict[str, set[str]] = defaultdict(set)
        files = []
        for root in self.roots:
            workspace = Workspace.from_root(str(root))
            for edit_root in dict.fromkeys(workspace.edit_roots or (workspace.sources,)):
                folder = (root / edit_root).resolve()
                if not folder.is_dir():
                    continue
                found = [os.path.join(base, name) for base, _, names in os.walk(folder)
                         for name in names if Path(name).suffix in code_suffixes(root)]
                if found:
                    self.folders.append(folder)
                    files += found
        if files:
            for owner, members in scan_members(files).items():
                for name in members:
                    scopes[name].add(owner)
            for function in scan_functions(files):
                scopes[function.name].add(function.owner or f"free function in {os.path.basename(function.file)}")
        self.scopes = scopes
        return scopes

    def covers_code(self, paths: list[str]) -> bool:
        """Whether a search over these paths reads the files of more than one class in the scanned C and C++ code: a
        folder of it, or files and globs of more than one stem (`ValueField.*` and `ValueField.cpp` are one class's)."""
        self.load()
        if not paths:
            return bool(self.folders)
        files = 0
        stems = set()
        for written in paths:
            stem = os.path.basename(written).split(".")[0]
            if GLOB.search(stem) or not stem:
                return True
            if GLOB.search(written):
                stems.add(stem)
                continue
            for root in self.roots:
                target = (root / written).expanduser().resolve()
                if target.is_dir() and any(folder == target or folder.is_relative_to(target) or target.is_relative_to(folder)
                                           for folder in self.folders):
                    return True
                if target.is_file() and target.suffix in code_suffixes(root):
                    files += 1
                    stems.add(stem)
                    break
        return len(stems) > 1


def candidates(claim: str, names: NameScopes) -> list[dict[str, str]]:
    """Each text search of a claim's measurements that looks for a name alone, across the files of more than one class,
    found lines, and whose name two or more scopes declare: {search, result, name, scopes}, for the claim_evidence tree
    to judge whether the claim takes those lines as one symbol's."""
    found = []
    for command, result in MEASURED.findall(claim):
        if result and EMPTY.match(result):
            continue
        for pattern, paths in searches(command):
            bare = searched_names(pattern)
            if not bare or not names.covers_code(paths):
                continue
            scopes = names.load()
            for name in sorted(bare):
                declared = sorted(scopes.get(name, ()))
                if len(declared) < 2:
                    continue
                shown = [f"{scope}::{name}" if not scope.startswith("free function") else f"{name} ({scope})"
                         for scope in declared]
                found.append({"search": command, "result": result or "not given", "name": name,
                              "scopes": ", ".join(shown)})
    return found


def problem(claim: str, candidate: dict[str, str]) -> str:
    """The problem a judged candidate is reported as, in the shape the correction prompt reads."""
    shown = candidate["scopes"].split(", ")
    more = ""
    if len(shown) > 6:
        more = f" and {len(shown) - 6} more"
    return (f"`{candidate['search']}` searches the text for {candidate['name']}, which {len(shown)} scopes declare "
            f"({', '.join(shown[:6])}{more}), and this claim takes its lines as the uses of one of them: measure that one "
            f"with `refactor.refs <Owner>::{candidate['name']}` (or `refactor.callers` for its calls) and cite that, or "
            f"move the claim under Open: {claim}")
