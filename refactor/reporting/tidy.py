"""The house rules that are already stock clang-tidy checks, run against the compile database
rather than against a line of text."""

import os
import re
import shutil
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor

from ..workspace import ROOT, Refusal, in_gated_root
from .smell import compile_database, sdk_arguments, translation_units
from . import colors


CHECK_RULES = {
    "readability-braces-around-statements": "Always use {} for blocks",
    "readability-misleading-indentation": "Always use {} for blocks",
    "readability-function-size": "no function over 80 lines",
}

LLVM_BINS = ("/opt/homebrew/opt/llvm/bin", "/usr/local/opt/llvm/bin")
DIAGNOSTIC = re.compile(r"^(/[^:]+):(\d+):(\d+):\s+warning:\s+(.*?)\s+\[([a-z0-9-]+)\]\s*$")


def llvm_tool(name):
    """One of the LLVM binaries, or the refusal that names how to install it."""
    for base in LLVM_BINS:
        candidate = os.path.join(base, name)
        if os.path.exists(candidate):
            return candidate
    found = shutil.which(name)
    if found:
        return found
    raise Refusal("%s is not installed - run 'brew install llvm', which ships it" % name)


class TidyFinding:
    def __init__(self, rule, file, line, column, message, check):
        self.rule = rule
        self.file = file
        self.line = line
        self.column = column
        self.message = message
        self.check = check


def run_unit(binary, builddir, unit, fixes):
    """clang-tidy over one translation unit, its fixes written aside when a directory is given."""
    cmd = [binary, "--quiet", "-p", builddir] + sdk_arguments()
    if fixes is not None:
        handle, path = tempfile.mkstemp(suffix=".yaml", dir=fixes)
        os.close(handle)
        cmd.append("--export-fixes=" + path)
    cmd.append(os.path.join(ROOT, unit))
    proc = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)
    return proc.stdout


def scan(scope, fixes=None):
    """Every finding clang-tidy reports for the scope, deduplicated across translation units."""
    binary = llvm_tool("clang-tidy")
    builddir = compile_database()
    units = translation_units(scope)
    seen = {}
    with ThreadPoolExecutor(max_workers=8) as pool:
        outputs = pool.map(lambda unit: run_unit(binary, builddir, unit, fixes), units)
        for text in outputs:
            for line in text.split("\n"):
                found = DIAGNOSTIC.match(line.strip())
                if found is None:
                    continue
                path = found.group(1)
                if not in_gated_root(os.path.relpath(path, ROOT)):
                    continue
                rule = CHECK_RULES.get(found.group(5))
                if rule is None:
                    continue
                rel = os.path.relpath(path, ROOT)
                key = (rel, int(found.group(2)), int(found.group(3)), found.group(5))
                seen[key] = TidyFinding(rule, rel, int(found.group(2)), int(found.group(3)),
                                        found.group(4), found.group(5))
    return [seen[key] for key in sorted(seen)]


def apply_fixes(folder):
    """Apply every exported fix at once, reformatting what the edits touched."""
    binary = llvm_tool("clang-apply-replacements")
    proc = subprocess.run([binary, "--format", "--style=file", folder],
                          cwd=ROOT, capture_output=True, text=True)
    if proc.returncode != 0:
        raise Refusal("clang-apply-replacements failed: %s" % proc.stderr.strip())


def cmd_tidy(opts):
    """Report what the stock checks see, and apply their fixes when asked to."""
    scope = opts.paths or []
    folder = None
    if opts.fix:
        folder = tempfile.mkdtemp(prefix="refactor-fixes-")
    found = scan(scope, folder)
    if opts.porcelain:
        for row in found:
            print("%s\t%s:%d:%d\t%s" % (row.rule, row.file, row.line, row.column, row.message))
        return 0

    if not found:
        print("refactor: %s" % colors.green("clang-tidy reports nothing under the house checks"))
        return 0

    print("")
    print("  %s  ·  %s" % (
        colors.style("TIDY FINDINGS", colors.BOLD, colors.BRIGHT_CYAN),
        colors.bold(str(len(found)))
    ))
    print("")

    select = getattr(opts, "select", None)
    if select is not None:
        if 1 <= select <= len(found):
            row = found[select - 1]
            print("    %s   %s   [%s]" % (
                colors.entry_badge(select),
                colors.location_link(row.file, row.line),
                colors.bold(colors.magenta(row.check))
            ))
            print("        %s" % colors.yellow(row.message))
            print("        Rule: %s" % colors.cyan(row.rule))
            return 0
        raise Refusal("entry index %d is out of range - there are %d findings" % (select, len(found)))

    for index, row in enumerate(found, 1):
        loc_str = colors.location_link(row.file, row.line)
        check_str = colors.dim("[%s]" % colors.magenta(row.check))
        print("    %s   %s   %s   %s" % (
            colors.entry_badge(index),
            loc_str,
            colors.yellow(row.message),
            check_str
        ))

    if folder is not None:
        apply_fixes(folder)
        print("")
        print("refactor: %s" % colors.green("applied %d fix(es)" % len(found)))
        shutil.rmtree(folder, ignore_errors=True)

    print("")
    return 0

