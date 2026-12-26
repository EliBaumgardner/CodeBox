"""Pure C++ statement, block, lambda, type-family, and data-dependency parsing without side effects.

Shared by both refactor.reporting (grouping, units) and refactor.editing (grouping_fix) so neither
layer needs to import the other."""

import re

from .cxx_text import KEYWORDS, line_at, mask, match_brace

CONTROL_WORDS = ("if", "else", "for", "while", "switch", "do", "try", "catch")
JUMP_WORDS = ("return", "break", "continue", "throw", "goto", "co_return")
BLOCK_WORDS = ("if", "else", "for", "while", "do", "try", "catch")
MEMBERS = ("*members",)
BUILTIN_TYPES = ("auto", "bool", "char", "short", "int", "long", "float", "double", "unsigned", "signed", "size_t", "void", "wchar_t")

DECLARATION = re.compile(
    r"^(?:(?:const|static|inline|constexpr|thread_local|unsigned|signed)\s+)*"
    r"(?:auto|[A-Za-z_][\w:]*(?:\s*<[^;=]*>)?(?:::[A-Za-z_]\w*)*)"
    r"(?:\s+const)?(?:(?:\s*[*&]+\s*(?:const\b\s*)?)+|\s+(?:const\s+)?)"
    r"(?:[A-Za-z_]\w*|\[[^\]]*\])\s*(?:=|\{|\(|;|\[|$)")
ASSIGNMENT = re.compile(r"(?<![=!<>+\-*/%&|^])(?:[+\-*/%&|^]|<<|>>)?=(?!=)")
ACCESS_CHAIN = re.compile(r"(?<![\w.>:])((?:this\s*->\s*)?[A-Za-z_]\w*(?:\s*(?:\.|->)\s*[A-Za-z_]\w*)*)(\s*\()?(\s*::)?")
INCREMENT = re.compile(r"^(?:\+\+|--)\s*[\w.\->\[\]]+$|^[\w.\->\[\]]+\s*(?:\+\+|--)$")


def opens_lambda(masked, brace):
    """Whether the brace at this offset opens a lambda body: what stands before it, less any
    trailing return type, specifiers, attributes such as [[clang::nonblocking]] and parameter
    list, ends in a capture list's ]."""
    before = masked[:brace].rstrip()
    before = re.sub(r"->\s*[\w:<>&*,\s]+$", "", before).rstrip()
    before = re.sub(r"(?:(?:\b(?:mutable|noexcept|constexpr)\b|\[\[[^\[\]]*\]\])\s*)+$", "", before).rstrip()
    if before.endswith(")"):
        depth = 0
        for i in range(len(before) - 1, -1, -1):
            if before[i] == ")":
                depth += 1
            elif before[i] == "(":
                depth -= 1
                if depth == 0:
                    before = before[:i].rstrip()
                    break
    if re.search(r"\boperator\s*\[\s*\]$", before):
        return False
    return before.endswith("]")


class Statement:
    """One statement directly inside a block: its lines, the code, and what it does."""

    def __init__(self, first, last, code, masked):
        self.first = first
        self.last = last
        self.code = code
        self.flat = " ".join(masked.split())
        self.kind, self.receiver, self.operation = classify(self.flat)
        self.paths, self.writes = data_paths(self.flat)
        self.family = ""
        if self.kind == "declaration":
            self.family = type_family(self.flat)
        if self.kind == "declaration" and self.operation:
            self.writes.add((self.operation,))

    def multi_line(self):
        return self.last > self.first

    def series_key(self):
        """What a run of this operation shares: declarations of one type family, assignments to one
        object, calls of one name, calls on one object. Control statements and jumps form no series."""
        if self.kind == "declaration":
            return {("declaration", self.family)}
        if self.kind == "assignment":
            keys = {("assignment", "")}
            if self.receiver:
                keys.add(("object", self.receiver))
            return keys
        if self.kind == "call":
            keys = {("call", self.operation)}
            if self.receiver:
                keys.add(("object", self.receiver))
            return keys
        return set()


def without_templates(text):
    """The text with every template argument list blanked, so a ( inside std::function<void()> does
    not read as a call."""
    out = []
    depth = 0
    for c in text:
        if c == "<":
            depth += 1
            out.append(" ")
        elif c == ">" and depth > 0:
            depth -= 1
            out.append(" ")
        elif depth > 0:
            out.append(" ")
        else:
            out.append(c)
    return "".join(out)


def type_family(flat):
    """The type family a declaration belongs to: every reference, every pointer, one template whatever
    its arguments, or one plain type as spelled - static, constexpr and a const outside the template
    arguments each making a family of their own, so const int and int never share a group."""
    shallow = top_level(without_templates(flat))
    name = re.search(r"([A-Za-z_]\w*|\[[^\]]*\])\s*(?:=|\{|\(|;|\[|$)", shallow)
    if not name:
        return ""
    words = flat[:name.start()].split()
    storage = [word for word in words if word in ("static", "constexpr", "thread_local")]
    if re.search(r"\bconst\b", shallow[:name.start()]):
        storage.append("const")
    base = " ".join(word for word in words if word not in ("static", "constexpr", "thread_local", "const", "inline", "mutable"))
    base = re.sub(r"\s*([*&<>,:])\s*", r"\1", base)
    if base.endswith("&"):
        base = "reference"
    elif base.endswith("*"):
        base = "pointer"
    elif "<" in base:
        base = base[:base.index("<")] + "<>"
    return " ".join(storage + [base])


def top_level(flat):
    """The statement with everything inside brackets blanked, so only its own operators show."""
    out = []
    depth = 0
    for c in flat:
        if c in "([{":
            depth += 1
            out.append(" ")
        elif c in ")]}":
            depth -= 1
            out.append(" ")
        elif depth > 0:
            out.append(" ")
        else:
            out.append(c)
    return "".join(out)


def without_lambdas(flat):
    """The statement with every lambda blanked from its capture list to its closing brace, since a
    lambda's body runs when it is called, not where it is written."""
    out = list(flat)
    i = 0
    while i < len(flat):
        if flat[i] == "{" and opens_lambda(flat, i):
            close = match_brace(flat, i)
            capture = flat.rfind("[", 0, i)
            for k in range(max(capture, 0), close + 1):
                out[k] = " "
            i = close + 1
            continue
        i += 1
    return "".join(out)


def data_paths(flat):
    """(named, written): the variables and member paths a statement names, and those it may change."""
    named = set()
    written = set()
    flat = without_lambdas(flat)
    for hit in ACCESS_CHAIN.finditer(flat):
        if hit.group(3):
            continue
        chain = re.sub(r"^this\s*->\s*", "", hit.group(1))
        parts = [part.strip() for part in re.split(r"\.|->", chain)]
        if hit.group(2):
            if len(parts) == 1 and parts[0] not in KEYWORDS and not parts[0][:1].isupper():
                written.add(MEMBERS)
            parts = parts[:-1]
            if parts:
                written.add(tuple(parts))
        if not parts or parts[0] in KEYWORDS or parts[0] in CONTROL_WORDS or parts[0][:1].isupper():
            continue
        named.add(tuple(parts))
        after = flat[hit.end():]
        before = flat[:hit.start()].rstrip()
        if re.match(r"\s*(?:\[[^\]]*\]\s*)*(?:(?:[+\-*/%&|^]|<<|>>)?=(?!=)|\+\+|--)", after) or before.endswith(("++", "--")):
            written.add(tuple(parts))
    written = {path for path in written if path == MEMBERS or not (path[0] in KEYWORDS or path[0][:1].isupper())}
    return named, written


def overlap(paths, others, locals_):
    """The paths of one statement that another names too, or that sit inside or around one it names."""
    shared = set()
    for path in paths:
        for other in others:
            if path == MEMBERS or other == MEMBERS:
                named = other if path == MEMBERS else path
                if named != MEMBERS and named[0] not in locals_:
                    shared.add(".".join(named))
                continue
            depth = min(len(path), len(other))
            if path[:depth] == other[:depth]:
                shared.add(".".join(path[:depth]))
    return shared


def dependency(statement, others, relation, locals_):
    """In words, whether moving the statement across the others could change behaviour."""
    for other in others:
        shared = overlap(statement.writes, other.paths, locals_) | overlap(statement.paths, other.writes, locals_)
        if shared:
            return "yes - line %d, %s, writes or reads %s, which the other side changes" % (other.first, relation, ", ".join(sorted(shared)))
    return "no - neither it nor the statements %s change anything the other names" % relation


def first_call_paren(flat):
    """The offset of the first ( that opens at bracket depth zero, or -1 when there is none."""
    depth = 0
    for i, c in enumerate(flat):
        if c == "(" and depth == 0:
            return i
        if c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
    return -1


def object_of(target):
    """The object a member access acts on: everything before its last . or ->, or "" for a bare name."""
    target = target.strip().lstrip("*&").strip()
    cut = max(target.rfind("."), target.rfind("->"))
    if cut < 0:
        return ""
    return target[:cut].strip()


def classify(flat):
    """(kind, receiver, operation) of one statement's flattened, masked code."""
    words = re.match(r"[A-Za-z_]\w*", flat)
    first = words.group(0) if words else ""
    if first in CONTROL_WORDS:
        return "control", "", first
    if first in JUMP_WORDS:
        return "jump", "", first
    if first in ("case", "default"):
        return "label", "", first
    shallow = top_level(flat)
    if DECLARATION.match(flat) and not flat.startswith(("delete ", "new ")):
        name = re.search(r"([A-Za-z_]\w*|\[[^\]]*\])\s*(?:=|\{|\(|;|\[|$)", shallow)
        declared = name.group(1) if name else ""
        return "declaration", "", declared
    assigned = ASSIGNMENT.search(shallow)
    if assigned:
        target = flat[:assigned.start()].strip()
        return "assignment", object_of(target), target
    if INCREMENT.match(flat.rstrip(";").strip()):
        target = flat.rstrip(";").strip().strip("+-").strip()
        return "assignment", object_of(target), target
    opened = first_call_paren(flat)
    if opened >= 0:
        callee = flat[:opened].strip()
        operation = re.split(r"\.|->|::", callee)[-1].strip()
        return "call", object_of(callee), operation
    return "other", "", ""


def statement_end(masked, start, stop):
    """Where the statement starting at `start` ends."""
    i = start
    paren = 0
    head = masked[start:stop].lstrip()
    while i < stop:
        c = masked[i]
        if c in "([":
            paren += 1
        elif c in ")]":
            paren -= 1
        elif c == ";" and paren == 0:
            return i + 1
        elif c == "{" and paren == 0:
            close = match_brace(masked, i)
            before = masked[start:i].strip()
            word = re.match(r"[A-Za-z_]\w*", head)
            leading = word.group(0) if word else ""
            if leading in BLOCK_WORDS or leading == "switch" or before == "":
                after = masked[close + 1:stop].lstrip()
                follows = re.match(r"[A-Za-z_]\w*", after)
                if follows and follows.group(0) in ("else", "catch"):
                    i = close + 1
                    continue
                if leading == "do" and follows and follows.group(0) == "while":
                    i = close + 1
                    continue
                return close + 1
            i = close + 1
            continue
        i += 1
    return stop


def block_statements(text, masked, offs, open_brace, close_brace):
    """The statements directly inside one block, in order."""
    found = []
    i = open_brace + 1
    while i < close_brace:
        if masked[i].isspace():
            i += 1
            continue
        end = statement_end(masked, i, close_brace)
        first = line_at(offs, i)
        last = line_at(offs, end - 1)
        found.append(Statement(first, last, text[i:end], masked[i:end]))
        i = end
    return found


def statement_blocks(masked, open_brace, close_brace):
    """Every brace pair inside a function body that holds statements."""
    found = [(open_brace, close_brace)]
    i = open_brace + 1
    while i < close_brace:
        if masked[i] != "{":
            i += 1
            continue
        close = match_brace(masked, i)
        before = masked[open_brace + 1:i].rstrip()
        tail = re.search(r"(?:\b(else|do|try)|\))\s*$", before)
        holds_statements = opens_lambda(masked, i) or before.endswith((";", "{", "}"))
        if tail:
            if tail.group(1):
                holds_statements = True
            else:
                header = before[:tail.end()]
                depth = 0
                for j in range(len(header) - 1, -1, -1):
                    if header[j] == ")":
                        depth += 1
                    elif header[j] == "(":
                        depth -= 1
                        if depth == 0:
                            word = re.search(r"([A-Za-z_]\w*)\s*$", header[:j])
                            if word and word.group(1) in ("if", "for", "while", "catch"):
                                holds_statements = True
                            break
        if holds_statements:
            found.append((i, close))
        i += 1
    return found


def body_brace(masked, offs, func):
    """The brace that opens a function's body."""
    i = offs[func.start - 1]
    stop = offs[func.end]
    while i < stop:
        if masked[i] == "{":
            close = match_brace(masked, i)
            if line_at(offs, close) == func.end:
                return i, close
            i = close + 1
            continue
        i += 1
    return None


def parameter_names(func):
    """The names a function's parameters take, read from its signature."""
    masked = mask(func.signature)
    opened = masked.find("(")
    if opened < 0:
        return set()
    depth = 0
    for i in range(opened, len(masked)):
        if masked[i] == "(":
            depth += 1
        elif masked[i] == ")":
            depth -= 1
            if depth == 0:
                inside = masked[opened + 1:i]
                return set(re.findall(r"([A-Za-z_]\w*)\s*(?:=[^,]*)?(?:,|$)", inside))
    return set()
