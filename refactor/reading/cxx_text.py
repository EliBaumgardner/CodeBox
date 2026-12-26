"""Reading C++ as text: blanking what must not match, balancing brackets, naming identifiers."""

import re

from ..workspace import Refusal

KEYWORDS = {
    "if", "else", "for", "while", "do", "switch", "case", "default", "break",
    "continue", "return", "goto", "const", "constexpr", "static", "auto", "new",
    "delete", "sizeof", "true", "false", "nullptr", "this", "int", "float",
    "double", "bool", "char", "void", "unsigned", "signed", "long", "short",
    "struct", "class", "enum", "union", "namespace", "template", "typename",
    "using", "public", "private", "protected", "virtual", "override", "final",
    "noexcept", "try", "catch", "throw", "operator", "explicit", "mutable",
    "size_t", "std", "juce",
}


RAW_STRING = re.compile(r'(?:u8|[uUL])?R"([^\s()\\]*)\(')


EXPORT = re.compile(r"\bexport\b")


def export_offsets(hidden):
    """The offsets that say export and nothing else, in text whose strings and comments are
    hidden: every export keyword, and both braces of a block the keyword opens. With them blanked
    an exported declaration reads as the same declaration in a header does, and the declarations
    in an export block stand at the scope the block stands in."""
    offsets = []
    for found in EXPORT.finditer(hidden):
        offsets.extend(range(found.start(), found.end()))
        opening = found.end()
        while opening < len(hidden) and hidden[opening].isspace():
            opening += 1
        if opening < len(hidden) and hidden[opening] == "{":
            depth = 0
            for at in range(opening, len(hidden)):
                if hidden[at] == "{":
                    depth += 1
                elif hidden[at] == "}":
                    depth -= 1
                    if depth == 0:
                        offsets.extend((opening, at))
                        break
    return offsets


def mask(text):
    """Blank out strings, comments and what says export, preserving length and lines so offsets
    and line numbers stay valid."""
    hidden = hide_literals(text)
    out = list(hidden)
    for at in export_offsets(hidden):
        out[at] = " "
    return "".join(out)


def parseable(source):
    """A file's bytes as the syntax-tree parser is given them: what says export blanked, strings
    and comments kept, every byte where it was. The parser's grammar predates modules: it reads an
    exported class as an error and the declarations inside it as calls."""
    out = bytearray(source)
    for at in export_offsets(hide_literals(source.decode("latin-1"))):
        out[at] = 32
    return bytes(out)


def hide_literals(text):
    """Blank out strings and comments, preserving length and lines."""
    out = list(text)
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        raw = RAW_STRING.match(text, i)
        if raw and not (i > 0 and (text[i - 1].isalnum() or text[i - 1] == "_")):
            j = text.find(")" + raw.group(1) + '"', raw.end())
            j = n if j < 0 else j
            for k in range(raw.end(), j):
                if text[k] != "\n":
                    out[k] = " "
            i = j + len(raw.group(1)) + 2
            continue
        if c in '"\'':
            j = i + 1
            while j < n:
                if text[j] == "\\":
                    j += 2
                    continue
                if text[j] == c:
                    break
                j += 1
            for k in range(i + 1, min(j, n)):
                if text[k] != "\n":
                    out[k] = " "
            i = j + 1
            continue
        if c == "/" and i + 1 < n and text[i + 1] == "/":
            j = text.find("\n", i)
            if j < 0:
                j = n
            for k in range(i, j):
                out[k] = " "
            i = j
            continue
        if c == "/" and i + 1 < n and text[i + 1] == "*":
            j = text.find("*/", i + 2)
            j = n if j < 0 else j + 2
            for k in range(i, j):
                if text[k] != "\n":
                    out[k] = " "
            i = j
            continue
        i += 1
    return "".join(out)


def line_offsets(text):
    """Byte offset of the start of every line, with a sentinel one past the last."""
    offs, pos = [0], 0
    for ln in text.split("\n"):
        pos += len(ln) + 1
        offs.append(pos)
    return offs


def line_at(offs, pos):
    """The 1-based line an offset falls on."""
    for i, start in enumerate(offs):
        if start > pos:
            return i
    return len(offs)


def match_brace(masked, start):
    depth = 0
    for i in range(start, len(masked)):
        if masked[i] == "{":
            depth += 1
        elif masked[i] == "}":
            depth -= 1
            if depth == 0:
                return i
    raise Refusal("unbalanced braces")


def match_paren(masked, start):
    depth = 0
    for i in range(start, len(masked)):
        if masked[i] == "(":
            depth += 1
        elif masked[i] == ")":
            depth -= 1
            if depth == 0:
                return i
    raise Refusal("unbalanced parentheses")


def split_top(text, masked):
    """Split on commas that sit outside every bracket pair."""
    parts, depth, last = [], 0, 0
    for i, c in enumerate(masked):
        if c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
        elif c == "," and depth == 0:
            parts.append(text[last:i].strip())
            last = i + 1
    tail = text[last:].strip()
    if tail:
        parts.append(tail)
    return parts


def identifiers(code):
    """Every non-keyword name the code reads in its own right, member access excluded."""
    seen = []
    for m in re.finditer(r"\b[A-Za-z_]\w*\b", code):
        word = m.group(0)
        start = m.start()
        if start > 0 and code[start - 1] in ".>:":
            continue
        if word in KEYWORDS or word in seen:
            continue
        seen.append(word)
    return seen


def replace_identifiers(code, mapping):
    """Rewrite whole-word names by the mapping, skipping strings, comments and member access."""
    if not mapping:
        return code
    masked = mask(code)
    pattern = re.compile(r"\b(" + "|".join(re.escape(k) for k in mapping) + r")\b")
    out, pos = [], 0
    for m in pattern.finditer(masked):
        if masked[m.start():m.end()] != code[m.start():m.end()]:
            continue
        if m.start() > 0 and code[m.start() - 1] in ".>:":
            continue
        out.append(code[pos:m.start()])
        out.append(mapping[m.group(1)])
        pos = m.end()
    out.append(code[pos:])
    return "".join(out)


def simple_arg(arg):
    return bool(re.fullmatch(r"[A-Za-z_]\w*|\d+|\d*\.\d+f?|true|false|nullptr", arg.strip()))


def mutated(body, name):
    """True when the body assigns to the name, steps it, or takes its address."""
    masked = mask(body)
    if re.search(r"(?:\+\+|--|&)\s*" + re.escape(name) + r"\b", masked):
        return True
    return bool(re.search(r"\b" + re.escape(name) + r"\s*(?:\+\+|--|[-+*/%|&^]?=(?!=))", masked))


def strip_outer_parens(snippet):
    """Drop parentheses that wrap the whole snippet and group nothing else."""
    core = snippet.strip()
    while core.startswith("(") and core.endswith(")"):
        masked = mask(core)
        depth, wraps = 0, True
        for i, ch in enumerate(masked):
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
                if depth == 0 and i < len(masked) - 1:
                    wraps = False
                    break
        if not wraps:
            break
        core = core[1:-1].strip()
    return core
