"""Structural search and replace: a C++ pattern with placeholders, matched against the syntax tree
tree-sitter builds for every file in scope, and a template the placeholders fill.

    refactor.rewrite '($T) $X' 'static_cast<$T>($X)' Source Tests

`$NAME` matches exactly one node - an expression, a type, a statement - and `$$$NAME` matches a run
of sibling nodes, such as the arguments of a call. A name used twice must match the same tokens both
times, and `$_` matches anything without binding. The pattern is parsed as C++, so it matches by
structure: whitespace, line breaks and precedence are the parser's business, never the text's.

Matches nest. A placeholder's text is itself rewritten before it fills the template, so
`(float)(double) x` comes back as `static_cast<float>(static_cast<double>(x))` in one pass, and a
replacement that matches its own pattern is applied once rather than forever.

The template keeps precedence too. A placeholder sitting alone between brackets, commas or an `=`
takes its text as it stands, and drops one pair of redundant parentheses when the template already
brackets it; anywhere else, a placeholder bound to a looser expression than a postfix one is wrapped
in parentheses, so `$X.size()` with `$X` bound to `a + b` becomes `(a + b).size()`.

`--where` narrows a match by what a placeholder holds, terms joined by `and`:

    T in int,float,double        T not in bool
    X kind call_expression       X type juce::var

`kind` is the tree-sitter node type; `type` asks libclang for the expression's type, compared with
`const`, references and spacing ignored, against either its written or its canonical spelling."""

import os
import re

from ..workspace import EDIT_ROOTS, ROOT, Refusal, is_cxx
from ..reading.cxx_text import parseable
from ..reading.tree_shapes import parser

PLACEHOLDER = re.compile(r"\$\$\$([A-Za-z_][A-Za-z_0-9]*)|\$([A-Za-z_][A-Za-z_0-9]*)")
SINGLE_PREFIX = "__rw_"
RUN_PREFIX = "__rwv_"
WILDCARD = "_"

PATTERN_CONTEXTS = [("void __rw_pattern() { %s; }", "expression"),
                    ("void __rw_pattern() { %s }", "statements"),
                    ("struct __rw_pattern { %s };", "members"),
                    ("%s", "declarations")]

LOOSE_KINDS = {"binary_expression", "conditional_expression", "assignment_expression",
               "comma_expression", "cast_expression", "unary_expression", "pointer_expression",
               "sizeof_expression", "new_expression", "delete_expression", "co_await_expression",
               "throw_expression", "lambda_expression"}

OPENERS = ("(", "[", "{", ",", "return")
CLOSERS = (")", "]", "}", ",", ";")
COMPARISONS = ("==", "!=", "<=", ">=")


class Pattern:
    """The parsed pattern: its top-level nodes, which of its nodes are placeholders, and the bytes
    it was parsed from, which must outlive the nodes."""

    def __init__(self, written, nodes, singles, runs, source, tree):
        self.written = written
        self.nodes = nodes
        self.singles = singles
        self.runs = runs
        self.source = source
        self.tree = tree


class Term:
    """One `--where` term: the placeholder it tests, how, and against what."""

    def __init__(self, name, test, values):
        self.name = name
        self.test = test
        self.values = values


class Site:
    """One rewritten place: where it starts, the text it held, and the text it now holds."""

    def __init__(self, start, line, before, after):
        self.start = start
        self.line = line
        self.before = before
        self.after = after


def encode_placeholders(written):
    """The pattern with each placeholder spelt as an identifier the C++ parser accepts."""
    def spell(match):
        if match.group(1) is not None:
            return RUN_PREFIX + match.group(1)
        return SINGLE_PREFIX + match.group(2)
    return PLACEHOLDER.sub(spell, written)


def has_error(node):
    """Whether the parser gave up anywhere inside the node."""
    return node.has_error or node.is_missing


def placeholder_name(node, prefix):
    """The placeholder a node stands for, or None - the node's whole text is the placeholder's
    identifier, with the `;` of an expression statement allowed after it."""
    text = node.text.decode().strip()
    if node.type == "expression_statement" and text.endswith(";"):
        text = text[:-1].strip()
    if not text.startswith(prefix):
        return None
    name = text[len(prefix):]
    if not re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]*", name):
        return None
    return name


def mark_placeholders(node, singles, runs):
    """Record the outermost node standing for each placeholder, so `($T)` binds the whole type
    rather than the identifier inside it."""
    run = placeholder_name(node, RUN_PREFIX)
    if run is not None:
        runs[node.id] = run
        return
    single = placeholder_name(node, SINGLE_PREFIX)
    if single is not None:
        singles[node.id] = single
        return
    for child in node.children:
        mark_placeholders(child, singles, runs)


def pattern_nodes(root, context):
    """The nodes the pattern itself parsed into, out of the scaffolding it was parsed inside."""
    if context == "declarations":
        return [c for c in root.children if c.type != "comment"]
    body = root.named_children[0].child_by_field_name("body")
    inner = [c for c in body.children if c.type not in ("{", "}", "comment")]
    if context == "members":
        inner = [c for c in inner if c.type != ";"]
    if context == "expression" and len(inner) == 1 and inner[0].type == "expression_statement":
        return [c for c in inner[0].children if c.type not in (";", "comment")]
    return inner


def parse_pattern(written):
    """The pattern parsed in the first context it is valid C++ in, refused when it is valid in
    none or would match everything."""
    encoded = encode_placeholders(written)
    stripped = written.strip()
    contexts = PATTERN_CONTEXTS
    if stripped.endswith((";", "}")):
        contexts = PATTERN_CONTEXTS[1:]
    for scaffold, context in contexts:
        source = (scaffold % encoded).encode()
        tree = parser().parse(source)
        if has_error(tree.root_node):
            continue
        nodes = pattern_nodes(tree.root_node, context)
        if not nodes:
            continue
        singles, runs = {}, {}
        for node in nodes:
            mark_placeholders(node, singles, runs)
        if all(n.id in singles or n.id in runs for n in nodes):
            raise Refusal("the pattern %r is nothing but placeholders, so it would match every "
                          "node in scope" % written)
        return Pattern(written, nodes, singles, runs, source, tree)
    raise Refusal("the pattern %r does not parse as a C++ expression, statement or declaration"
                  % written)


def parse_where(written, pattern):
    """The `--where` terms, refused at the first one that names no placeholder or no test."""
    if not written:
        return []
    names = set(pattern.singles.values()) | set(pattern.runs.values())
    terms = []
    for text in re.split(r"\s+and\s+", written.strip()):
        found = re.fullmatch(r"\$?([A-Za-z_][A-Za-z_0-9]*)\s+(not\s+in|in|kind|type)\s+(.+)",
                             text.strip())
        if found is None:
            raise Refusal("--where term %r is not '<name> in|not in|kind|type <value>'" % text)
        name, test, value = found.groups()
        if name not in names:
            raise Refusal("--where names %s, which the pattern has no placeholder for" % name)
        test = " ".join(test.split())
        if test in ("in", "not in"):
            values = [v.strip() for v in value.split(",") if v.strip()]
        else:
            values = [value.strip()]
        terms.append(Term(name, test, values))
    return terms


def tokens_of(nodes):
    """The leaf tokens of a run of nodes, so two bindings compare without their whitespace."""
    found = []
    for node in nodes:
        if node.child_count == 0:
            found.append(node.text)
        else:
            found.extend(tokens_of(node.children))
    return found


def matchable(children):
    """The children the matcher sees: every node but comments."""
    return [c for c in children if c.type != "comment"]


def bind(name, nodes, bindings):
    """Bindings with the name bound to the nodes, None when the name already holds other tokens."""
    if name == WILDCARD:
        return bindings
    if name in bindings:
        if tokens_of(bindings[name]) == tokens_of(nodes):
            return bindings
        return None
    widened = dict(bindings)
    widened[name] = nodes
    return widened


def match_node(pattern, want, node, bindings):
    """Bindings extended by matching one pattern node against one source node, or None."""
    if want.id in pattern.singles:
        if node.type in ("ERROR", "comment"):
            return None
        return bind(pattern.singles[want.id], [node], bindings)
    if want.child_count == 0:
        if node.child_count == 0 and node.text == want.text:
            return bindings
        return None
    if want.type != node.type:
        return None
    ended = match_run(pattern, matchable(want.children), 0, matchable(node.children), 0,
                      bindings, True)
    if ended is None:
        return None
    return ended[1]


def match_run(pattern, wants, wi, nodes, ni, bindings, whole):
    """(end, bindings) for matching the pattern nodes from `wi` against the siblings from `ni`, or
    None. `whole` demands every sibling be consumed; a run placeholder tries the shortest span
    first and backs off from there."""
    if wi == len(wants):
        if whole and ni != len(nodes):
            return None
        return ni, bindings
    want = wants[wi]
    if want.id in pattern.runs:
        for end in range(ni, len(nodes) + 1):
            bound = bind(pattern.runs[want.id], nodes[ni:end], bindings)
            if bound is None:
                continue
            ended = match_run(pattern, wants, wi + 1, nodes, end, bound, whole)
            if ended is not None:
                return ended
        return None
    if ni == len(nodes):
        return None
    bound = match_node(pattern, want, nodes[ni], bindings)
    if bound is None:
        return None
    return match_run(pattern, wants, wi + 1, nodes, ni + 1, bound, whole)


def normal_type(spelling):
    """A type spelling with const, references and spacing taken out, for `type` terms."""
    spelling = re.sub(r"\bconst\b", "", spelling)
    spelling = spelling.replace("&", "")
    return "".join(spelling.split())


class TypeOracle:
    """The types libclang gives the expressions of one file, keyed by byte extent, parsed once
    and only when a `type` term asks."""

    def __init__(self, rel):
        self.rel = rel
        self.extents = None

    def types_at(self, start, end):
        """Every type spelling libclang gives a cursor spanning exactly those bytes."""
        if self.extents is None:
            self.extents = self.load()
        return self.extents.get((start, end), set())

    def load(self):
        """Parse the file with its compile flags and index every expression cursor by extent."""
        from ..reading.cxx_ast import cindex, loads_modules, unit_arguments
        ci = cindex()
        args, unit = unit_arguments(self.rel)
        target = os.path.join(ROOT, self.rel)
        if not loads_modules(args):
            args = args + ["-fdelayed-template-parsing"]
        tu = ci.Index.create().parse(unit, args=args)
        wanted = os.path.realpath(target)
        extents = {}
        for cursor in tu.cursor.walk_preorder():
            located = cursor.location.file
            if located is None or os.path.realpath(located.name) != wanted:
                continue
            where = cursor.extent
            if where.start.file is None:
                continue
            if os.path.realpath(where.start.file.name) != wanted:
                continue
            if not cursor.kind.is_expression() and cursor.kind != ci.CursorKind.UNEXPOSED_EXPR:
                continue
            spellings = extents.setdefault((where.start.offset, where.end.offset), set())
            spellings.add(normal_type(cursor.type.spelling))
            spellings.add(normal_type(cursor.type.get_canonical().spelling))
        return extents


def satisfies(terms, bindings, oracle):
    """Whether the bindings pass every `--where` term."""
    for term in terms:
        nodes = bindings.get(term.name, [])
        text = "".join(t.decode() for t in tokens_of(nodes))
        if term.test == "in" and text not in ["".join(v.split()) for v in term.values]:
            return False
        if term.test == "not in" and text in ["".join(v.split()) for v in term.values]:
            return False
        if term.test == "kind" and not (len(nodes) == 1 and nodes[0].type == term.values[0]):
            return False
        if term.test == "type":
            if not nodes:
                return False
            found = oracle.types_at(nodes[0].start_byte, nodes[-1].end_byte)
            if normal_type(term.values[0]) not in found:
                return False
    return True


class FileRewrite:
    """One file's rewrite: the source bytes, the pattern and template, and the sites rewritten."""

    def __init__(self, rel, source, pattern, template, terms):
        self.rel = rel
        self.source = source
        self.pattern = pattern
        self.template = template
        self.terms = terms
        self.oracle = TypeOracle(rel)
        self.sites = {}

    def render_node(self, node):
        """The node's text with every match inside it rewritten."""
        children = node.children
        if not children:
            return self.source[node.start_byte:node.end_byte].decode()
        inner = self.render_siblings(children)
        head = self.source[node.start_byte:children[0].start_byte].decode()
        tail = self.source[children[-1].end_byte:node.end_byte].decode()
        return head + inner + tail

    def render_siblings(self, siblings):
        """A run of siblings, gaps and all, with pattern matches among them replaced by the filled
        template and everything else rendered node by node."""
        if not siblings:
            return ""
        visible = matchable(siblings)
        replaced = {}
        index = 0
        while index < len(visible):
            ended = match_run(self.pattern, self.pattern.nodes, 0, visible, index, {}, False)
            if ended is not None and ended[0] > index and satisfies(self.terms, ended[1],
                                                                   self.oracle):
                replaced[visible[index].id] = (visible[ended[0] - 1], ended[1])
                index = ended[0]
            else:
                index += 1

        pieces = []
        position = siblings[0].start_byte
        skip_until = None
        for node in siblings:
            if skip_until is not None:
                if node.end_byte <= skip_until:
                    continue
                skip_until = None
            pieces.append(self.source[position:node.start_byte].decode())
            if node.id in replaced:
                last, bindings = replaced[node.id]
                pieces.append(self.fill(node, last, bindings))
                position = last.end_byte
                skip_until = last.end_byte
                continue
            pieces.append(self.render_node(node))
            position = node.end_byte
        return "".join(pieces)

    def fill(self, first, last, bindings):
        """The template with each placeholder replaced by its rewritten binding, recorded as a
        site."""
        rendered = fill_template(self.template, bindings, self)
        before = self.source[first.start_byte:last.end_byte].decode()
        self.sites[first.start_byte] = Site(first.start_byte, first.start_point[0] + 1,
                                            before, rendered)
        return rendered

    def binding_text(self, nodes, bracketed):
        """A binding's rewritten text, one layer of parentheses lighter when the template already
        brackets it."""
        if bracketed and len(nodes) == 1 and nodes[0].type == "parenthesized_expression":
            inside = matchable(nodes[0].children)[1:-1]
            if len(inside) == 1 and inside[0].type != "comma_expression":
                return self.render_siblings(inside)
        if not nodes:
            return ""
        return self.render_siblings(nodes)


def stands_alone(template, start, end):
    """Whether a placeholder is delimited on both sides - by brackets, commas, an assignment, a
    `return`, or the angle brackets of a template argument written flush against a name."""
    before = template[:start]
    after = template[end:]
    trimmed_before = before.rstrip()
    trimmed_after = after.lstrip()
    opens = (not trimmed_before or trimmed_before.endswith(OPENERS)
             or re.search(r"[A-Za-z_0-9]<$", before) is not None
             or (trimmed_before.endswith("=") and not trimmed_before.endswith(COMPARISONS)))
    closes = (not trimmed_after or trimmed_after.startswith(CLOSERS) or after.startswith(">"))
    return opens and closes


def fill_template(template, bindings, rewrite):
    """The template with every placeholder spelt out, bracketed where precedence needs it."""
    pieces = []
    position = 0
    for found in PLACEHOLDER.finditer(template):
        name = found.group(1) or found.group(2)
        nodes = bindings[name]
        if not nodes:
            written = "".join(pieces) + template[position:found.start()]
            separator = re.search(r",\s*$", written)
            if separator is not None:
                pieces = [written[:separator.start()]]
                position = found.end()
                continue
            following = re.match(r"\s*,\s*", template[found.end():])
            pieces.append(template[position:found.start()])
            position = found.end()
            if following is not None:
                position += following.end()
            continue
        alone = stands_alone(template, found.start(), found.end())
        bracketed = (template[:found.start()].rstrip().endswith("(")
                     and template[found.end():].lstrip().startswith(")"))
        text = rewrite.binding_text(nodes, bracketed)
        loose = len(nodes) == 1 and nodes[0].type in LOOSE_KINDS
        if not alone and loose:
            text = "(" + text + ")"
        pieces.append(template[position:found.start()])
        pieces.append(text)
        position = found.end()
    pieces.append(template[position:])
    return "".join(pieces)


def check_template(template, pattern):
    """Refuse a template naming a placeholder the pattern does not bind."""
    bound = set(pattern.singles.values()) | set(pattern.runs.values())
    for found in PLACEHOLDER.finditer(template):
        name = found.group(1) or found.group(2)
        if name == WILDCARD:
            raise Refusal("the replacement uses $_, which matches without binding anything")
        if name not in bound:
            raise Refusal("the replacement uses $%s, which the pattern never binds" % name)


def rewrite_scope(words, resolve_scope, opts):
    """The files to rewrite: paths under Source/ or Tests/, 'all' for both, and anything else
    resolved the way the other commands resolve it."""
    files = []
    rest = []
    for word in words:
        if word == "all":
            for root in EDIT_ROOTS:
                files += cxx_files_under(root)
            continue
        found = os.path.realpath(os.path.join(ROOT, word.lstrip(os.sep)))
        if not os.path.exists(word) and os.path.exists(found):
            word = found
        if os.path.exists(word):
            rel = os.path.relpath(os.path.realpath(word), os.path.realpath(ROOT))
            if rel == os.curdir:
                for root in EDIT_ROOTS:
                    files += cxx_files_under(root)
                continue
            if rel.split(os.sep)[0] not in EDIT_ROOTS:
                raise Refusal("%s is outside %s, which is all refactor.rewrite changes"
                              % (word, " and ".join(r + "/" for r in EDIT_ROOTS)))
            if os.path.isdir(os.path.join(ROOT, rel)):
                files += cxx_files_under(rel)
            else:
                files.append(rel)
            continue
        rest.append(word)
    if rest or not files:
        resolve_scope(opts, rest)
        files += opts.scope
    return sorted(set(files))


def cxx_files_under(rel):
    """Every .cpp and .h under a project directory, as paths relative to the project root."""
    found = []
    for base, _, names in os.walk(os.path.join(ROOT, rel)):
        for name in names:
            if is_cxx(name):
                found.append(os.path.relpath(os.path.join(base, name), ROOT))
    return found


def compact(text, width=110):
    """Text on one line, whitespace runs collapsed, cut to the width."""
    flat = " ".join(text.split())
    if len(flat) > width:
        return flat[:width - 1] + "…"
    return flat


def cmd_rewrite(opts, resolve_scope):
    """({rel: new text}, note) for every file where the pattern matches, printing each site."""
    pattern = parse_pattern(opts.pattern)
    check_template(opts.replacement, pattern)
    terms = parse_where(" and ".join(opts.where or []), pattern)
    files = rewrite_scope(opts.words, resolve_scope, opts)

    edits = {}
    total = 0
    for rel in files:
        with open(os.path.join(ROOT, rel), "rb") as fh:
            source = fh.read()
        tree = parser().parse(parseable(source))
        rewrite = FileRewrite(rel, source, pattern, opts.replacement, terms)
        rendered = rewrite.render_node(tree.root_node)
        if not rewrite.sites:
            continue
        edits[rel] = rendered
        for start in sorted(rewrite.sites):
            site = rewrite.sites[start]
            print("  %s:%d  %s  ->  %s" % (rel, site.line, compact(site.before, 60),
                                          compact(site.after, 60)))
        total += len(rewrite.sites)

    if not edits:
        return {}, "no site in %d file(s) matches %r" % (len(files), opts.pattern)
    note = "rewrote %d site(s) of %r as %r in %d file(s)" % (total, opts.pattern,
                                                            opts.replacement, len(edits))
    return edits, note
