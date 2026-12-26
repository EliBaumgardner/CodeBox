"""Finding the declarations in the tree: which functions exist, what they own, what types names carry."""

import os
import re
import subprocess
import tempfile

from ..workspace import ROOT, TOOL, Refusal, declares, read
from .cxx_text import KEYWORDS, mask, line_offsets, match_paren, split_top

SCALARS = {
    "int", "float", "double", "bool", "char", "unsigned", "long", "short",
    "size_t", "uint32_t", "int64_t", "uint8_t", "juce::int64", "juce::uint32",
}

TYPE_WORDS = {
    "auto", "const", "constexpr", "static", "extern", "int", "float", "double",
    "bool", "char", "void", "unsigned", "signed", "long", "short", "size_t",
    "struct", "class", "enum", "std", "juce",
}

DECLARATION_WORDS = {"static", "virtual", "explicit", "constexpr", "friend", "inline", "extern"}

TRAILING_QUALIFIERS = ("const", "noexcept", "override", "final")


def declaration_head(signature, name):
    """What a signature puts before the function's own name, less the text that is no part of
    what it declares: the tail of a statement sharing the line, an access label, a template
    header, an operator's own spelling, and the class the name is qualified by."""
    head = signature.split("(")[0]
    head = re.sub(r"^.*[};]", "", head)
    head = re.sub(r"^.*?\b(?:public|private|protected)\s*:(?!:)", "", head)
    head = re.sub(r"^\s*template\s*<[^>]*>", "", head)
    head = re.sub(re.escape(name) + r"\s*$", "", head.strip())
    head = re.sub(r"\boperator\s*[^\w\s]*$", "", head.strip())
    return re.sub(r"(?:[A-Za-z_]\w*\s*::\s*)+$", "", head.strip())


def return_type(signature, name):
    """The type a signature says the function hands back, spelt as the signature spells it.

    What stands before the name is the answer, once the words that only say where the declaration
    lives have come off it. A constructor names no type and answers with nothing."""
    written = declaration_head(signature, name).split()
    while written and written[0] in DECLARATION_WORDS:
        written.pop(0)
    return " ".join(written)


def declaration_keywords(signature, name):
    """The words a signature carries about the declaration itself rather than about what it
    hands back: the specifiers standing before the type, and the qualifiers standing after the
    parameters.

    The const of a const return type is part of that type rather than one of these, which is why
    only what follows the parameter list is read for a trailing const. A signature whose brackets
    do not balance - a default argument holding a brace cuts one short - carries the specifiers it
    showed and no qualifiers."""
    found = [word for word in declaration_head(signature, name).split() if word in DECLARATION_WORDS]
    masked = mask(signature)
    opened = masked.find("(")
    if opened < 0:
        return found
    try:
        after = signature[match_paren(masked, opened) + 1:]
    except Refusal:
        return found
    for word in TRAILING_QUALIFIERS:
        if re.search(r"\b%s\b" % word, after):
            found.append(word)
    return found


class Func:
    def __init__(self, row):
        self.file = row[1]
        self.start = int(row[2])
        self.end = int(row[3])
        self.stmts = int(row[4])
        self.nested = int(row[5])
        self.kind = row[6]
        self.name = row[7]
        self.owner = row[8]
        self.signature = row[11]
        self.returns = return_type(self.signature, self.name)
        self.keywords = declaration_keywords(self.signature, self.name)


def scan_functions(files):
    """Every function definition in the given files, as Func rows from cxx-scan.awk."""
    cmd = ["awk", "-v", "MINBLOCK=999999", "-f", os.path.join(TOOL, "cxx-scan.awk")] + files
    proc = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)
    out = []
    for line in proc.stdout.splitlines():
        row = line.split("\t")
        if row and row[0] == "F" and len(row) >= 12:
            out.append(Func(row))
    return out


def scan_edited(rel, body):
    """Rescan a file's pending text rather than what is still on disk."""
    handle, tmp = tempfile.mkstemp(suffix="-" + os.path.basename(rel))
    with os.fdopen(handle, "w") as fh:
        fh.write(body)
    try:
        found = scan_functions([tmp])
    finally:
        os.remove(tmp)
    for f in found:
        f.file = rel
    return found


def scan_members(files):
    """class -> {member name: visibility}, covering variables and functions alike. A class is read
    from a header or from a module unit (.cppm), where it may be declared with export."""
    table = {}
    for rel in files:
        if not declares(rel):
            continue
        depth = 0
        stack = []
        pending = None
        for line in mask(read(rel)).split("\n"):
            label = re.match(r"\s*(public|private|protected)\s*:", line)
            opening = re.match(r"\s*(?:export\s+)?(?:template\s*<[^>]*>\s*)?(class|struct)\s+([A-Za-z_]\w*)", line)
            if label and stack:
                stack[-1][2] = label.group(1)
            elif opening and not re.search(r";\s*$", line):
                pending = [opening.group(2),
                           "public" if opening.group(1) == "struct" else "private"]
            elif stack and not re.match(r"\s*(using|typedef|friend|template|#|\})", line):
                owner, _, access = stack[-1]
                call = re.search(r"([A-Za-z_]\w*)\s*\(", line)
                if call and call.group(1) not in KEYWORDS and call.group(1) != owner:
                    table[owner].setdefault(call.group(1), access)
                elif not call and line.rstrip().endswith(";"):
                    decl = re.sub(r"\s*=.*$", "", line)
                    decl = re.sub(r";\s*$", "", decl)
                    decl = re.sub(r"\[[^\]]*\]\s*$", "", decl)
                    named = re.search(r"([A-Za-z_]\w*)\s*$", decl)
                    if named and re.search(r"\s", decl.strip()):
                        table[owner].setdefault(named.group(1), access)
            for ch in line:
                if ch == "{":
                    depth += 1
                    if pending is not None:
                        stack.append([pending[0], depth, pending[1]])
                        table.setdefault(pending[0], {})
                        pending = None
                elif ch == "}":
                    if stack and stack[-1][1] == depth:
                        stack.pop()
                    depth -= 1
    return table


def owner_at(funcs, rel, offset, offs):
    """The function an offset falls inside, or None when it falls between definitions."""
    line = 1
    for i, start in enumerate(offs):
        if start > offset:
            line = i
            break
    for f in funcs:
        if f.file == rel and f.start <= line <= f.end:
            return f
    return None


def find_header_for(cls, files, near=None):
    pattern = re.compile(r"\b(class|struct)\s+" + re.escape(cls) + r"\b([^;{]*)\{")
    headers = [rel for rel in files if declares(rel)]
    if near:
        stem = os.path.splitext(near)[0]
        headers = ([rel for rel in headers if os.path.splitext(rel)[0] == stem]
                   + [rel for rel in headers if os.path.splitext(rel)[0] != stem])
    for rel in headers:
        if pattern.search(mask(read(rel))):
            return rel
    return None


def find_declaration(text, name, signature=None):
    """(start, stop) of the first declaration of the name that is not a definition.

    Given the signature of one overload's definition, it is the declaration whose parameter
    types match that signature's, spacing aside, rather than the first of the name."""
    masked = mask(text)
    wanted = None
    if signature is not None:
        wanted = [re.sub(r"\s*([&*,<>]|::)\s*", r"\1", re.sub(r"\s+", " ", kind))
                  for kind, _ in parse_params(signature)]
    for m in re.finditer(r"(^[ \t]*)([^\n;{}]*?\b" + re.escape(name) + r"\s*\()", masked, re.M):
        close = match_paren(masked, m.end() - 1)
        rest = masked[close + 1:]
        term = rest.find(";")
        brace = rest.find("{")
        if term < 0:
            continue
        if 0 <= brace < term:
            continue
        declared = [re.sub(r"\s*([&*,<>]|::)\s*", r"\1", re.sub(r"\s+", " ", kind))
                    for kind, _ in parse_params(text[m.start():close + 1])]
        if wanted is not None and declared != wanted:
            continue
        return m.start(), close + 1 + term + 1
    return None


def free_declarations(files, name):
    """(file, span) for every declaration-shaped mention of a free function's name."""
    found = []
    shape = re.compile(r"[ \t]*(?:(?:static|extern|const|constexpr)\s+)*"
                       r"[A-Za-z_][\w:]*(?:\s*<[^;]*>)?[\s\*&]+")
    for rel in files:
        text = read(rel)
        span = find_declaration(text, name)
        if span is None:
            continue
        prefix = text[span[0]:span[0] + text[span[0]:span[1]].find(name)]
        lead = re.match(r"[ \t]*([A-Za-z_]\w*)", prefix)
        if lead is None or (lead.group(1) in KEYWORDS and lead.group(1) not in TYPE_WORDS):
            continue
        if not shape.fullmatch(prefix):
            continue
        found.append((rel, span))
    return found


def parse_params(sig):
    """(type, name) for each parameter of a signature, name None when it is unnamed."""
    m = re.search(r"\(", mask(sig))
    if not m:
        return []
    close = match_paren(mask(sig), m.start())
    inner = sig[m.start() + 1:close]
    out = []
    for part in split_top(inner, mask(inner)):
        part = re.sub(r"=.*$", "", part).strip()
        if not part or part == "void":
            continue
        nm = re.search(r"([A-Za-z_]\w*)\s*$", part)
        if not nm:
            out.append((part, None))
            continue
        name = nm.group(1)
        out.append((part[:nm.start(1)].strip(), name))
    return out


DECL_RE = re.compile(
    r"^\s*(?:const\s+)?((?:[A-Za-z_]\w*(?:::[A-Za-z_]\w*)*)(?:\s*<[^;]*?>)?(?:\s*[\*&]+)?)"
    r"\s+([A-Za-z_]\w*)\s*(?==|;|\{|\()")


BINDING = "structured binding"
BINDING_RE = re.compile(r"\bauto\s*&{0,2}\s*\[([^\[\]]*)\]\s*[:={(]")


def parse_declarations(lines):
    """{name: declared type} for every local these lines introduce, loop variables included.

    The names of a structured binding (`auto& [key, value] : items`) are locals too. The text
    names no type for them, so each is filed as BINDING and its type is the compiler's to give."""
    found = {}
    for raw in lines:
        line = re.sub(r"//.*$", "", raw)
        for m in BINDING_RE.finditer(line):
            for name in m.group(1).split(","):
                if re.fullmatch(r"[A-Za-z_]\w*", name.strip()):
                    found[name.strip()] = BINDING
        for m in re.finditer(r"for\s*\(\s*((?:const\s+)?[A-Za-z_][\w:<>,\s\*&]*?)\s+([A-Za-z_]\w*)\s*[:=]", line):
            found[m.group(2)] = m.group(1).strip()
        m = DECL_RE.match(line)
        if not m:
            continue
        if m.group(1).split("::")[0] in KEYWORDS - {"auto", "const", "int", "float",
                                                    "double", "bool", "char", "unsigned",
                                                    "long", "short", "size_t", "juce", "std"}:
            continue
        kind = m.group(1).strip()
        if re.match(r"^\s*(return|if|for|while|switch|else|case|do)\b", line):
            continue
        prefix = "const " if re.match(r"^\s*const\b", line) else ""
        found[m.group(2)] = prefix + kind
    return found


def bare_type(kind):
    base = re.sub(r"\b(const|volatile)\b", "", kind)
    return re.sub(r"[\s\*&]+", "", base)


def param_form(kind, name, written, facts=None):
    """How a local of that type should be spelled as a parameter of the lifted function.

    `facts` is what the compiler says about the type when libclang could be reached; without it
    the decision falls back to recognising the scalar type names by sight."""
    base = kind.strip()
    if facts is not None:
        base = facts.spelling.strip()
    if base.endswith("* const"):
        if written:
            raise Refusal("%s is const but the range assigns to it" % name)
        return "%s %s" % (base, name)
    if base.endswith("*"):
        if written:
            return "%s& %s" % (base, name)
        return "%s %s" % (base, name)
    if base.startswith("const "):
        if written:
            raise Refusal("%s is const but the range assigns to it" % name)
        if base.endswith("&") or base.endswith("*"):
            return "%s %s" % (base, name)
        if facts is not None and facts.by_value and not written:
            return "%s %s" % (base, name)
        return "%s& %s" % (base, name)
    if base.endswith("&") or base.endswith("*"):
        return "%s %s" % (base, name)
    if facts is not None:
        if not written and facts.by_value:
            return "%s %s" % (base, name)
        return "%s& %s" % (base, name)
    if not written and (base in SCALARS or base.replace("juce::", "") in SCALARS):
        return "%s %s" % (base, name)
    return "%s& %s" % (base, name)


def expression_type(expr, decls):
    """(type or None, expression with redundant outer parentheses removed)."""
    text = expr.strip()
    masked = mask(text)
    while text.startswith("(") and match_paren(masked, 0) == len(masked) - 1:
        text = text[1:-1].strip()
        masked = mask(text)

    depth = 0
    for i, ch in enumerate(masked):
        if ch in "([{":
            depth += 1
            continue
        if ch in ")]}":
            depth -= 1
            continue
        if depth != 0:
            continue
        if masked.startswith("&&", i) or masked.startswith("||", i):
            return "bool", text
        if masked.startswith("==", i) or masked.startswith("!=", i):
            return "bool", text
        if masked.startswith("<=", i) or masked.startswith(">=", i):
            return "bool", text
        if ch in "<>" and masked[i:i + 2] not in ("<<", ">>"):
            neighbours = masked[max(0, i - 1):i] + masked[i + 1:i + 2]
            if neighbours == "  ":
                return "bool", text

    if masked.startswith("!") and not masked.startswith("!="):
        return "bool", text
    if text in ("true", "false"):
        return "bool", text
    if re.fullmatch(r"[A-Za-z_]\w*", text) and text in decls:
        return bare_type(decls[text]), text
    if re.fullmatch(r"\d+", text):
        return "int", text
    if re.fullmatch(r"\d*\.\d+f", text):
        return "float", text
    if re.fullmatch(r"\d*\.\d+", text):
        return "double", text
    return None, text


def enclosing_signature(text, enclosing):
    """(signature text, the const/noexcept a lifted sibling must inherit)."""
    offs = line_offsets(text)
    sig_end = text.index("{", offs[enclosing.start - 1])
    signature = text[offs[enclosing.start - 1]:sig_end]
    sig_masked = mask(signature)
    params_close = match_paren(sig_masked, sig_masked.index("("))
    trailing = signature[params_close + 1:]
    qualifier = ""
    if re.search(r"\bconst\b", trailing):
        qualifier += " const"
    if re.search(r"\bnoexcept\b", trailing):
        qualifier += " noexcept"
    return signature, qualifier
