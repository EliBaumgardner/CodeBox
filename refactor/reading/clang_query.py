"""clang-query binary discovery, compile database helpers, and AST matcher execution."""

import json
import os
import re
import shlex
import shutil
import subprocess
import tempfile

from ..workspace import BUILD_TREES, DEFAULT_WORKSPACE, ROOT, SOURCES, Refusal, beside, implements, read, source_files
from .cxx_ast import compile_flags, macos_sdk, nearest_entry


HEADER_UNIT = "-fmodule-header"


def relative(path):
    """A clang-reported absolute path as the project-relative one reports use."""
    return os.path.relpath(os.path.realpath(path), os.path.realpath(ROOT))


def clang_query():
    """The clang-query binary, or the refusal that names how to install it."""
    found = shutil.which("clang-query")
    if found:
        return found
    for base in ("/opt/homebrew/opt/llvm/bin", "/usr/local/opt/llvm/bin"):
        candidate = os.path.join(base, "clang-query")
        if os.path.exists(candidate):
            return candidate
    raise Refusal("clang-query is not installed - run 'brew install llvm', which ships it "
                  "in clang-tools-extra")


def compile_database():
    """The build tree holding compile_commands.json, or the refusal that names how to make one."""
    for tree in BUILD_TREES:
        if os.path.exists(os.path.join(ROOT, tree, "compile_commands.json")):
            return os.path.join(ROOT, tree)
    raise Refusal("no compile_commands.json in %s - reconfigure with "
                  "-DCMAKE_EXPORT_COMPILE_COMMANDS=ON" % " or ".join(BUILD_TREES))


def sdk_arguments():
    """The -isysroot clang-query needs when it is not the compiler the database was written for."""
    sdk = macos_sdk()
    if not sdk:
        return []
    return ["--extra-arg=-isysroot", "--extra-arg=" + sdk]


def include_roots():
    """The project's own folders the build searches for a quoted name, as project-relative paths:
    every -I folder of the compile database that lies inside the project."""
    roots = []
    with open(os.path.join(compile_database(), "compile_commands.json")) as fh:
        entries = json.load(fh)
    for entry in entries:
        words = shlex.split(entry["command"])
        for at, word in enumerate(words):
            folder = None
            if word == "-I" and at + 1 < len(words):
                folder = words[at + 1]
            elif word.startswith("-I"):
                folder = word[2:]
            if not folder:
                continue
            rel = relative(os.path.join(entry["directory"], folder))
            if not rel.startswith("..") and not os.path.isabs(rel) and rel not in roots:
                roots.append(rel)
    return roots


def named_file(name, rel, roots):
    """The project file a quoted include or import names from `rel`: the one beside the file
    first, then the one under a folder the build searches. None when it is not the project's."""
    for folder in [os.path.dirname(rel)] + roots:
        candidate = os.path.normpath(os.path.join(folder, name))
        if os.path.isfile(os.path.join(ROOT, candidate)):
            return candidate
    return None


def project_includes():
    """{file: the project headers it includes or imports directly} for everything under Source/."""
    table = {}
    roots = include_roots()
    for rel in source_files():
        found = []
        for line in read(rel).split("\n"):
            named = re.match(r'\s*(?:#\s*include|(?:export\s+)?import)\s*"([^"]+)"', line)
            if named:
                target = named_file(named.group(1), rel, roots)
                if target:
                    found.append(target)
        table[rel] = found
    return table


def unit_holding(rel, every, includes):
    """A unit whose translation unit contains the header: the file beside it for preference, else
    one that includes it."""
    for sibling in beside(rel):
        if sibling in every:
            return sibling
    for unit in every:
        seen = set()
        stack = [unit]
        while stack:
            current = stack.pop()
            if current == rel:
                return unit
            for nxt in includes.get(current, []):
                if nxt not in seen:
                    seen.add(nxt)
                    stack.append(nxt)
    return None


def database_files(builddir):
    """(the files the compile database compiles as units of their own, the headers it compiles as
    header units), as project-relative paths. A header unit is compiled to be imported; a tool
    that only checks syntax cannot parse one alone, so it is read through the units that import
    it, like any other header."""
    units = set()
    imported = set()
    with open(os.path.join(builddir, "compile_commands.json")) as fh:
        for entry in json.load(fh):
            if HEADER_UNIT in entry["command"]:
                imported.add(relative(entry["file"]))
            else:
                units.add(relative(entry["file"]))
    return units, imported


def translation_units(scope):
    """The files to parse: each file that is a unit of its own, and for a header a unit that
    includes or imports it. A file is a unit of its own when it implements or when the compile
    database compiles it, as it does a module unit that declares."""
    compiled, imported = database_files(compile_database())
    every = [rel for rel in source_files() if rel not in imported and (implements(rel) or rel in compiled)]
    if not scope:
        includes = project_includes()
        reached = set()
        stack = list(every)
        while stack:
            current = stack.pop()
            for nxt in includes.get(current, []):
                if nxt not in reached:
                    reached.add(nxt)
                    stack.append(nxt)
        return every + [rel for rel in source_files()
                        if rel not in every and rel not in reached and rel not in imported]
    includes = None
    wanted = []
    for rel in scope:
        if rel in every or implements(rel):
            candidate = rel
        else:
            if includes is None:
                includes = project_includes()
            candidate = unit_holding(rel, every, includes)
        if candidate is None:
            candidate = rel
        if candidate not in wanted:
            wanted.append(candidate)
    return wanted


def header_database(builddir, headers):
    """A compile database for files no build entry covers - headers no unit includes, and units
    of a target the build tree did not configure - each borrowing the flags of the entry nearest
    to it, so they parse as units of their own. A header is named as C++, which its suffix does
    not say; every other file is read by its suffix."""
    with open(os.path.join(builddir, "compile_commands.json")) as fh:
        entries = json.load(fh)
    sample = None
    for entry in entries:
        if os.sep + SOURCES + os.sep in entry["file"]:
            sample = entry
            break
    if sample is None:
        raise Refusal("the compile database holds no %s/ entry to take flags from" % SOURCES)
    rows = []
    for rel in headers:
        target = os.path.join(ROOT, rel)
        chosen = nearest_entry(entries, target, sample)
        args = shlex.split(chosen["command"])
        flags = compile_flags(args[1:], chosen["directory"], chosen["file"])
        if os.path.splitext(rel)[1] in DEFAULT_WORKSPACE.suffixes("headers"):
            flags += ["-x", "c++"]
        rows.append({"directory": chosen["directory"], "file": target,
                     "command": shlex.join([args[0]] + flags + ["-c", target, "-o", os.devnull])})
    out = tempfile.mkdtemp(prefix="smell-headers-")
    with open(os.path.join(out, "compile_commands.json"), "w") as fh:
        json.dump(rows, fh)
    return out


STALE_MODULE = re.compile(r"file '(.+?)' has been modified since the module file '.+?' was built")
FATAL = re.compile(r"(?:^|: )fatal error: (.*)$")


def parse_blocker(stderr):
    """The diagnostic that makes a run untrustworthy, ignoring the skew clang recovers from. A
    module file older than a source it was built from is named first, with the way out, and a
    fatal error before any error it leads to, wherever each stands in the output."""
    lines = stderr.splitlines()
    for line in lines:
        stale = STALE_MODULE.search(line)
        if stale:
            return "%s changed after the build's module files were made - build the project, then run this again" \
                % relative(stale.group(1))
    for line in lines:
        fatal = FATAL.search(line)
        if fatal:
            return fatal.group(1)
    for line in lines:
        spot = re.match(r"^(/.+?):\d+:\d+: error: (.*)$", line)
        if spot and relative(spot.group(1)).startswith(SOURCES + "/"):
            return "%s - %s" % (relative(spot.group(1)), spot.group(2))
    return None


def run_matcher(binary, builddir, extra, matchers, tu):
    """Every (file, line, bind) clang-query reports for the matchers over one parse of a unit."""
    cmd = [binary, "-p", builddir, "--extra-arg=-Wno-everything"] + extra + [
        "-c", "set bind-root false", "-c", "set output diag"]
    for matcher in matchers:
        cmd += ["-c", "match " + " ".join(matcher.split())]
    cmd.append(tu)
    proc = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)
    blocker = parse_blocker(proc.stderr)
    if blocker:
        raise Refusal("clang-query could not parse %s - %s" % (tu, blocker))
    rejected = re.search(r"^\d+:\d+: (Error .*|Matcher not found.*|Incorrect argument.*)$",
                         proc.stdout, re.MULTILINE)
    if rejected:
        raise Refusal("clang-query rejected a matcher - %s" % rejected.group(1))
    answered = len(re.findall(r"^\d+ match(?:es)?\.$", proc.stdout, re.MULTILINE))
    if answered < len(matchers):
        raise Refusal("clang-query answered %d of %d matchers over %s (exit %d) - %s" % (
            answered, len(matchers), tu, proc.returncode,
            proc.stderr.strip()[-300:] or "it printed no reason"))
    hits = []
    current = {}
    for line in proc.stdout.splitlines():
        if line.startswith("Match #"):
            if current:
                hits.append(current)
            current = {}
            continue
        note = re.match(r'^(.+?):(\d+):(\d+): note: "([A-Za-z_]\w*)" binds here$', line)
        if note:
            current[note.group(4)] = (note.group(1), int(note.group(2)))
    if current:
        hits.append(current)
    return hits
