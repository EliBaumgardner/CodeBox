"""Finding the wrappers, the accessors and the raw pointers in the AST, where a line count can only guess."""

import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

from ..workspace import BUILD_TREES, GATED_PATTERN, ROOT, Refusal, core_purpose_api, gated_files, in_gated_root, read, source_files
from ..reading.cxx_scan import scan_functions
from . import colors



WRAPPER_MATCHER = """functionDecl(
    isExpansionInFileMatching("/%s/"),
    isDefinition(),
    unless(isImplicit()),
    unless(cxxConstructorDecl()),
    unless(cxxDestructorDecl()),
    unless(cxxMethodDecl(ofClass(cxxRecordDecl(isLambda())))),
    unless(cxxMethodDecl(forEachOverridden(cxxMethodDecl(
        unless(isExpansionInFileMatching("/%s/")))))),
    hasBody(compoundStmt(
        statementCountIs(1),
        hasAnySubstatement(anyOf(
            returnStmt(hasReturnValue(ignoringImplicit(callExpr()))),
            expr(ignoringImplicit(callExpr()))))))
).bind("wrapper")""" % (GATED_PATTERN, GATED_PATTERN)

ACCESSOR_MATCHER = """cxxMethodDecl(
    isExpansionInFileMatching("/%s/"),
    isPublic(),
    isDefinition(),
    unless(isImplicit()),
    unless(ofClass(cxxRecordDecl(isLambda()))),
    hasBody(compoundStmt(
        statementCountIs(1),
        hasAnySubstatement(returnStmt(hasReturnValue(ignoringParenImpCasts(
            memberExpr(member(fieldDecl(unless(isPublic())).bind("field")))))))))
).bind("accessor")""" % GATED_PATTERN

OWNING_SINK = """expr(anyOf(
    cxxConstructExpr(hasDeclaration(cxxConstructorDecl(ofClass(hasAnyName(
        "::std::unique_ptr", "::std::shared_ptr", "::juce::ScopedPointer"))))),
    cxxMemberCallExpr(callee(cxxMethodDecl(anyOf(
        allOf(hasName("reset"), ofClass(hasAnyName("::std::unique_ptr", "::std::shared_ptr"))),
        allOf(hasAnyName("add", "insert", "set", "addSorted", "addIfNotAlreadyThere"),
              ofClass(hasAnyName("::juce::OwnedArray", "::juce::OwnedSet"))),
        matchesName("Owned$")))))))"""

OVERRIDE_RETURN = "returnStmt(forFunction(cxxMethodDecl(isOverride())))"

FACTORY_RETURN = 'returnStmt(forFunction(functionDecl().bind("factory")))'

OWNING_MATCHER = """expr(isExpansionInFileMatching("/%(sources)s/"), anyOf(
    cxxNewExpr(
        unless(anyOf(
            hasParent(%(sink)s), hasParent(implicitCastExpr(hasParent(%(sink)s))),
            hasParent(%(override)s), hasParent(implicitCastExpr(hasParent(%(override)s))))),
        optionally(anyOf(
            hasParent(%(factory)s), hasParent(implicitCastExpr(hasParent(%(factory)s)))))
    ).bind("owning"),
    cxxDeleteExpr().bind("owning"),
    callExpr(callee(functionDecl(hasAnyName(
        "::malloc", "::calloc", "::realloc", "::free", "::strdup")))).bind("owning")))""" % {
    "sources": GATED_PATTERN, "sink": OWNING_SINK, "override": OVERRIDE_RETURN,
    "factory": FACTORY_RETURN}

OWNED_PARAMETER_REF = """declRefExpr(to(parmVarDecl(
    hasType(pointerType()),
    unless(hasDeclContext(cxxMethodDecl(isOverride())))).bind("owned_parameter")))"""

OWNED_PARAMETER_MATCHER = """expr(isExpansionInFileMatching("/%(sources)s/"), anyOf(
    expr(%(sink)s, anyOf(
        cxxConstructExpr(hasAnyArgument(ignoringParenImpCasts(%(ref)s))),
        cxxMemberCallExpr(hasAnyArgument(ignoringParenImpCasts(%(ref)s))))),
    cxxDeleteExpr(has(expr(ignoringParenImpCasts(%(ref)s)))),
    callExpr(callee(functionDecl(hasAnyName("::free", "::realloc"))),
             hasArgument(0, ignoringParenImpCasts(%(ref)s)))))""" % {
    "sources": GATED_PATTERN, "sink": OWNING_SINK, "ref": OWNED_PARAMETER_REF}

FIELD_MATCHER = """fieldDecl(
    isExpansionInFileMatching("/%s/"),
    hasType(pointerType()),
    unless(hasDeclContext(cxxRecordDecl(isLambda())))
).bind("field")""" % GATED_PATTERN

SIGNATURE_MATCHER = """decl(isExpansionInFileMatching("/%s/"), anyOf(
    parmVarDecl(hasType(pointerType())).bind("parameter"),
    functionDecl(returns(pointerType()), unless(isImplicit())).bind("returned"),
    varDecl(hasLocalStorage(), unless(parmVarDecl()), hasType(pointerType())).bind("local")))""" % GATED_PATTERN

POINTER_LEVELS = {"owning": [OWNING_MATCHER, OWNED_PARAMETER_MATCHER],
                  "fields": [OWNING_MATCHER, OWNED_PARAMETER_MATCHER, FIELD_MATCHER],
                  "every": [OWNING_MATCHER, OWNED_PARAMETER_MATCHER, FIELD_MATCHER,
                            SIGNATURE_MATCHER]}

POINTER_KINDS = {"owning": "owns memory through a raw pointer - hand it to std::make_unique or an "
                           "owning container",
                 "owned_parameter": "parameter the function takes ownership of through a raw "
                                    "pointer - take a std::unique_ptr by value",
                 "field": "raw pointer member",
                 "parameter": "raw pointer parameter",
                 "returned": "returns a raw pointer",
                 "local": "raw pointer local"}

RULES = ("wrappers", "accessors", "pointers")


class Finding:
    def __init__(self, rule, file, line, name, owner):
        self.rule = rule
        self.file = file
        self.line = line
        self.name = name
        self.owner = owner
        self.member = None
        self.declared = None
        self.core = False
        self.command = None


from ..reading.clang_query import (
    clang_query,
    compile_database,
    header_database,
    parse_blocker,
    project_includes,
    relative,
    run_matcher,
    sdk_arguments,
    translation_units,
    unit_holding,
)


def locate_basename(name):
    """Every file under Source/ whose basename is the one given."""
    return [rel for rel in source_files() if os.path.basename(rel) == name]


def locate_class(name):
    """The files holding function definitions owned by the class, empty when it owns none."""
    return sorted({f.file for f in scan_functions(source_files()) if f.owner == name})


def owning_function(funcs, rel, line):
    """The scanned function a reported location falls inside, or None when none covers it."""
    for f in funcs:
        if f.file == rel and f.start <= line <= f.end:
            return f
    return None


def returned_member(rel, func):
    """The member name an accessor's body hands out, taken from the body's own text."""
    body = "\n".join(read(rel).split("\n")[func.start - 1:func.end])
    got = re.search(r"return\s+(?:this\s*->\s*)?([A-Za-z_]\w*)\s*;", body)
    if got is None:
        return None
    return got.group(1)


def collect(rule, matcher, binary, extra, plan, funcs):
    """One rule's findings across every translation unit, deduplicated by where they sit."""
    with ThreadPoolExecutor(max_workers=os.cpu_count()) as pool:
        batches = list(pool.map(
            lambda step: run_matcher(binary, step[1], extra, [matcher], step[0]), plan))
    seen = {}
    for hits in batches:
        for hit in hits:
            root = hit.get("wrapper") or hit.get("accessor")
            if root is None:
                continue
            rel = relative(root[0])
            if not in_gated_root(rel):
                continue
            func = owning_function(funcs, rel, root[1])
            if func is None:
                continue
            key = (rel, func.start, func.name)
            if key in seen:
                continue
            found = Finding(rule, rel, func.start, func.name, func.owner)
            if "field" in hit:
                found.declared = "%s:%d" % (relative(hit["field"][0]), hit["field"][1])
                found.member = returned_member(rel, func)
            seen[key] = found
    return list(seen.values())


def collect_pointers(level, binary, extra, plan, funcs):
    """The raw pointers the level names, less the factories whose signature the framework declares."""
    with ThreadPoolExecutor(max_workers=os.cpu_count()) as pool:
        batches = list(pool.map(
            lambda step: run_matcher(binary, step[1], extra, POINTER_LEVELS[level], step[0]), plan))
    seen = {}
    external = {}
    for step, hits in zip(plan, batches):
        for hit in hits:
            kind = next((name for name in POINTER_KINDS if name in hit), None)
            if kind is None:
                continue
            rel = relative(hit[kind][0])
            line = hit[kind][1]
            if not in_gated_root(rel) or (rel, line, kind) in seen:
                continue
            factory = owning_function(funcs, rel, line)
            if "factory" in hit and factory is not None and not factory.owner:
                if (step[0], factory.name) not in external:
                    declared_outside = """functionDecl(hasName("%s"),
                        unless(isExpansionInFileMatching("/%s/"))).bind("external")""" % (
                        factory.name, GATED_PATTERN)
                    external[(step[0], factory.name)] = bool(
                        run_matcher(binary, step[1], extra, [declared_outside], step[0]))
                if external[(step[0], factory.name)]:
                    continue
            found = Finding("pointers", rel, line, kind, None)
            found.member = read(rel).split("\n")[line - 1].strip()
            seen[(rel, line, kind)] = found
    return list(seen.values())


def describe(found):
    """The one line a finding reports itself as, with the command that would resolve it."""
    if found.rule == "pointers":
        return "%s:%d:%s - %s" % (found.file, found.line, found.member, POINTER_KINDS[found.name])
    if found.rule == "accessors":
        return ("%s:%d:%s() only hands out non-public member %s (declared %s) - move the "
                "member to public scope" % (found.file, found.line, found.name,
                                            found.member or "a field", found.declared))
    command = ""
    if found.core:
        command = " - declared core purpose (core_purpose_api), kept"
    elif found.command:
        command = " ||CMD|| " + found.command
    return ("%s:%d:%s() body is a single forwarding call%s"
            % (found.file, found.line, found.name, command))


def gather(scope, rules, owner, pointer_level="owning"):
    """Every finding the named rules produce over the named scope, sorted by where it sits."""
    binary = clang_query()
    builddir = compile_database()
    extra = sdk_arguments()
    units = translation_units(scope)
    if not units:
        raise Refusal("no .cpp under Source/ matches %s" % " ".join(scope))
    with open(os.path.join(builddir, "compile_commands.json")) as fh:
        known = {os.path.realpath(entry["file"]) for entry in json.load(fh)}
    borrowed = [u for u in units
                if not u.endswith(".cpp") or os.path.realpath(os.path.join(ROOT, u)) not in known]
    headerdb = None
    if borrowed:
        headerdb = header_database(builddir, borrowed)
    plan = []
    for unit in units:
        if unit in borrowed:
            plan.append((unit, headerdb))
        else:
            plan.append((unit, builddir))
    funcs = scan_functions(gated_files())
    matchers = {"wrappers": WRAPPER_MATCHER, "accessors": ACCESSOR_MATCHER}
    found = []
    try:
        for rule in rules:
            if rule == "pointers":
                found += collect_pointers(pointer_level, binary, extra, plan, funcs)
            else:
                found += collect(rule, matchers[rule], binary, extra, plan, funcs)
    finally:
        if headerdb:
            shutil.rmtree(headerdb, ignore_errors=True)
    if scope:
        found = [f for f in found if f.file in scope]
    if owner:
        found = [f for f in found if f.owner == owner]

    declared = core_purpose_api()
    definitions = Counter((fn.owner, fn.name) for fn in funcs)

    for f in found:
        if f.rule != "wrappers":
            continue
        if (os.path.splitext(f.file)[0], f.name) in declared:
            f.core = True
            continue
        if not f.owner:
            continue
        f.command = "refactor.decap %s::%s" % (f.owner, f.name)
        if definitions[(f.owner, f.name)] > 1:
            f.command += " --at %s:%d" % (f.file, f.line)
    return sorted(found, key=lambda f: (f.file, f.line))


TITLES = {"wrappers": "WRAPPERS", "accessors": "ACCESSORS", "pointers": "POINTERS"}

REASONS = {"wrappers": "body is a single forwarding call",
           "accessors": "public method hands out a non-public field",
           "pointers": "raw pointers at the level asked for"}


def counted(number, noun):
    """The count and its noun, the noun losing its plural when there is exactly one."""
    if number == 1:
        return "1 %s" % noun[:-1]
    return "%d %s" % (number, noun)


def report(found, rules, resolved, scope, opts=None):
    """Print the findings for a person: what was scoped, the counts, a section per rule."""
    print("")
    heading = "  %s" % colors.bold(colors.cyan("smell"))
    if resolved:
        heading = "  %s  ·  %s" % (colors.bold(colors.cyan("smell")), colors.dim(resolved))
    print(heading)
    if scope and len(scope) <= 4:
        print("  %s  ·  %s" % (colors.dim("scope"), colors.cyan(", ".join(scope))))
    elif scope:
        print("  %s  ·  %s" % (colors.dim("scope"), colors.cyan("%d files" % len(scope))))

    counts = [counted(len([f for f in found if f.rule == rule]), rule) for rule in rules]
    count_styled = []
    for count_str in counts:
        parts = count_str.split(" ", 1)
        count_styled.append("%s %s" % (colors.bold(colors.green(parts[0])), parts[1]))
    print("  %s" % "  ·  ".join(count_styled))

    if not found:
        print("")
        print("  %s" % colors.dim("no findings"))
        print("")
        return 0

    all_findings = []
    for rule in rules:
        all_findings.extend([f for f in found if f.rule == rule])

    select = getattr(opts, "select", None)
    if select is not None:
        if 1 <= select <= len(all_findings):
            f = all_findings[select - 1]
            print("")
            print("  %s   %s   (%s)" % (
                colors.entry_badge(select),
                colors.location_link(f.file, f.line),
                colors.bold(colors.magenta(f.rule))
            ))
            if f.rule == "pointers":
                print("      %s" % colors.bold(colors.green(f.member)))
                print("      %s" % colors.yellow(POINTER_KINDS[f.name]))
            else:
                print("      %s()" % colors.bold(colors.green(f.name)))
            if f.rule == "accessors":
                print("      %s %s to public scope, declared %s"
                      % (colors.yellow("move"), colors.bold(f.member or "the field"),
                         colors.cyan(f.declared or "")))
            elif f.core:
                print("      %s" % colors.dim("declared core purpose (core_purpose_api) - kept"))
            elif f.command:
                print("      %s %s" % (colors.yellow("Suggested fix:"), colors.bold(colors.cyan(f.command))))
            print("")
            return 1
        raise Refusal("entry index %d is out of range - there are %d findings" % (select, len(all_findings)))

    finding_idx = 1
    for rule in rules:
        rows = [f for f in found if f.rule == rule]
        if not rows:
            continue
        print("")
        print("  %s  ·  %s  ·  %s" % (
            colors.style(TITLES[rule], colors.BOLD, colors.BRIGHT_CYAN),
            colors.bold(str(len(rows))),
            colors.dim(REASONS[rule])
        ))
        print("")
        width = max(len("%s:%d" % (f.file, f.line)) for f in rows)
        for index, f in enumerate(rows):
            if index:
                print("")
            loc_plain = "%s:%d" % (f.file, f.line)
            pad = " " * max(0, width - len(loc_plain))
            if f.rule == "pointers":
                print("    %s   %s%s   %s" % (
                    colors.entry_badge(finding_idx),
                    colors.location_link(f.file, f.line),
                    pad,
                    colors.bold(colors.green(f.member))
                ))
                print("        %s" % colors.yellow(POINTER_KINDS[f.name]))
            else:
                print("    %s   %s%s   %s()" % (
                    colors.entry_badge(finding_idx),
                    colors.location_link(f.file, f.line),
                    pad,
                    colors.bold(colors.green(f.name))
                ))
            if f.rule == "accessors":
                print("        %s %s to public scope, declared %s"
                      % (colors.yellow("move"), colors.bold(f.member or "the field"),
                         colors.cyan(f.declared or "")))
            elif f.core:
                print("        %s" % colors.dim("declared core purpose (core_purpose_api) - kept"))
            elif f.command:
                print("        %s" % colors.cyan(f.command))
            finding_idx += 1

    print("")
    is_interactive = (sys.stdin.isatty() and sys.stdout.isatty() and
                      getattr(opts, "interactive", False))
    if is_interactive and len(all_findings) > 1:
        choice = colors.prompt_selection(len(all_findings), "finding", default_all=False)
        while choice is not None and isinstance(choice, int):
            f = all_findings[choice - 1]
            print("")
            print("    %s   %s   (%s)" % (
                colors.entry_badge(choice),
                colors.location_link(f.file, f.line),
                colors.bold(colors.magenta(f.rule))
            ))
            if f.rule == "pointers":
                print("        %s" % colors.bold(colors.green(f.member)))
                print("        %s" % colors.yellow(POINTER_KINDS[f.name]))
            else:
                print("        %s()" % colors.bold(colors.green(f.name)))
            if f.rule == "accessors":
                print("        %s %s to public scope, declared %s"
                      % (colors.yellow("move"), colors.bold(f.member or "the field"),
                         colors.cyan(f.declared or "")))
            elif f.core:
                print("        %s" % colors.dim("declared core purpose (core_purpose_api) - kept"))
            elif f.command:
                print("        %s: %s" % (colors.yellow("Action"), colors.bold(colors.cyan(f.command))))
            print("")
            choice = colors.prompt_selection(len(all_findings), "finding", default_all=False)

    return 1


def cmd_smell(opts):
    """Report the wrappers, accessors and raw pointers, as a person reads them or as the gate parses them."""
    rules = opts.rules or list(RULES)
    found = gather(opts.scope, rules, owner=opts.owner, pointer_level=opts.pointer_level)
    if opts.porcelain:
        for f in found:
            print("%s\t%s" % (f.rule, describe(f)))
        return 0
    return report(found, rules, opts.resolved, opts.scope, opts=opts)

