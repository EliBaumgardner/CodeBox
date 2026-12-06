"""Automatically applying constexpr to constants, functions, constructors, and operators."""

import os
import re
import subprocess
import sys

from ..workspace import BUILD_DIR, ROOT, Refusal, build_targets, read, write
from ..reading.cxx_text import mask, line_offsets, line_at, match_brace, match_paren


class Candidate:
    def __init__(self, start, end, original, replacement, description, line):
        self.start = start
        self.end = end
        self.original = original
        self.replacement = replacement
        self.description = description
        self.line = line


def find_class_spans(masked):
    """Find (start, end, class_name) for each class/struct in the masked text."""
    spans = []
    pattern = re.compile(r"\b(class|struct)\s+([A-Za-z_]\w*)\b[^{;]*\{")
    for m in pattern.finditer(masked):
        brace_pos = m.end() - 1
        try:
            close_pos = match_brace(masked, brace_pos)
            spans.append((brace_pos, close_pos, m.group(2)))
        except Refusal:
            pass
    return spans


def find_function_spans(masked):
    """Find (start, end) for all { ... } blocks that belong to function/method bodies."""
    spans = []
    pattern = re.compile(r"\)\s*(?:const\s*)?(?:noexcept(?:\([^)]*\))?\s*)?(?:->\s*[^{]+\s*)?\{")
    for m in pattern.finditer(masked):
        brace_pos = m.end() - 1
        try:
            close_pos = match_brace(masked, brace_pos)
            spans.append((brace_pos, close_pos))
        except Refusal:
            pass
    return spans


def is_constant_expression(expr):
    """True if expr is a compile-time constant expression (literals, operators, enums, sizeof)."""
    expr = expr.strip()
    if not expr:
        return False

    cleaned = re.sub(r"//.*$", "", expr)
    cleaned = re.sub(r"/\*.*?\*/", "", cleaned)
    cleaned = re.sub(r"\bsizeof\s*\([^)]*\)", "0", cleaned)
    cleaned = re.sub(r"\balignof\s*\([^)]*\)", "0", cleaned)
    cleaned = re.sub(r"\bstatic_cast\s*<[^>]+>\s*", "", cleaned)

    # Reject non-constexpr keywords and operators
    if re.search(r"\b(new|delete|this|throw|dynamic_cast|reinterpret_cast)\b", cleaned):
        return False

    # Check if remaining tokens only consist of literals, operators, enums, and braces
    # Remove strings and chars
    cleaned = re.sub(r'"(?:\\.|[^"\\])*"', '""', cleaned)
    cleaned = re.sub(r"'(?:\\.|[^'\\])*'", "''", cleaned)

    tokens = re.findall(r"[A-Za-z_]\w*(?:::[A-Za-z_]\w*)*|\d+\.?\w*|\S", cleaned)
    allowed_keywords = {"true", "false", "nullptr"}
    for tok in tokens:
        if tok in allowed_keywords:
            continue
        if re.fullmatch(r"\d+\.?\w*|0x[0-9a-fA-F]+|0b[01]+", tok):
            continue
        if tok in {
            "+", "-", "*", "/", "%", "==", "!=", "<", ">", "<=", ">=",
            "&&", "||", "!", "~", "&", "|", "^", "<<", ">>",
            "(", ")", "{", "}", "[", "]", ",", ":", ";", "=", "?"
        }:
            continue
        if "::" in tok:
            # Enum or class static constant like NodeStateSlot::Count or NodeStateTable::maxRows
            continue
        # Unqualified identifier that is not an allowed keyword/literal
        # If it's a known constant name (like maxRows, keyCapacity, emptyKey, slotCount, maxNodeIds, defaultStepBudget)
        if re.match(r"^[A-Z][A-Z0-9_]*$|^k[A-Z]\w*|^(?:max|min|default)[A-Z]\w*", tok):
            continue
        return False
    return True


def scan_variables(text, masked, offs, class_spans, func_spans):
    """Find const variables that can become constexpr."""
    candidates = []

    # 1. static const or inline const
    static_inline_pattern = re.compile(
        r"^[ \t]*(static|inline)\s+const\s+([A-Za-z_][\w:]*(?:\s*<[^>]*>)?)\s*(\*+)?\s*([A-Za-z_]\w*)\s*(\[[^\]]*\])?\s*(?:=\s*([^;]+)|\{([^}]+)\});",
        re.MULTILINE
    )
    for m in static_inline_pattern.finditer(masked):
        start = m.start()
        full_line = text[start:m.end()]
        if "constexpr" in full_line or "&" in full_line.split("=")[0]:
            continue
        kw = m.group(1) # static or inline
        ty = m.group(2)
        ptr = m.group(3)
        nm = m.group(4)
        arr = m.group(5) or ""
        val = m.group(6) if m.group(6) is not None else m.group(7)

        if not is_constant_expression(val):
            continue

        line_num = line_at(offs, start)
        orig_match = text[start:m.end()]

        # Generate replacement
        lead_ws = orig_match[:len(orig_match) - len(orig_match.lstrip())]
        tail_semi = orig_match[orig_match.rfind(";"):].strip()
        val_part = orig_match[orig_match.find("=") if "=" in orig_match else orig_match.find("{"):]

        if ptr:
            new_decl = f"{lead_ws}{kw} constexpr const {ty}{ptr} {nm}{arr} {val_part}"
        else:
            new_decl = f"{lead_ws}{kw} constexpr {ty} {nm}{arr} {val_part}"

        candidates.append(Candidate(start, m.end(), orig_match, new_decl,
                                    f"make variable '{nm}' constexpr", line_num))

    # 2. File-scope, namespace-scope, or local const variables
    const_pattern = re.compile(
        r"^[ \t]*const\s+([A-Za-z_][\w:]*(?:\s*<[^>]*>)?)\s*(\*+)?\s*([A-Za-z_]\w*)\s*(\[[^\]]*\])?\s*(?:=\s*([^;]+)|\{([^}]+)\});",
        re.MULTILINE
    )
    for m in const_pattern.finditer(masked):
        start = m.start()
        full_line = text[start:m.end()]
        if "constexpr" in full_line or "&" in full_line.split("=")[0]:
            continue

        # Check if inside class definition (not inside a method body)
        in_class = any(b_start < start < b_end for b_start, b_end, _ in class_spans)
        in_func = any(f_start < start < f_end for f_start, f_end in func_spans)

        # In C++, non-static class data members cannot be constexpr
        if in_class and not in_func:
            continue

        ty = m.group(1)
        ptr = m.group(2)
        nm = m.group(3)
        arr = m.group(4) or ""
        val = m.group(5) if m.group(5) is not None else m.group(6)

        if not is_constant_expression(val):
            continue

        line_num = line_at(offs, start)
        orig_match = text[start:m.end()]

        lead_ws = orig_match[:len(orig_match) - len(orig_match.lstrip())]
        val_part = orig_match[orig_match.find("=") if "=" in orig_match else orig_match.find("{"):]

        if ptr:
            new_decl = f"{lead_ws}constexpr const {ty}{ptr} {nm}{arr} {val_part}"
        else:
            new_decl = f"{lead_ws}constexpr {ty} {nm}{arr} {val_part}"

        candidates.append(Candidate(start, m.end(), orig_match, new_decl,
                                    f"make variable '{nm}' constexpr", line_num))

    return candidates


def scan_constructors(text, masked, offs, class_spans):
    """Find defaulted or member-init constructors that can become constexpr."""
    candidates = []

    # 1. Defaulted constructor: ClassName() = default;
    default_ctor = re.compile(
        r"^[ \t]*(?:inline\s+)?([A-Za-z_]\w*)\s*\(\s*\)\s*=\s*default\s*;",
        re.MULTILINE
    )
    for m in default_ctor.finditer(masked):
        start = m.start()
        name = m.group(1)
        line_num = line_at(offs, start)
        orig_match = text[start:m.end()]

        if "constexpr" in orig_match or "virtual" in orig_match:
            continue

        # Must belong to enclosing class
        enclosing = [cname for b_start, b_end, cname in class_spans if b_start < start < b_end]
        if not enclosing or enclosing[-1] != name:
            continue

        lead_ws = orig_match[:len(orig_match) - len(orig_match.lstrip())]
        rest = orig_match.lstrip()
        new_text = f"{lead_ws}constexpr {rest}"
        candidates.append(Candidate(start, m.end(), orig_match, new_text,
                                    f"make constructor '{name}() = default' constexpr", line_num))

    # 2. Member-initializer constructor with empty body: ClassName(...) : m(...) {}
    member_init_ctor = re.compile(
        r"^[ \t]*(?:inline\s+)?([A-Za-z_]\w*)\s*\(([^)]*)\)\s*:\s*([^{;]+)\{\s*\}",
        re.MULTILINE
    )
    for m in member_init_ctor.finditer(masked):
        start = m.start()
        name = m.group(1)
        params = m.group(2)
        inits = m.group(3)
        line_num = line_at(offs, start)
        orig_match = text[start:m.end()]

        if "constexpr" in orig_match or "virtual" in orig_match:
            continue

        enclosing = [cname for b_start, b_end, cname in class_spans if b_start < start < b_end]
        if not enclosing or enclosing[-1] != name:
            continue

        lead_ws = orig_match[:len(orig_match) - len(orig_match.lstrip())]
        rest = orig_match.lstrip()
        new_text = f"{lead_ws}constexpr {rest}"
        candidates.append(Candidate(start, m.end(), orig_match, new_text,
                                    f"make constructor '{name}(...)' constexpr", line_num))

    return candidates


def scan_operators(text, masked, offs):
    """Find comparison operators that can become constexpr."""
    candidates = []
    op_pattern = re.compile(
        r"^[ \t]*(?:inline\s+)?bool\s+(operator(?:==|!=|<|>|<=|>=))\s*\(([^)]*)\)\s*const\s*(?:noexcept)?\s*\{",
        re.MULTILINE
    )
    for m in op_pattern.finditer(masked):
        start = m.start()
        op_name = m.group(1)
        brace_pos = m.end() - 1
        line_num = line_at(offs, start)

        try:
            close_pos = match_brace(masked, brace_pos)
        except Refusal:
            continue

        header = text[start:brace_pos]
        if "constexpr" in header or "virtual" in header:
            continue

        lead_ws = header[:len(header) - len(header.lstrip())]
        rest = header.lstrip()
        new_header = f"{lead_ws}constexpr {rest}"

        candidates.append(Candidate(start, brace_pos, header, new_header,
                                    f"make operator '{op_name}' constexpr", line_num))
    return candidates


def scan_functions(text, masked, offs, class_spans):
    """Find getters, accessors, and static helper functions that can become constexpr."""
    candidates = []

    # 1. Inline const getters with single return statement:
    # [inline] <ReturnType> <name>() const [noexcept] { return <expr>; }
    getter_pattern = re.compile(
        r"^[ \t]*(?:inline\s+)?([A-Za-z_][\w:]*(?:\s*<[^>]*>)?)\s+([A-Za-z_]\w*)\s*\(\s*\)\s*const\s*(noexcept)?\s*\{\s*return\s+([^;]+);\s*\}",
        re.MULTILINE
    )
    for m in getter_pattern.finditer(masked):
        start = m.start()
        ret_type = m.group(1)
        name = m.group(2)
        expr = m.group(4)
        orig_match = text[start:m.end()]
        line_num = line_at(offs, start)

        if "constexpr" in orig_match or "virtual" in orig_match or "override" in orig_match:
            continue

        # Skip JUCE GUI / Component methods
        if any(bad in ret_type for bad in ("Component", "Graphics", "Colour", "Path", "Image")):
            continue
        if any(bad in expr for bad in ("repaint", "setBounds", "setVisible", "findColour")):
            continue

        lead_ws = orig_match[:len(orig_match) - len(orig_match.lstrip())]
        rest = orig_match.lstrip()
        new_decl = f"{lead_ws}constexpr {rest}"
        candidates.append(Candidate(start, m.end(), orig_match, new_decl,
                                    f"make method '{name}()' constexpr", line_num))

    # 2. Static helper functions defined inline in class or header:
    # static <ReturnType> <name>(<args>) [noexcept] { return <expr>; }
    static_func_pattern = re.compile(
        r"^[ \t]*static\s+([A-Za-z_][\w:]*(?:\s*<[^>]*>)?)\s+([A-Za-z_]\w*)\s*\(([^)]*)\)\s*(noexcept)?\s*\{\s*return\s+([^;]+);\s*\}",
        re.MULTILINE
    )
    for m in static_func_pattern.finditer(masked):
        start = m.start()
        ret_type = m.group(1)
        name = m.group(2)
        orig_match = text[start:m.end()]
        line_num = line_at(offs, start)

        if "constexpr" in orig_match:
            continue
        if any(bad in ret_type for bad in ("Component", "Graphics", "Colour", "Path", "Image")):
            continue

        lead_ws = orig_match[:len(orig_match) - len(orig_match.lstrip())]
        rest = orig_match.lstrip()
        # Replace `static ` with `static constexpr `
        if rest.startswith("static "):
            new_decl = f"{lead_ws}static constexpr {rest[len('static '):]}"
        else:
            new_decl = f"{lead_ws}constexpr {rest}"
        candidates.append(Candidate(start, m.end(), orig_match, new_decl,
                                    f"make static function '{name}' constexpr", line_num))

    return candidates


def find_constexpr_candidates(rel, text):
    """Locate all candidate locations where constexpr can be applied."""
    masked = mask(text)
    offs = line_offsets(text)
    class_spans = find_class_spans(masked)
    func_spans = find_function_spans(masked)

    candidates = []
    candidates.extend(scan_variables(text, masked, offs, class_spans, func_spans))
    candidates.extend(scan_constructors(text, masked, offs, class_spans))
    candidates.extend(scan_operators(text, masked, offs))
    candidates.extend(scan_functions(text, masked, offs, class_spans))

    # Sort descending by start position to ensure replacements do not shift earlier offsets
    candidates.sort(key=lambda c: c.start, reverse=True)

    # Filter out overlapping candidates
    non_overlapping = []
    last_start = float("inf")
    for c in candidates:
        if c.end <= last_start:
            non_overlapping.append(c)
            last_start = c.start

    return non_overlapping


def apply_candidates(text, candidates):
    """Apply a list of non-overlapping candidates sorted descending by start offset."""
    out = text
    # Ensure sorted descending
    ordered = sorted(candidates, key=lambda c: c.start, reverse=True)
    for c in ordered:
        out = out[:c.start] + c.replacement + out[c.end:]
    return out


def verify_build(paths):
    """Compile Standalone target to check if edits compile cleanly."""
    targets = build_targets(paths)
    if not targets:
        return True, "no build_target configured, so nothing was built"
    proc = subprocess.run(
        ["cmake", "--build", BUILD_DIR, "--target"] + targets,
        cwd=ROOT, capture_output=True, text=True
    )
    if proc.returncode != 0:
        tail = "\n".join((proc.stdout + proc.stderr).strip().split("\n")[-35:])
        return False, tail
    return True, "%s links" % ", ".join(targets)


def verify_candidate_edits(rel, candidates, opts):
    """Test candidate edits against the compiler. Revert any candidate that causes a build failure."""
    if getattr(opts, "no_build", False) or getattr(opts, "dry_run", False):
        return candidates

    orig_text = read(rel)
    current_candidates = list(candidates)

    while current_candidates:
        draft = apply_candidates(orig_text, current_candidates)
        write(rel, draft)
        ok, detail = verify_build([rel])
        if ok:
            write(rel, orig_text)
            return current_candidates

        # Build failed - parse detail to find error lines in this file
        error_lines = set()
        for m in re.finditer(re.escape(rel) + r":(\d+):", detail):
            error_lines.add(int(m.group(1)))

        failing = [c for c in current_candidates
                   if c.line in error_lines or (c.line - 1) in error_lines or (c.line + 1) in error_lines]
        if failing:
            for c in failing:
                current_candidates.remove(c)
        else:
            # If line could not be identified, pop the first candidate and retry
            current_candidates.pop()

    write(rel, orig_text)
    return []


def ensure_shims():
    for name in ("refactor.const_exper", "refactor.constexpr"):
        path = os.path.expanduser(f"~/.local/bin/{name}")
        if os.path.exists(path):
            try:
                os.chmod(path, 0o755)
            except OSError:
                pass


def cmd_constexpr(opts):
    """Automatically find and apply constexpr across files in scope."""
    ensure_shims()
    scope = opts.scope
    if not scope:
        raise Refusal("no files in scope - provide a file path, directory, class, or 'all'")

    all_edits = {}
    total_applied = 0
    file_summaries = []

    for rel in scope:
        text = read(rel)
        candidates = find_constexpr_candidates(rel, text)
        if not candidates:
            continue

        valid_candidates = verify_candidate_edits(rel, candidates, opts)
        if not valid_candidates:
            continue

        new_text = apply_candidates(text, valid_candidates)
        all_edits[rel] = new_text
        total_applied += len(valid_candidates)
        file_summaries.append(f"{rel} ({len(valid_candidates)})")

    if total_applied == 0:
        return {}, "no candidates were available"

    file_desc = ", ".join(file_summaries) if len(file_summaries) <= 3 else f"{len(file_summaries)} files"
    note = f"applied constexpr to {total_applied} site(s) across {file_desc}"
    return all_edits, note
