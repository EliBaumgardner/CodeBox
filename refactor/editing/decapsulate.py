"""Dissolving a function into its call sites: the body it moves, and how each call absorbs it."""

import re

from ..workspace import SOURCES, Refusal, read, source_files
from ..reading.cxx_text import (mask, line_offsets, line_at, match_brace, match_paren, split_top,
                       identifiers, replace_identifiers, simple_arg, mutated)
from ..reading.cxx_scan import (scan_functions, scan_members, owner_at, find_header_for,
                       find_declaration, free_declarations, parse_params, parse_declarations)
from ..ide_selection import ide_selection, qualified_from_selection
from ..reading.index import Clangd


def trailing_return_only(body, bmask):
    """True when nothing returns, or a single bare 'return;' ends the body."""
    hits = [m.start() for m in re.finditer(r"\breturn\b", bmask)]
    if not hits:
        return True
    if len(hits) > 1:
        return False
    return re.fullmatch(r"return\s*;", body[hits[0]:].strip()) is not None


def statement_call(masked, start, close):
    """(line start, offset past the ';') when the call is a whole statement on its own."""
    line_start = masked.rfind("\n", 0, start) + 1
    if masked[line_start:start].strip():
        return None
    semi = re.match(r"[ \t]*;", masked[close + 1:])
    if semi is None:
        return None
    return line_start, close + 1 + semi.end()


def inlined_needs_parens(fmask, a, b, built):
    """True when the surrounding expression would rebind the inlined text unless bracketed."""
    if len(split_top(built, mask(built))) > 1:
        return True
    before = a - 1
    while before >= 0 and fmask[before] in " \t\n":
        before -= 1
    after = b
    while after < len(fmask) and fmask[after] in " \t\n":
        after += 1
    if before >= 0 and after < len(fmask) and fmask[before] == "(" and fmask[after] == ")":
        return False
    if after < len(fmask) and fmask[after] == ";" and re.search(r"\breturn\s*$", fmask[:a]):
        return False
    return True


def block_lines(raw_body):
    lines = raw_body.split("\n")
    while lines and not lines[0].strip():
        lines.pop(0)
    while lines and not lines[-1].strip():
        lines.pop()
    return lines


def inline_block(body_lines, decls, braced, indent, mapping):
    """The moved statements, dedented to the call site and braced when they declare anything."""
    widths = [len(l) - len(l.lstrip()) for l in body_lines if l.strip()]
    shift = min(widths) if widths else 0
    dedented = []
    for l in body_lines:
        if not l.strip():
            dedented.append("")
            continue
        dedented.append(l[shift:] if len(l) > shift else l.lstrip())
    joined = replace_identifiers("\n".join(dedented), mapping)
    joined = re.sub(r"\s*\breturn\s*;\s*$", "", joined)
    out = decls + [l for l in joined.split("\n")]
    while out and not out[-1].strip():
        out.pop()
    pad = indent
    if decls or braced:
        pad = indent + "    "
    inner = "\n".join((pad + l).rstrip() for l in out)
    if decls or braced:
        return indent + "{\n" + inner + "\n" + indent + "}"
    return inner


class DecapTarget:
    """The one definition a target names, and the span of its file that definition occupies."""

    def __init__(self, qual, funcs, at=None):
        self.qualified = qual
        self.owner, self.name = "", qual
        if "::" in qual:
            self.owner, self.name = qual.split("::", 1)
        if not re.fullmatch(r"~?[A-Za-z_]\w*", self.name):
            raise Refusal("target must be <Class>::<name>, or <name> for a free function")

        defs = [f for f in funcs if f.owner == self.owner and f.name == self.name]
        if not defs:
            raise Refusal("no definition of %s found under %s/" % (qual, SOURCES))
        self.overloaded = len(defs) > 1
        if self.overloaded and at is None:
            raise Refusal("%s has %d definitions - name the one to dissolve with --at:\n%s"
                          % (qual, len(defs), "\n".join("  refactor.decap %s --at %s:%d"
                                                        % (qual, f.file, f.start) for f in defs)))
        if at is not None:
            at_file, _, at_line = at.rpartition(":")
            if not at_line.isdigit():
                raise Refusal("--at takes <file>:<line>, got %s" % at)
            defs = [f for f in defs if f.file == at_file and f.start <= int(at_line) <= f.end]
            if not defs:
                raise Refusal("no definition of %s spans %s" % (qual, at))
        self.definition = defs[0]
        self.file = self.definition.file

        self.rival = sorted({f.owner for f in funcs
                             if f.name == self.name and f.owner != self.owner})

        self.text = read(self.file)
        self.masked = mask(self.text)
        offs = line_offsets(self.text)
        self.seg_start, self.seg_end = offs[self.definition.start - 1], offs[self.definition.end]
        self.open_brace = self.masked.index("{", self.seg_start)
        self.close_brace = match_brace(self.masked, self.open_brace)
        if self.close_brace > self.seg_end:
            raise Refusal("definition body runs past its scanned extent")

        cut = self.text.find("\n", self.close_brace)
        cut = len(self.text) if cut < 0 else cut + 1
        while self.text[cut:cut + 1] == "\n":
            cut += 1
        self.cut_end = cut

    def defines(self, rel, offset):
        return rel == self.file and self.seg_start <= offset < self.seg_end


class DecapsulatedBody:
    """What the definition moves into its callers: a single expression, or a block of statements."""

    def __init__(self, target, files, funcs):
        self.signature = target.text[target.seg_start:target.open_brace]
        self.params = parse_params(self.signature)
        self.param_names = [p[1] for p in self.params if p[1]]
        self.raw = target.text[target.open_brace + 1:target.close_brace]
        self.text = self.raw.strip()
        self.masked = mask(self.text)
        if not self.text:
            raise Refusal("body is empty; delete the function instead of decapsulating it")

        self.single = (self.masked.count(";") <= 1 and "{" not in self.masked
                       and not re.search(r"\b(for|while|switch|if)\b", self.masked))
        self.returns, self.expr = False, ""
        self.lines, self.decls, self.free_names = [], {}, []
        if self.single:
            self.returns = bool(re.match(r"^return\b", self.text))
            self.expr = re.sub(r"^return\b", "", self.text).strip().rstrip(";").strip()
            if not self.expr:
                raise Refusal("body is empty; delete the function instead of decapsulating it")
            self.source = self.expr
        else:
            if not trailing_return_only(self.text, self.masked):
                raise Refusal("%s returns before its last statement - decapsulating it would "
                              "return from the caller instead" % target.qualified)
            self.lines = block_lines(self.raw)
            self.decls = parse_declarations(self.lines)
            self.free_names = [i for i in identifiers(mask("\n".join(self.lines)))
                               if i not in self.decls and i not in self.param_names]
            self.source = "\n".join(self.lines)

        self.members = scan_members(files).get(target.owner, {})
        member_funcs = {f.name for f in funcs
                        if f.owner == target.owner and f.name != target.name}
        if not target.owner:
            self.members, member_funcs = {}, set()
        self.touched = [i for i in identifiers(mask(self.source))
                        if (i in self.members or i in member_funcs)
                        and i not in self.param_names]


def locate_declaration(target, body, files):
    """(file, span) of the declaration the decap must delete, and the dispatch check on it."""
    if target.owner:
        header = find_header_for(target.owner, files)
        if header is None:
            raise Refusal("no header declares class %s" % target.owner)
        signature = None
        if target.overloaded:
            signature = target.definition.signature
        span = find_declaration(read(header), target.name, signature)
        if span is None and target.file != header:
            raise Refusal("no declaration of %s in %s" % (target.name, header))
    else:
        declared = [(rel, hspan) for rel, hspan in free_declarations(files, target.name)
                    if rel != target.file or not (target.seg_start <= hspan[0] < target.seg_end)]
        if len(declared) > 1:
            raise Refusal("%s is declared in %s - cannot choose which declaration to remove"
                          % (target.name, ", ".join(rel for rel, _ in declared)))
        header, span = None, None
        if declared:
            header, span = declared[0]

    decl_text = body.signature
    if span is not None:
        decl_text = read(header)[span[0]:span[1]]
    if re.search(r"\b(virtual|override|final)\b", mask(decl_text)):
        raise Refusal("%s is virtual or an override - decapsulating would change dispatch"
                      % target.qualified)
    return header, span


class CallSite:
    """One textual call of the function being dissolved, with its arguments and its scope."""

    def __init__(self, funcs, rel, text, masked, offs, match):
        self.rel = rel
        self.text = text
        self.masked = masked
        self.match = match
        self.start = match.start()
        self.close = match_paren(masked, match.end() - 1)
        args_text = text[match.end():self.close]
        self.args = split_top(args_text, mask(args_text))
        self.where = "%s:%d" % (rel, line_at(offs, self.start))
        self.receiver, self.op = match.group(1), match.group(2)
        self.func = owner_at(funcs, rel, self.start, offs)
        self.owner = self.func.owner if self.func else ""


def member_mapping(target, body, site):
    """How the moved body must name the owner's members once it sits in another class."""
    mapping = {}
    if site.owner == target.owner or not body.touched:
        return mapping
    if not site.receiver:
        raise Refusal("call in %s (%s) has no receiver but the body uses %s's members"
                      % (site.rel, site.owner or "free function", target.owner))
    blocked = [t for t in body.touched if body.members.get(t, "public") != "public"]
    if blocked:
        raise Refusal(
            "decapsulating into %s would reach %s's non-public %s - "
            "make it public first, then re-run"
            % (site.owner or "a free function", target.owner, ", ".join(sorted(blocked))))
    for t in body.touched:
        mapping[t] = site.receiver + site.op + t
    return mapping


def needs_bracketing(arg, name, expr):
    """True when the argument must be bracketed to keep its meaning where the body uses the name.

    A braced list never is - brackets around one do not compile - and nor is an argument whose
    every use stands alone as a whole argument, between '(' or ',' and ')' or ','."""
    if simple_arg(arg) or (arg.startswith("{") and match_brace(mask(arg), 0) == len(arg) - 1):
        return False
    emask = mask(expr)
    for use in re.finditer(r"\b" + re.escape(name) + r"\b", emask):
        before = emask[:use.start()].rstrip()[-1:]
        after = emask[use.end():].lstrip()[:1]
        if before not in ("(", ",") or after not in (")", ","):
            return True
    return False


def substitute_expression(body, site, mapping):
    """Replace the call with the expression, bracketed only where the context would rebind it."""
    for (ptype, pname), arg in zip(body.params, site.args):
        if pname is None:
            continue
        uses = len(re.findall(r"\b" + re.escape(pname) + r"\b", mask(body.expr)))
        if uses > 1 and not simple_arg(arg):
            raise Refusal(
                "parameter %s is used %d times and %s passes the non-trivial "
                "argument '%s' - decapsulating would evaluate it %d times"
                % (pname, uses, site.where, arg.strip(), uses))
        text_arg = arg.strip()
        if needs_bracketing(text_arg, pname, body.expr):
            text_arg = "(" + text_arg + ")"
        mapping[pname] = text_arg

    built = replace_identifiers(body.expr, mapping)
    if body.returns and inlined_needs_parens(site.masked, site.start, site.close + 1, built):
        built = "(" + built + ")"
    return site.start, site.close + 1, built


def inline_statements(target, body, site, mapping):
    """Replace the whole call statement with the moved block, binding arguments to locals."""
    stmt = statement_call(site.masked, site.start, site.close)
    if stmt is None:
        raise Refusal("%s does not stand alone as a statement - a body of several "
                      "statements can only be decapsulated into a call whose result "
                      "is unused" % site.where)
    site_lines = []
    if site.func:
        site_lines = site.text.split("\n")[site.func.start - 1:site.func.end]
    clash = sorted(set(body.free_names) & set(parse_declarations(site_lines)))
    if clash:
        raise Refusal("%s declares %s, which %s reads from its own scope - the "
                      "decapsulated body would bind to the caller's instead"
                      % (site.where, ", ".join(clash), target.qualified))

    decls = []
    for (ptype, pname), arg in zip(body.params, site.args):
        arg_text = arg.strip()
        if pname is None:
            if not simple_arg(arg_text):
                raise Refusal("%s passes '%s' to an unnamed parameter - it would "
                              "stop being evaluated" % (site.where, arg_text))
            continue
        if not ptype:
            raise Refusal("parameter %s has no type the script can name" % pname)
        by_value = not ptype.rstrip().endswith("&")
        if simple_arg(arg_text) and not (by_value and mutated(body.text, pname)):
            mapping[pname] = arg_text
            continue
        if re.search(r"\b" + re.escape(pname) + r"\b", mask(arg_text)):
            raise Refusal("%s passes '%s' for parameter %s - the copy would "
                          "initialise itself" % (site.where, arg_text, pname))
        decls.append("%s %s = %s;" % (ptype, pname, arg_text))

    indent = re.match(r"[ \t]*", site.text[stmt[0]:]).group(0)
    return stmt[0], stmt[1], inline_block(body.lines, decls, bool(body.decls), indent, mapping)


def call_pattern(target):
    """The regex that finds every call of the function, with its receiver when it has one."""
    scope_prefix = r"(?:::\s*)?"
    if target.owner:
        scope_prefix = r"(?:\b" + re.escape(target.owner) + r"\s*::\s*)?"
    return re.compile(r"(?:([A-Za-z_][\w\.\->]*?)\s*(\.|->)\s*)?"
                      + scope_prefix + r"\b" + re.escape(target.name) + r"\s*\(")


def name_offset(match, name):
    """Where the function's own name starts inside a call the pattern matched, which is the
    position clangd reports a reference at."""
    whole = match.group(0)
    head = whole[:whole.rindex("(")]
    return match.start() + head.rindex(name)


def rewrite_call_sites(target, body, header, span, files, funcs, resolved):
    """({file: new text}, how many calls were rewritten), the definition itself cut out.

    `resolved` is the index's answer for which name positions really are this function, or None
    when no index was available and the pattern's word match has to stand on its own."""
    pattern = call_pattern(target)
    edits = {}
    sites = 0
    for rel in files:
        ftext = read(rel)
        fmask = mask(ftext)
        foffs = line_offsets(ftext)
        repls = []
        for m in pattern.finditer(fmask):
            if target.defines(rel, m.start()):
                continue
            if span is not None and rel == header and span[0] <= m.start() < span[1]:
                continue
            if resolved is not None and (rel, name_offset(m, target.name)) not in resolved:
                continue
            site = CallSite(funcs, rel, ftext, fmask, foffs, m)
            if len(site.args) != len(body.param_names):
                raise Refusal("%s passes %d args for %d parameters"
                              % (site.where, len(site.args), len(body.param_names)))

            mapping = member_mapping(target, body, site)
            if body.single:
                repls.append(substitute_expression(body, site, mapping))
            else:
                repls.append(inline_statements(target, body, site, mapping))
            sites += 1

        if rel == target.file:
            repls.append((target.seg_start, target.cut_end, ""))
        if repls:
            for start, stop, built in sorted(repls, reverse=True):
                ftext = ftext[:start] + built + ftext[stop:]
            if rel == target.file:
                ftext = re.sub(r"[ \t]*namespace\s*\{\s*\}[ \t]*\n+", "", ftext)
            edits[rel] = ftext
    return edits, sites


def remove_declaration(edits, header, span, target):
    """Delete the whole line the surviving declaration sits on."""
    htext = edits.get(header, read(header))
    signature = None
    if target.overloaded:
        signature = target.definition.signature
    hspan = find_declaration(htext, target.name, signature)
    if hspan is None:
        raise Refusal("declaration of %s moved while editing" % target.name)
    dstart = htext.rfind("\n", 0, hspan[0]) + 1
    dstop = htext.find("\n", hspan[1])
    dstop = len(htext) if dstop < 0 else dstop + 1
    edits[header] = htext[:dstart] + htext[dstop:]


def resolve_references(target):
    """{(file, offset)} naming every reference the index knows of, or None when clangd or the
    compile database is missing and the caller must fall back to matching text."""
    line = read(target.file).split("\n")[target.definition.start - 1]
    sited = re.search(r"\b" + re.escape(target.name) + r"\s*\(", line)
    if sited is None:
        return None
    session = Clangd()
    try:
        session.start()
        found = session.references(target.file, target.definition.start, sited.start())
    except Refusal:
        return None
    finally:
        session.stop()
    resolved = set()
    offsets = {}
    for rel, row, column in found:
        if rel not in offsets:
            offsets[rel] = line_offsets(read(rel))
        resolved.add((rel, offsets[rel][row - 1] + column))
    return resolved


def cmd_decapsulate(qual, opts):
    """Dissolve one function into every call site, and delete its definition and declaration."""
    files = source_files()
    funcs = scan_functions(files)
    if qual is None:
        qual = qualified_from_selection(ide_selection(), funcs)
        print("refactor: editor selection names %s" % qual)

    target = DecapTarget(qual, funcs, getattr(opts, "at", None))
    resolved = resolve_references(target)
    if resolved is None and target.rival:
        raise Refusal(
            "the name %s is also defined in %s - call sites cannot be told apart textually, "
            "and the clangd index that could tell them apart is unavailable"
            % (target.name, ", ".join(x or "<free>" for x in target.rival)))
    if resolved is None and target.overloaded:
        raise Refusal("%s is overloaded - its call sites cannot be told apart textually, and the "
                      "clangd index that could tell them apart is unavailable" % qual)
    body = DecapsulatedBody(target, files, funcs)
    header, span = locate_declaration(target, body, files)
    edits, sites = rewrite_call_sites(target, body, header, span, files, funcs, resolved)

    taken = re.compile(r"&\s*(?:" + re.escape(target.owner) + r"::)?"
                       + re.escape(target.name) + r"\b")
    for rel in files:
        if taken.search(mask(read(rel))):
            raise Refusal("the address of %s is taken in %s" % (target.name, rel))

    if span is not None:
        remove_declaration(edits, header, span, target)

    if sites == 0:
        return edits, "removed %s, which had no call sites" % qual
    return edits, "decapsulated %s into %d call site(s)" % (qual, sites)
