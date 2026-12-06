"""Terminal colors, text styling, syntax highlighting, and interactive selection for refactoring tools."""

import os
import re
import sys

# ANSI escape codes
RESET = "\033[0m"
BOLD = "\033[1m"
DIM = "\033[2m"
ITALIC = "\033[3m"
UNDERLINE = "\033[4m"

# Standard foreground colors
BLACK = "\033[30m"
RED = "\033[31m"
GREEN = "\033[32m"
YELLOW = "\033[33m"
BLUE = "\033[34m"
MAGENTA = "\033[35m"
CYAN = "\033[36m"
WHITE = "\033[37m"

# Bright foreground colors
GRAY = "\033[90m"
BRIGHT_RED = "\033[91m"
BRIGHT_GREEN = "\033[92m"
BRIGHT_YELLOW = "\033[93m"
BRIGHT_BLUE = "\033[94m"
BRIGHT_MAGENTA = "\033[95m"
BRIGHT_CYAN = "\033[96m"
BRIGHT_WHITE = "\033[97m"

# Background colors
BG_BLACK = "\033[40m"
BG_BLUE = "\033[44m"
BG_MAGENTA = "\033[45m"
BG_CYAN = "\033[46m"
BG_GRAY = "\033[100m"

# Color mode state
_COLOR_MODE = "auto"

ANSI_REGEX = re.compile(r"\x1B\[[0-?]*[ -/]*[@-~]")


def set_color_mode(mode):
    """Set color mode: 'auto', 'always', or 'never'."""
    global _COLOR_MODE
    _COLOR_MODE = mode.lower() if mode else "auto"


def is_color_enabled():
    """Determine whether color output is active based on mode and environment."""
    if _COLOR_MODE == "never":
        return False
    if _COLOR_MODE == "always":
        return True
    if "NO_COLOR" in os.environ:
        return False
    if os.environ.get("TERM") == "dumb":
        return False
    return sys.stdout.isatty()


def visible_len(text):
    """Return the length of the string without ANSI escape sequences."""
    return len(ANSI_REGEX.sub("", text))


def pad_right(text, width):
    """Right-pad text to width based on its visible character length."""
    vis = visible_len(text)
    if vis < width:
        return text + (" " * (width - vis))
    return text


def pad_left(text, width):
    """Left-pad text to width based on its visible character length."""
    vis = visible_len(text)
    if vis < width:
        return (" " * (width - vis)) + text
    return text


def style(text, *codes):
    """Wrap text in ANSI codes if colors are enabled, else return plain text."""
    if not text or not is_color_enabled():
        return str(text)
    prefix = "".join(codes)
    return "%s%s%s" % (prefix, text, RESET)


def bold(text):
    return style(text, BOLD)


def dim(text):
    return style(text, DIM)


def italic(text):
    return style(text, ITALIC)


def underline(text):
    return style(text, UNDERLINE)


def red(text):
    return style(text, BRIGHT_RED)


def green(text):
    return style(text, BRIGHT_GREEN)


def yellow(text):
    return style(text, BRIGHT_YELLOW)


def blue(text):
    return style(text, BRIGHT_BLUE)


def magenta(text):
    return style(text, BRIGHT_MAGENTA)


def cyan(text):
    return style(text, BRIGHT_CYAN)


def gray(text):
    return style(text, GRAY)


def white(text):
    return style(text, BRIGHT_WHITE)


def entry_badge(index):
    """Format an entry number badge like [ 1 ] in bold bright cyan."""
    return style("[%d]" % index, BOLD, BRIGHT_CYAN)


def location_link(rel, start_line, end_line=None):
    """Format file location with path in cyan and line numbers in yellow."""
    if not is_color_enabled():
        if end_line is not None and end_line != start_line:
            return "%s:%d-%d" % (rel, start_line, end_line)
        return "%s:%d" % (rel, start_line)

    path_styled = style(rel, BRIGHT_CYAN)
    if end_line is not None and end_line != start_line:
        lines_styled = style("%d-%d" % (start_line, end_line), BRIGHT_YELLOW)
    else:
        lines_styled = style("%d" % start_line, BRIGHT_YELLOW)
    return "%s:%s" % (path_styled, lines_styled)


# C++ Syntax Highlighting Tokens
CXX_KEYWORDS = {
    "if", "else", "while", "for", "do", "switch", "case", "default",
    "break", "continue", "return", "goto", "try", "catch", "throw",
    "new", "delete", "sizeof", "static_cast", "dynamic_cast", "const_cast",
    "reinterpret_cast", "typeid", "decltype", "noexcept", "concept", "requires",
}

CXX_QUALIFIERS = {
    "const", "constexpr", "consteval", "constinit", "volatile", "mutable",
    "static", "extern", "inline", "virtual", "explicit", "friend",
    "override", "final", "public", "private", "protected", "class",
    "struct", "union", "enum", "namespace", "using", "template", "typename",
}

CXX_BUILTIN_TYPES = {
    "void", "bool", "char", "short", "int", "long", "float", "double",
    "signed", "unsigned", "auto", "size_t", "uint8_t", "uint16_t",
    "uint32_t", "uint64_t", "int8_t", "int16_t", "int32_t", "int64_t",
    "string", "vector", "map", "unordered_map", "set", "unordered_set",
    "shared_ptr", "unique_ptr", "span", "optional", "pair", "tuple",
}

CXX_TOKEN_RE = re.compile(
    r"(?P<comment>//[^\n]*|/\*.*?\*/)"
    r"|(?P<string>\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*')"
    r"|(?P<preproc>^\s*#\s*\w+)"
    r"|(?P<number>\b(?:0x[0-9a-fA-F]+|\d+(?:\.\d+)?(?:[eE][+-]?\d+)?[fFulL]*)\b)"
    r"|(?P<ident>[A-Za-z_]\w*)"
    r"|(?P<other>[^\s\w]+|\s+)"
)


def highlight_cxx(line):
    """Syntax highlight a single line of C++ code."""
    if not is_color_enabled():
        return line

    out = []
    for match in CXX_TOKEN_RE.finditer(line):
        token = match.group(0)
        kind = match.lastgroup

        if kind == "comment":
            out.append(gray(token))
        elif kind == "string":
            out.append(green(token))
        elif kind == "preproc":
            out.append(magenta(token))
        elif kind == "number":
            out.append(magenta(token))
        elif kind == "ident":
            if token in CXX_KEYWORDS:
                out.append(bold(blue(token)))
            elif token in CXX_QUALIFIERS:
                out.append(blue(token))
            elif token in CXX_BUILTIN_TYPES:
                out.append(yellow(token))
            elif token.startswith(("juce::", "std::", "RT")) or token.endswith(("_t", "Node", "State", "Tree", "Buffer")):
                out.append(yellow(token))
            else:
                out.append(token)
        else:
            out.append(token)

    return "".join(out)


def prompt_selection(total_count, item_noun="entry", default_all=False):
    """Interactive CLI prompt to select an entry by number, [a]ll, or [q]uit.
    
    Returns:
        int: 1-based index if a valid entry was chosen
        'all': if all entries should be expanded
        None: if user chose to quit / exit
    """
    if total_count <= 0:
        return None

    while True:
        try:
            prompt_str = "  Select %s [%s1-%d%s], [%sa%s]ll, or [%sq%s]uit: " % (
                item_noun,
                BOLD, total_count, RESET if is_color_enabled() else "",
                BOLD, RESET if is_color_enabled() else "",
                BOLD, RESET if is_color_enabled() else "",
            )
            raw = input(prompt_str).strip().lower()
        except (EOFError, KeyboardInterrupt):
            print("")
            return None

        if not raw:
            return "all" if default_all else None
        if raw in ("q", "quit", "exit"):
            return None
        if raw in ("a", "all", "*"):
            return "all"
        if raw.isdigit():
            idx = int(raw)
            if 1 <= idx <= total_count:
                return idx
            print("  %sPlease enter a number between 1 and %d.%s"
                  % (RED if is_color_enabled() else "", total_count, RESET if is_color_enabled() else ""))
        else:
            print("  %sInvalid choice '%s' - enter a number 1-%d, 'a', or 'q'.%s"
                  % (RED if is_color_enabled() else "", raw, total_count, RESET if is_color_enabled() else ""))
