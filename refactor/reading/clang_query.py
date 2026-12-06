"""clang-query binary discovery, compile database helpers, and AST matcher execution."""

import json
import os
import re
import shlex
import shutil
import subprocess
import tempfile

from ..workspace import BUILD_TREES, ROOT, SOURCES, Refusal, read, source_files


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
    proc = subprocess.run(["xcrun", "--show-sdk-path"], capture_output=True, text=True)
    if proc.returncode != 0 or not proc.stdout.strip():
        return []
    return ["--extra-arg=-isysroot", "--extra-arg=" + proc.stdout.strip()]


def project_includes():
    """{file: the project headers it includes directly} for everything under Source/."""
    table = {}
    for rel in source_files():
        found = []
        for line in read(rel).split("\n"):
            named = re.match(r'\s*#\s*include\s*"([^"]+)"', line)
            if named:
                found.append(os.path.normpath(os.path.join(os.path.dirname(rel),
                                                           named.group(1))))
        table[rel] = found
    return table


def unit_holding(rel, every, includes):
    """A .cpp whose translation unit contains the header, its sibling for preference."""
    sibling = rel[:-2] + ".cpp"
    if sibling in every:
        return sibling
    for cpp in every:
        seen = set()
        stack = [cpp]
        while stack:
            current = stack.pop()
            if current == rel:
                return cpp
            for nxt in includes.get(current, []):
                if nxt not in seen:
                    seen.add(nxt)
                    stack.append(nxt)
    return None


def translation_units(scope):
    """The .cpp files to parse: the ones named, and for a header a .cpp that includes it."""
    every = [rel for rel in source_files() if rel.endswith(".cpp")]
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
                        if rel.endswith(".h") and rel not in reached]
    includes = None
    wanted = []
    for rel in scope:
        if rel.endswith(".cpp"):
            candidate = rel
        else:
            if includes is None:
                includes = project_includes()
            candidate = unit_holding(rel, every, includes)
            if candidate is not None and candidate not in every:
                candidate = None
        if candidate is None:
            candidate = rel
        if candidate not in wanted:
            wanted.append(candidate)
    return wanted


def nearest_entry(entries, target, fallback):
    """The database entry whose file sits closest to the target in the tree, for its flags; of
    entries equally close, the one searching the most include paths."""
    best = fallback
    best_rank = (len(os.path.commonpath([ROOT, target])), 0)
    for entry in entries:
        if not entry["file"].endswith(".cpp"):
            continue
        shared = len(os.path.commonpath([entry["file"], target]))
        searched = len(re.findall(r"(?:^|\s)-(?:I|isystem)", entry["command"]))
        if (shared, searched) > best_rank:
            best = entry
            best_rank = (shared, searched)
    return best


def header_database(builddir, headers):
    """A compile database for files no build entry covers - headers no unit includes, and .cpp
    files of a target the build tree did not configure - each borrowing the flags of the entry
    nearest to it, so they parse as units of their own."""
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
        flags = []
        skip = False
        for arg in args[1:]:
            if skip:
                skip = False
                continue
            if arg == "-o":
                skip = True
                continue
            if arg == "-c" or arg.endswith(".cpp"):
                continue
            flags.append(arg)
        rows.append({"directory": chosen["directory"], "file": target,
                     "command": shlex.join([args[0]] + flags
                                           + ["-x", "c++", "-c", target, "-o", os.devnull])})
    out = tempfile.mkdtemp(prefix="smell-headers-")
    with open(os.path.join(out, "compile_commands.json"), "w") as fh:
        json.dump(rows, fh)
    return out


def parse_blocker(stderr):
    """The diagnostic that makes a run untrustworthy, ignoring the skew clang recovers from."""
    for line in stderr.splitlines():
        if ": fatal error: " in line:
            return line.split(": fatal error: ")[-1]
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
