"""CLI argument parsing, scope resolution, help text, and selection parsing for refactor.*."""

import argparse
import os
import sys

from refactor.ide_selection import current_file, ide_selection, names_a_range, range_from_selection
from refactor.workspace import ROOT, SOURCES, TOOL, Refusal, is_cxx, source_files

KIND_WORDS = ("function", "repeating", "together")
SMELL_RULES = ("wrappers", "accessors", "pointers")
SMELL_POINTER_LEVELS = ("owning", "fields", "every")

COMMAND_SYNTAX = [
    {
        "syntax": "refactor.layers [checker arguments]",
        "desc": "Run the project's cmake/CheckLayers.py",
        "example": "refactor.layers --check",
    },
    {
        "syntax": "refactor.move <source> <destination> | --manifest FILE | --rollback FILE [--dry-run]",
        "desc": "Move files, fix project includes and CMake entries and verify the build",
        "example": "refactor.move --manifest moves.json --dry-run",
    },
    {
        "syntax": "refactor.init [--gates]",
        "desc": "Write .claude/refactor.toml from the source tree and the configured CMake build, and keep refactor.local.toml out of git",
        "example": "refactor.init --gates",
    },
    {
        "syntax": "refactor.encap [<range>] <name> [--type <type>]",
        "desc": "Lift a selection into its own function (omitted range uses current editor selection)",
        "example": "refactor.encap Source/Audio/Foo.cpp:112:5-147:10 computeStep",
    },
    {
        "syntax": "refactor.decap [<Class>::<function>] [--at <file>:<line>]",
        "desc": "Decapsulate a function into its call sites (omitted target uses editor selection; "
                "--at picks one overload by a line of its definition)",
        "example": "refactor.decap Foo::bar",
    },
    {
        "syntax": "refactor.replace [<range>] '<replacement>'",
        "desc": "Rename variables/symbols by retyping selection with new names",
        "example": "refactor.replace 'while (point < text.size()) {'",
    },
    {
        "syntax": "refactor.const_exper [<path> | <file> | <class> | all]",
        "desc": "Automatically apply constexpr to constants, functions, and constructors (alias: constexpr)",
        "example": "refactor.const_exper Source/Audio/TraversalLogic.h",
    },
    {
        "syntax": "refactor.order [<path> | <file> | <class> | all] [--check] [--dry-run]",
        "desc": "Order each class's definitions by its header's declaration order, helpers above their first users; headers are never rewritten",
        "examples": [
            "refactor.order Source/UI/Bars/Titlebar.cpp",
            "refactor.order all --check",
        ],
    },
    {
        "syntax": "refactor.edit [<batch-file> | -] [--note <words>] [--dry-run] [--build]",
        "desc": "Exact-text replacements across files from a @@@/<<</===/>>> batch: all or none, gated like Edit, undoable; '<<< all', '<<< regex', '<<< after' and '<<< before' change what a pair does",
        "example": "refactor.edit <<'EDIT'  (then @@@ <file>, <<<, old, ===, new, >>>, EDIT)",
    },
    {
        "syntax": "refactor.rewrite '<pattern>' '<replacement>' [<scope>] [--where '<terms>'] [--dry-run]",
        "desc": "Structural search and replace over the syntax tree: $X is one node, $$$X a run, nested matches rewritten in one pass, undoable",
        "examples": [
            "refactor.rewrite '($T) $X' 'static_cast<$T>($X)' Source Tests",
            "refactor.rewrite '($T) $X' 'static_cast<$T>($X)' all --where 'X type juce::var' --dry-run",
            "refactor.rewrite '$A.getProperty($$$ARGS)' 'readProperty($A, $$$ARGS)' Source/Graph",
        ],
    },
    {
        "syntax": "refactor.undo [--list]",
        "desc": "Revert the last encap, decap, replace, rewrite, constexpr, edit or signature rewrite (--list shows history)",
        "example": "refactor.undo",
    },
    {
        "syntax": "refactor.smell [<rules>] [<path> | <class> | all] [owning | fields | every] [--porcelain]",
        "desc": "Report wrappers, accessors and raw pointers clang can see",
        "example": "refactor.smell Source/Audio",
    },
    {
        "syntax": "refactor.tidy [<paths> ...] [--fix] [--porcelain]",
        "desc": "Report or auto-fix house rules that are stock clang-tidy checks",
        "example": "refactor.tidy --fix Source/Audio",
    },
    {
        "syntax": "refactor.find <kind> '<condition>' [<scope>] [<distance>] [--select <N>] [--all] [--summary]",
        "desc": "List AST or token patterns matching conditions on numlines, count, distance, returns, members, groups",
        "sub_syntax": [
            "refactor.find function '<condition>' [<scope>] [--select <N>]",
            "refactor.find repeating '<condition>' [<scope>] [--select <N>] [--all] [--summary]",
            "refactor.find repeating shape '<condition>' [<scope>] [<distance>] [--select <N>]",
            "refactor.find together '<condition>' [<scope>]",
        ],
        "examples": [
            "refactor.find function 'numlines > 80' Source/Audio",
            "refactor.find repeating 'numlines > 3' Source/Audio",
            "refactor.find repeating 'numlines > 3' Source/Audio --select 1",
            "refactor.find repeating shape 'numlines > 5' Source/Audio 1",
            "refactor.find repeating shape --near 2 'numlines > 10' all",
            "refactor.find repeating --diff 'numlines > 4' all",
            "refactor.find together 'count >= 2 and groups >= 3' all",
        ],
    },
    {
        "syntax": "refactor.refs <Name | Owner::Name> [--use decl|call|write|read]",
        "desc": "Every reference to a symbol, grouped by file, with its use and enclosing scope (clangd)",
        "example": "refactor.refs AudioUIBridge::delivery",
    },
    {
        "syntax": "refactor.callers <Name | Owner::Name>",
        "desc": "Every function that calls a function, with the lines it calls from (clangd call hierarchy)",
        "example": "refactor.callers TraversalSession::continueReplay",
    },
    {
        "syntax": "refactor.reach <Name | Owner::Name> [--to <Name | Owner::Name>]",
        "desc": "Every function under the source tree a function can run, through its calls and every override a virtual call can land on, with the call that first reaches each; --to prints the chain to one (clangd call hierarchy)",
        "example": "refactor.reach SequenceTreeAudioProcessor::processBlock --to AudioUIBridge::send",
    },
    {
        "syntax": "refactor.show <Owner::name | name | Class>",
        "desc": "Print a function's definition, or a class's declaration, with line numbers",
        "example": "refactor.show ArrowAnimation::startTrail",
    },
    {
        "syntax": "refactor.turn [--diff] [--session <id>]",
        "desc": "Lines added and removed under Source/ since this turn's prompt, per file and in total",
        "example": "refactor.turn",
    },
    {
        "syntax": "refactor.units '<regex>' [<path> ...] [--diff] [--session <id>]",
        "desc": "One JSON unit per match - the line, its function, owning class, constructors and any constructor call path to it - for a TreeJev unit tree",
        "example": "refactor.units 'CustomLookAndFeel::get' Source > units.json && treejev run lookandfeel_before_parent --units-file units.json",
    },
    {
        "syntax": "refactor.grouping [<path> | <file>:<first>-<last> ...] [--diff] [--session <id>]",
        "desc": "One JSON unit per statement-grouping fact - crowded, mixed type families, split, scattered, late declaration, multi-line, double blank - in function bodies and, for type families, in headers' data members, with the block's code as its selection, for the statement_grouping tree",
        "example": "refactor.grouping Source/UI/Bars/BottomBar.cpp > units.json && treejev run statement_grouping --units-file units.json",
    },
    {
        "syntax": "refactor.decompose [<path> ...] [--lines <N>] [--diff] [--session <id>]",
        "desc": "One JSON unit per function of N lines or more (gates.readability decompose_lines, 40 by default) - each block of it that could be lifted, with the parameters and return value the lifted helper would need measured as refactor.encap measures them, and the blocks that need more than gates.readability max_helper_parameters (4 by default) or cannot lift as one function listed apart - for the decomposition tree",
        "example": "refactor.decompose Source/Core/Script --lines 60 > units.json && treejev run decomposition --units-file units.json",
    },
    {
        "syntax": "refactor.help [<command>]",
        "desc": "List refactoring commands with their syntax, or show detailed arguments for one command",
        "example": "refactor.help find",
    },
    {
        "syntax": "refactor.py watch-selection",
        "desc": "Record the IDE's editor selection until the IDE closes",
        "example": "refactor.py watch-selection",
    },
]


def build_parser():
    """The command line: every subcommand the shims call, plus shared color/edit flags."""
    ap = argparse.ArgumentParser(prog="refactor.py")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("layers", prog="refactor.layers", description="Forward arguments to cmake/CheckLayers.py. Use refactor.layers --help for the checker options.")
    move = sub.add_parser("move", prog="refactor.move", description="Move project files and verify with refactor.edit --build. Paths are project relative.")
    move.add_argument("paths", nargs="*", help="source file and destination file")
    move.add_argument("--manifest", help="JSON with moves mapping old to new files and optional before mapping old files to CMake destination anchors")
    move.add_argument("--retire", action="store_true", help="archive obsolete clean tracked files after migrating their consumers and building")
    move.add_argument("--rollback", help="undo an unchanged move using its printed journal")
    move.add_argument("--dry-run", action="store_true", help="list affected paths without writing")

    di = sub.add_parser("decap", prog="refactor.decap",
                        help="decapsulate a function into its call sites")
    di.add_argument("target", nargs="?",
                    help="<Class>::<function>, or omitted to use the current editor selection")
    di.add_argument("--at", default=None,
                    help="<file>:<line> inside the one definition to dissolve, when overloaded")

    ex = sub.add_parser("encap", prog="refactor.encap",
                        help="lift a selection into its own function")
    ex.add_argument("range", nargs="?",
                    help="<file>:<line>:<column>-<line>:<column>, or a return type, or omitted")
    ex.add_argument("name", nargs="?")
    ex.add_argument("--type", default=None,
                    help="return type, when the expression's type cannot be named")
    ex.add_argument("--oracle", action="store_true",
                    help="also print whether clang-refactor would extract the same range")

    rp = sub.add_parser("replace", prog="refactor.replace",
                        help="rename every variable the replacement text respells")
    rp.add_argument("range", nargs="?",
                    help="<file>:<line>:<column>-<line>:<column>, or omitted")
    rp.add_argument("replacement", nargs="?",
                    help="the selection written out again with the new names, quoted")

    ed = sub.add_parser("edit", prog="refactor.edit",
                        help="exact-text replacements across files, all applied or none")
    ed.add_argument("batch", nargs="?",
                    help="a file holding the batch, or '-' or nothing to read standard input")
    ed.add_argument("--note", default=None, help="a few words recorded in the undo history")
    ed.add_argument("--dry-run", action="store_true")
    ed.add_argument("--build", action="store_true",
                    help="build the configured build target afterwards and restore on failure")
    ed.add_argument("--gates", action="store_true",
                    help="run design-rules.sh and readability.sh on the rewritten files afterwards")

    rw = sub.add_parser("rewrite", prog="refactor.rewrite",
                        help="structural search and replace over the syntax tree")
    rw.add_argument("pattern", help="C++ pattern with $NAME / $$$NAME / $_ placeholders")
    rw.add_argument("replacement", help="the replacement template")
    rw.add_argument("words", nargs="*", help="paths, file names, classes, or 'all'")
    rw.add_argument("--where", action="append", default=None,
                    help="narrow by placeholder constraints joined by 'and'")

    un = sub.add_parser("undo", prog="refactor.undo",
                        help="put back the files of the last refactor")
    un.add_argument("--list", action="store_true", dest="show_list",
                    help="print the recorded refactors newest first, and change nothing")
    un.add_argument("--select", "-s", type=int, default=None,
                    help="select an entry to inspect (1-based index)")
    un.add_argument("--interactive", "-i", action="store_true",
                    help="after the list, prompt in a terminal for an entry to inspect")

    sm = sub.add_parser("smell", prog="refactor.smell",
                        help="report the wrappers, the accessors and the raw pointers clang can see")
    sm.add_argument("words", nargs="*",
                    help="rule names (%s), a pointer level (%s, default owning), paths, or 'all'"
                         % (", ".join(SMELL_RULES), ", ".join(SMELL_POINTER_LEVELS)))
    sm.add_argument("--select", "-s", type=int, default=None,
                    help="select a finding to inspect (1-based index)")
    sm.add_argument("--interactive", "-i", action="store_true",
                    help="after the report, prompt in a terminal for a finding to inspect")
    sm.add_argument("--porcelain", action="store_true",
                    help="emit the rows design-rules.sh parses rather than a report")

    ti = sub.add_parser("tidy", prog="refactor.tidy",
                        help="report the house rules that are stock clang-tidy checks")
    ti.add_argument("paths", nargs="*", help="paths to scope to")
    ti.add_argument("--select", "-s", type=int, default=None,
                    help="select a finding to inspect (1-based index)")
    ti.add_argument("--fix", action="store_true",
                    help="apply the fixes clang-tidy exports, reformatting what they touch")
    ti.add_argument("--porcelain", action="store_true",
                    help="emit the rows design-rules.sh parses rather than a report")

    fi = sub.add_parser("find", prog="refactor.find",
                        help="list the things of one kind that match a condition")
    fi.add_argument("kind", choices=KIND_WORDS, help="the kind of thing to report")
    fi.add_argument("--near", "--distance", type=int, default=None,
                    help="maximum edit distance for near matches")
    fi.add_argument("--select", "-s", type=int, default=None,
                    help="select and display a specific entry in full detail (1-based index)")
    fi.add_argument("--all", "-a", action="store_true",
                    help="display all entries in full detail")
    fi.add_argument("--summary", action="store_true",
                    help="display only the compact summary table")
    fi.add_argument("--interactive", "-i", action="store_true",
                    help="after the list, prompt in a terminal for an entry to inspect")
    fi.add_argument("--diff", action="store_true",
                    help="keep only findings that touch a line added this turn")
    fi.add_argument("words", nargs="+", help="condition and scope words")

    rf = sub.add_parser("refs", prog="refactor.refs",
                        help="every reference to a symbol, with what each one does with it")
    rf.add_argument("symbol", help="Name or Owner::Name")
    rf.add_argument("--use", choices=("decl", "call", "write", "read"), default=None,
                    help="keep only references with this usage kind")

    ca = sub.add_parser("callers", prog="refactor.callers",
                        help="every function that calls a function, through clangd")
    ca.add_argument("symbol", help="Name or Owner::Name of a function")

    rc = sub.add_parser("reach", prog="refactor.reach",
                        help="every function a function can run, through clangd's outgoing calls and overrides")
    rc.add_argument("symbol", help="Name or Owner::Name of the function the walk starts from")
    rc.add_argument("--to", default=None, help="Name or Owner::Name of a function: print the chain of calls that reaches it")

    sh = sub.add_parser("show", prog="refactor.show",
                        help="print a function's definition or a class's declaration")
    sh.add_argument("symbol", help="Owner::name or name of a function, or a class name")

    tu = sub.add_parser("turn", prog="refactor.turn",
                        help="lines added and removed under Source/ this turn")
    tu.add_argument("--diff", action="store_true", help="print the turn's diff instead of counts")
    tu.add_argument("--session", default=None, help="the session whose snapshot to read")

    ut = sub.add_parser("units", prog="refactor.units",
                        help="one JSON unit per match of a pattern, for treejev run --units-file")
    ut.add_argument("pattern", help="a Python regex matched against masked code")
    ut.add_argument("paths", nargs="*", help="files or folders to search")
    ut.add_argument("--diff", action="store_true",
                    help="keep only matches this turn's added lines reach")
    ut.add_argument("--session", default=None, help="the session whose turn snapshot --diff reads")

    gr = sub.add_parser("grouping", prog="refactor.grouping",
                        help="one JSON unit per statement-grouping fact")
    gr.add_argument("paths", nargs="*", help="files, folders or file:first-last selections")
    gr.add_argument("--diff", action="store_true",
                    help="keep only facts whose statements this turn's added lines touch")
    gr.add_argument("--session", default=None, help="the session whose turn snapshot --diff reads")
    gr.add_argument("--brief", action="store_true", help="one line per fact for reading by hand")
    gr.add_argument("--batch", action="store_true",
                    help="print the refactor.edit batch fixing mechanical grouping facts")

    dc = sub.add_parser("decompose", prog="refactor.decompose",
                        help="one JSON unit per long function, with what lifting each block would cost")
    dc.add_argument("paths", nargs="*", help="files or folders to read")
    dc.add_argument("--lines", type=int, default=0, help="the shortest function to report")
    dc.add_argument("--diff", action="store_true",
                    help="keep only functions this turn's added lines touch")
    dc.add_argument("--session", default=None, help="the session whose turn snapshot --diff reads")

    sub.add_parser("watch-selection",
                   help="record the IDE's editor selection until the IDE closes")

    it = sub.add_parser("init", prog="refactor.init",
                        help="write .claude/refactor.toml from the source tree and CMake build")
    it.add_argument("--gates", action="store_true",
                    help="turn the design-rule, readability and deep-pass gates on")

    hp = sub.add_parser("help", prog="refactor.help",
                        help="list the refactoring commands and what each one does")
    hp.add_argument("topic", nargs="?", help="one command name to print its detailed flags")

    ce = sub.add_parser("const_exper", prog="refactor.const_exper",
                        help="automatically apply constexpr to constants, functions, and constructors")
    ce.add_argument("words", nargs="*", help="paths, file name, class name, or 'all'")

    cx = sub.add_parser("constexpr", prog="refactor.constexpr",
                        help="automatically apply constexpr (alias for const_exper)")
    cx.add_argument("words", nargs="*", help="paths, file name, class name, or 'all'")

    od = sub.add_parser("order", prog="refactor.order",
                        help="order each class's definitions by its header's declaration order")
    od.add_argument("words", nargs="*", help="paths, file name, class name, or 'all'")
    od.add_argument("--check", action="store_true",
                    help="report files out of header order, change nothing, and exit 1 if any")

    for p in (fi, sm, ti, un):
        p.add_argument("--color", choices=["auto", "always", "never"], default="auto",
                       help="control ANSI color output (auto, always, never)")
        p.add_argument("--no-color", action="store_true", help="disable ANSI color output")

    for p in (di, ex, rp, un, ce, cx, rw, od):
        p.add_argument("--dry-run", action="store_true")
        p.add_argument("--no-build", action="store_true")
        p.add_argument("--gates", action="store_true",
                       help="run design-rules.sh and readability.sh on the rewritten files afterwards")
    return ap, sub, ex


def cmd_help(sub, topic, driver_file):
    """Print what every refactoring command is for, with specific syntax and examples."""
    known = {name: parser for name, parser in sub.choices.items()}
    if topic is not None:
        wanted = topic[len("refactor."):] if topic.startswith("refactor.") else topic
        if wanted not in known:
            print("refactor: refused - no command named %s - the commands are %s"
                  % (topic, ", ".join(known)), file=sys.stderr)
            return 2
        known[wanted].print_help()
        return 0

    print("refactor: the refactoring suite, driven by %s"
          % os.path.relpath(os.path.abspath(driver_file), ROOT))
    print("")
    print("COMMAND SYNTAX:")
    for entry in COMMAND_SYNTAX:
        print("")
        print("  %s" % entry["syntax"])
        print("    %s" % entry["desc"])
        if "sub_syntax" in entry:
            for s in entry["sub_syntax"]:
                print("      %s" % s)
        if "examples" in entry:
            print("    Examples:")
            for ex in entry["examples"]:
                print("      %s" % ex)
        elif "example" in entry:
            print("    Example: %s" % entry["example"])
    print("")
    print("refactor.help <command> prints that command's detailed argument flags, and %s is the long form."
          % os.path.join(os.path.dirname(TOOL), "REFACTORING.md"))
    return 0


def extract_select_index(words, initial=None):
    """Strip inline select/entry/#N tokens from positional words and return (cleaned, index)."""
    select_idx = initial
    cleaned = []
    skip_next = False
    for i, word in enumerate(words):
        if skip_next:
            skip_next = False
            continue
        if word in ("select", "entry") and i + 1 < len(words) and words[i + 1].isdigit():
            select_idx = int(words[i + 1])
            skip_next = True
        elif (word.startswith(("select:", "entry:", "#")) and
              word.split(":", 1)[-1].lstrip("#").isdigit()):
            select_idx = int(word.split(":", 1)[-1].lstrip("#"))
        else:
            cleaned.append(word)
    return cleaned, select_idx


def scope_paths(word):
    """The files a path argument stands for, a directory standing for everything under it."""
    found = os.path.realpath(word)
    if not os.path.exists(found):
        found = os.path.realpath(os.path.join(ROOT, word.lstrip(os.sep)))
    rel = os.path.relpath(found, os.path.realpath(ROOT))
    if not os.path.exists(found):
        raise Refusal("no such file: %s" % word)
    if rel.startswith(os.pardir):
        raise Refusal("%s is outside the project" % word)
    if not os.path.isdir(found):
        return [rel]
    under = source_files()
    if rel != os.curdir:
        under = [f for f in under if f.startswith(rel + os.sep)]
    return under


def resolve_scope(opts, words):
    """Turn free scope words into the files to read, the class to filter to, and how that resolved."""
    from refactor.reporting.smell import locate_basename, locate_class

    opts.scope = []
    opts.owner = None
    opts.resolved = None
    for word in words:
        if word == "all":
            continue
        if os.sep in word or word in (os.curdir, os.pardir) or os.path.exists(word):
            opts.scope += scope_paths(word)
            continue
        if is_cxx(word):
            found = locate_basename(word)
            if not found:
                raise Refusal("no file under %s/ is named %s" % (SOURCES, word))
            if len(found) > 1:
                raise Refusal("%s names %d files - %s - so name the one meant"
                              % (word, len(found), ", ".join(found)))
            opts.scope += found
            opts.resolved = "from the name %s" % word
            continue
        found = locate_class(word)
        if not found:
            raise Refusal("no class named %s defines a function under %s/ - a path, a "
                          "file name, or 'all' for the whole tree" % (word, SOURCES))
        opts.owner = word
        opts.scope += found
        opts.resolved = "from class %s" % word

    if opts.scope or "all" in words:
        return
    opened = current_file()
    rel = os.path.relpath(os.path.realpath(opened), os.path.realpath(ROOT))
    if rel.startswith(os.pardir) or not is_cxx(rel):
        raise Refusal("the editor is on %s, which is not a C++ file under %s/ - name a "
                      "path, a file name, a class, or 'all' for the whole tree" % (opened, SOURCES))
    opts.scope = [rel]
    opts.resolved = "from the editor"


def resolve_encap_arguments(opts, ex):
    """Work out which of encap's optional words was the range, which the type, which the name."""
    if opts.name is None:
        opts.range, opts.name = None, opts.range
    elif not names_a_range(opts.range):
        if opts.type is not None:
            ex.error("the return type was given twice: %s and --type %s"
                     % (opts.range, opts.type))
        opts.range, opts.type = None, opts.range
    if opts.name is None:
        ex.error("encap needs a name for the new function")


def selection_location(opts):
    """The range the command works on, taken from the editor when the command line gave none."""
    if opts.range is not None:
        return opts.range
    record = ide_selection()
    location = range_from_selection(record)
    preview = " ".join(record["text"].split())
    if len(preview) > 60:
        preview = preview[:59] + "…"
    print("refactor: editor selection %s  %s" % (location, preview))
    return location


def reorder_subcommand_args(parser, argv):
    """Reorder arguments so option flags follow positional arguments for argparse."""
    if not argv:
        return argv
    cmd = argv[0]
    subparser = parser._subparsers._group_actions[0].choices.get(cmd)
    if not subparser:
        return argv
    opt_actions = subparser._option_string_actions
    args = argv[1:]
    options = []
    positionals = []
    i = 0
    while i < len(args):
        arg = args[i]
        if arg == "--":
            positionals.extend(args[i:])
            break
        if arg.startswith("-") and arg != "-":
            opt_name = arg.split("=", 1)[0]
            if opt_name in opt_actions:
                act = opt_actions[opt_name]
                if "=" in arg or act.nargs == 0:
                    options.append(arg)
                    i += 1
                else:
                    options.append(arg)
                    if i + 1 < len(args) and not args[i + 1].startswith("-"):
                        options.append(args[i + 1])
                        i += 2
                    else:
                        i += 1
                continue
            options.append(arg)
            i += 1
            continue
        positionals.append(arg)
        i += 1
    return [cmd] + positionals + options
