"""Lifting a selection into its own function: the parameters it needs, the definition it becomes,
and the repeats of the same code it retires."""

import os
import re

from ..workspace import ROOT, Refusal, read, source_files
from ..reading.cxx_text import (mask, line_offsets, line_at, identifiers, strip_outer_parens)
from ..reading.cxx_ast import local_types, mutated_names, referenced_after, escaping_jumps
from ..reading.cxx_scan import (scan_functions, scan_members, scan_edited, find_header_for,
                       find_declaration, parse_params, parse_declarations, bare_type,
                       param_form, expression_type, enclosing_signature, BINDING)


class LiftedFunction:
    """What one encapsulation produced: the new function, and the file text that now calls it."""

    def __init__(self, name, owner, return_type, params, qualifier):
        self.name = name
        self.owner = owner
        self.qualified = name
        if owner:
            self.qualified = "%s::%s" % (owner, name)
        self.return_type = return_type
        self.definition_type = return_type
        self.params = params
        self.qualifier = qualifier
        self.text = ""
        self.repeat_source = None
        self.repeat_call = None
        self.enum_text = None
        self.include = None


def compiler_types(enclosing):
    """{name: TypeFacts} for the enclosing function, empty when libclang cannot be reached.

    An empty answer is not a failure: param_form falls back to reading the type names, which is
    what the tool did before the compiler could be asked."""
    try:
        return local_types(enclosing.file, enclosing.start, enclosing.end)
    except Refusal:
        return {}
    except Exception:
        return {}


def compiler_writes(enclosing, span):
    """The names the lifted range writes to, or None when libclang cannot be reached."""
    if enclosing is None or span is None:
        return None
    try:
        return mutated_names(enclosing.file, span[0], span[1])
    except Refusal:
        return None
    except Exception:
        return None


def compiler_live(enclosing, span, names):
    """The names from `names` referenced after the lifted range, or None when libclang cannot be reached."""
    if enclosing is None or span is None:
        return None
    try:
        return referenced_after(enclosing.file, span[0], span[1], names)
    except Refusal:
        return None
    except Exception:
        return None


def derive_parameters(needed, decls, code_mask, enclosing=None, span=None):
    """How each name declared outside the selection must be spelled as a parameter of it."""
    facts = {}
    if enclosing is not None:
        facts = compiler_types(enclosing)
    writes = compiler_writes(enclosing, span)
    params = []
    for nm in needed:
        kind = decls[nm]
        if nm in facts:
            kind = facts[nm].spelling
        if kind == BINDING:
            raise Refusal("%s is a name of a structured binding and the compiler could not be asked "
                          "for its type - bind it to a local of a named type, then re-run" % nm)
        if bare_type(kind) == "auto":
            raise Refusal("%s is declared '%s' - name its type explicitly, then re-run"
                          % (nm, kind))
        if writes is not None:
            written = nm in writes
        else:
            written = bool(re.search(r"\b" + re.escape(nm) + r"\b\s*(=[^=]|\+\+|--|\+=|-=|\*=|/=)",
                                     code_mask)) \
                or bool(re.search(r"(\+\+|--)\s*\b" + re.escape(nm) + r"\b", code_mask))
        params.append(param_form(kind, nm, written, facts.get(nm)))
    return params


LAMBDA_HEAD = re.compile(r"\[[^\[\]]*\]\s*\(([^()]*)\)[^{};]*\{")


def open_lambda_parameters(pre_lines):
    """The parameters of every lambda whose body is still open where the selection starts."""
    text = "\n".join(pre_lines)
    found = []
    for m in LAMBDA_HEAD.finditer(text):
        rest = text[m.end():]
        depth = 1 + rest.count("{") - rest.count("}")
        if depth > 0:
            found.extend(parse_params("(" + m.group(1) + ")"))
    return found


def visible_declarations(pre_lines, signature):
    """Everything in scope where the selection starts: the locals before it, the parameters, and
    the parameters of any lambda the selection sits inside."""
    decls = parse_declarations(pre_lines)
    for kind, nm in parse_params(signature) + open_lambda_parameters(pre_lines):
        if nm:
            decls[nm] = kind
    return decls


def validate_expression_selection(emask):
    """Refuse a character span that is not one self-contained expression."""
    depth = 0
    for ch in emask:
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
            if depth < 0:
                raise Refusal("the selection closes a bracket it never opened")
    if depth != 0:
        raise Refusal("the selection does not close the brackets it opens")
    if ";" in emask:
        raise Refusal("the selection spans whole statements - take it to the semicolon or "
                      "closing brace and it will be lifted as statements")
    for kw in ("return", "break", "continue"):
        if re.search(r"\b" + kw + r"\b", emask):
            raise Refusal("the selection contains a %s - control flow leaving the function "
                          "cannot become an expression" % kw)


def validate_statement_range(bmask):
    """Refuse a line range that does not close the braces it opens."""
    depth = 0
    for ch in bmask:
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
    if depth != 0:
        raise Refusal("the range does not close the braces it opens")


class RangeExit:
    """One jump the lifted range makes to a target outside it: the text it occupies in the range,
    and the value it carries when it is a return."""

    def __init__(self, kind, start, stop, value):
        self.kind = kind
        self.start = start
        self.stop = stop
        self.value = value


def jump_keywords(bmask):
    """Every jump keyword the range's text holds, so the compiler can be checked against it."""
    return [(m.group(0), m.start()) for m in
            re.finditer(r"\b(break|continue|return|goto)\b", bmask)]


def statement_span(body_text, bmask, jump, offs, start):
    """(first, past the semicolon) of one jump statement, as offsets into the range's text."""
    first = offs[jump.start[0] - start] + jump.start[1] - 1
    last = offs[jump.end[0] - start] + jump.end[1] - 1
    stop = bmask.find(";", last)
    if stop < 0:
        raise Refusal("line %d jumps without a semicolon the tool can find" % jump.start[0])
    return first, stop + 1


def range_exits(enclosing, start, end, body_text, bmask):
    """The jumps leaving the range, refusing where the compiler cannot account for every one."""
    written = jump_keywords(bmask)
    if not written:
        return []
    try:
        jumps = escaping_jumps(enclosing.file, start, end)
    except Refusal as why:
        raise Refusal("the range holds a %s and the compiler cannot be asked what it binds to - "
                      "%s" % (written[0][0], why))
    except Exception as why:
        raise Refusal("the range holds a %s and libclang could not be reached to say what it "
                      "binds to - %s" % (written[0][0], why))

    for jump in jumps:
        if jump.kind == "goto":
            raise Refusal("line %d jumps with a goto - no call can carry that out of the range"
                          % jump.start[0])
    if len(jumps) != len(written):
        raise Refusal("the compiler sees %d jump(s) where the range's text holds %d - the range "
                      "is left alone rather than lifted on a guess" % (len(jumps), len(written)))

    offs = line_offsets(body_text)
    exits = []
    for jump in jumps:
        if not jump.escapes:
            continue
        first, stop = statement_span(body_text, bmask, jump, offs, start)
        value = None
        if jump.kind == "return" and jump.has_value:
            value = body_text[first:stop].strip()[len("return"):].rstrip(";").strip()
        exits.append(RangeExit(jump.kind, first, stop, value))
    return exits


class ExitSignal:
    """How a range's escaping jumps leave the new function and are put back at the call site: the
    value the function returns, the type that value carries, the statement each jump becomes,
    the one it falls off the end with, and the enum and include the encoding may owe the
    header."""

    def __init__(self, return_type, fell):
        self.return_type = return_type
        self.fell = fell
        self.carried = None
        self.statements = {}
        self.call_lines = []
        self.enum_text = None
        self.include = None
        self.terminal = False


def unshadowed_name(wanted, taken):
    """A local name for the call site's result that no name already in scope answers to."""
    name = wanted
    suffix = 2
    while name in taken:
        name = "%s%d" % (wanted, suffix)
        suffix += 1
    return name


def jump_statement(kind, value):
    """The jump as it must be written back at the call site."""
    if value is None:
        return "%s;" % kind
    return "%s %s;" % (kind, value)


def bool_signal(exits, call):
    """One kind of valueless jump: the function answers whether it took it."""
    signal = ExitSignal("bool", "return false;")
    signal.statements[exits[0].kind] = "return true;"
    signal.call_lines = ["if (%s) {" % call, jump_statement(exits[0].kind, None), "}"]
    return signal


ENUMERATORS = {"continue": "Continued", "break": "Broke", "return": "Returned"}


def enum_signal(newname, exits, call, taken):
    """Several kinds of valueless jump: the function names which one it took."""
    kinds = []
    for one in exits:
        if one.kind not in kinds:
            kinds.append(one.kind)
    type_name = "%s%sExit" % (newname[0].upper(), newname[1:])
    signal = ExitSignal(type_name, "return %s::Fell;" % type_name)
    signal.enum_text = "enum class %s { Fell, %s };" % (
        type_name, ", ".join(ENUMERATORS[kind] for kind in kinds))
    result = unshadowed_name("exitTaken", taken)
    signal.call_lines = ["%s %s = %s;" % (type_name, result, call)]
    for kind in kinds:
        signal.statements[kind] = "return %s::%s;" % (type_name, ENUMERATORS[kind])
        signal.call_lines += ["if (%s == %s::%s) {" % (result, type_name, ENUMERATORS[kind]),
                              jump_statement(kind, None),
                              "}"]
    return signal


def optional_signal(enclosing, call, taken):
    """Returns carrying a value: the function hands back the value, or nothing when it fell."""
    carried = enclosing.returns.strip()
    if not carried or bare_type(carried) in ("auto", "void", ""):
        raise Refusal("%s returns '%s', which cannot carry a value out of the range"
                      % (enclosing.name, enclosing.returns))
    type_name = "std::optional<%s>" % carried
    signal = ExitSignal(type_name, "return std::nullopt;")
    signal.carried = carried
    signal.include = "<optional>"
    result = unshadowed_name("escaped", taken)
    signal.call_lines = ["%s %s = %s;" % (type_name, result, call),
                         "if (%s.has_value()) {" % result,
                         "return %s.value();" % result,
                         "}"]
    return signal


def ends_in_return(bmask):
    """True when the range's last top-level statement starts with the word 'return'."""
    depth = 0
    stmt_start = None
    last_start = None
    for i, ch in enumerate(bmask):
        if stmt_start is None:
            if ch.isspace() or (depth == 0 and ch == ";"):
                continue
            stmt_start = i
            last_start = i
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
            if ch == "}" and depth == 0:
                rest = bmask[i + 1:].lstrip()
                if re.match(r"else\b", rest):
                    continue
                if re.match(r"while\b", rest) and re.match(r"do\b", bmask[stmt_start:]):
                    continue
                stmt_start = None
        elif ch == ";" and depth == 0:
            stmt_start = None
    if last_start is None:
        return False
    return bool(re.match(r"return\b", bmask[last_start:]))


def terminal_signal(enclosing, call):
    """Returns when the range's last statement returns: forward the enclosing return type directly."""
    carried = enclosing.returns.strip()
    if not carried or bare_type(carried) in ("auto", "void", ""):
        raise Refusal("%s returns '%s', which cannot carry a value out of the range"
                      % (enclosing.name, enclosing.returns))
    signal = ExitSignal(carried, "")
    signal.carried = carried
    signal.call_lines = ["return %s;" % call]
    signal.terminal = True
    return signal


def exit_signal(newname, enclosing, exits, call, taken):
    """Pick the encoding the range's escaping jumps need, and refuse the mixtures none carries."""
    valued = [one for one in exits if one.value is not None]
    kinds = set(one.kind for one in exits)
    if valued and len(exits) > len(valued):
        raise Refusal("the range both returns a value and jumps without one - narrow the "
                      "selection to one or the other")
    if valued and kinds != {"return"}:
        raise Refusal("the range returns a value and also %s - narrow the selection"
                      % ", ".join(sorted(kinds - {"return"})))
    if valued:
        return optional_signal(enclosing, call, taken)
    if len(kinds) == 1:
        return bool_signal(exits, call)
    return enum_signal(newname, exits, call, taken)


def signalled_body(body_text, exits, signal):
    """The range's text with every escaping jump written as the signal the call site reads."""
    out = body_text
    for one in sorted(exits, key=lambda one: -one.start):
        if one.value is None:
            statement = signal.statements[one.kind]
        elif one.value.startswith("{"):
            statement = "return %s%s;" % (signal.carried, one.value)
        else:
            statement = "return %s;" % one.value
        out = out[:one.start] + statement + out[one.stop:]
    return out


def encapsulate_expression(text, enclosing, span, newname, opts):
    """Lift a character span as an expression, the call replacing it where it stands."""
    lines = text.split("\n")
    offs = line_offsets(text)
    a, b = span
    while a < b and text[a] in " \t\n":
        a += 1
    while b > a and text[b - 1] in " \t\n":
        b -= 1
    expr = text[a:b]
    if not expr:
        raise Refusal("the selection is empty")

    emask = mask(expr)
    validate_expression_selection(emask)

    signature, qualifier = enclosing_signature(text, enclosing)
    first = line_at(offs, a)
    pre = lines[enclosing.start - 1:first - 1] + [text[offs[first - 1]:a]]
    before_decls = visible_declarations(pre, signature)

    needed = [i for i in identifiers(emask) if i in before_decls]
    params = derive_parameters(needed, before_decls, emask, enclosing,
                               (line_at(offs, a), line_at(offs, b)))

    inferred, body_expr = expression_type(expr, before_decls)
    ret_type = opts.type or inferred
    if ret_type is None:
        raise Refusal("cannot name the type of the expression - re-run with --type <T>")

    body_lines = body_expr.split("\n")
    moved = ["    return " + body_lines[0].rstrip()]
    for line in body_lines[1:]:
        moved.append("        " + line.strip())
    moved[-1] += ";"

    lifted = LiftedFunction(newname, enclosing.owner, ret_type, params, qualifier)
    definition = "%s %s(%s)%s\n{\n%s\n}" % (ret_type, lifted.qualified, ", ".join(params),
                                            qualifier, "\n".join(moved))

    call = "%s(%s)" % (newname, ", ".join(needed))
    edited = text[:a] + call + text[b:]
    shift = len(call) - (b - a)
    after = offs[enclosing.end - 1] + len(lines[enclosing.end - 1]) + shift
    lifted.text = edited[:after] + "\n\n" + definition + edited[after:]

    if not params:
        lifted.repeat_source, lifted.repeat_call = expr, call
    return lifted


def encapsulate_statements(text, enclosing, start, end, newname, opts):
    """Lift whole lines as statements, one live value or the range's own jumps coming back."""
    lines = text.split("\n")
    body_lines = lines[start - 1:end]
    body_text = "\n".join(body_lines)
    bmask = mask(body_text)
    validate_statement_range(bmask)
    exits = range_exits(enclosing, start, end, body_text, bmask)

    pre = lines[enclosing.start - 1:start - 1]
    post = lines[end:enclosing.end]
    signature, qualifier = enclosing_signature(text, enclosing)

    before_decls = visible_declarations(pre, signature)
    range_decls = parse_declarations(body_lines)

    used = identifiers(bmask)
    needed = [i for i in used if i in before_decls and i not in range_decls]
    terminal = (ends_in_return(bmask)
                and bool(exits)
                and all(one.kind == "return" and one.value is not None for one in exits)
                and bare_type(enclosing.returns.strip()) not in ("auto", "void", ""))
    live = []
    if not terminal:
        post_text = mask("\n".join(post))
        live = [n for n in range_decls
                if re.search(r"\b" + re.escape(n) + r"\b", post_text)]
        if live:
            verified = compiler_live(enclosing, (start, end), live)
            if verified is not None:
                live = [n for n in live if n in verified]
        if len(live) > 1:
            raise Refusal("%s stay live after the range - only one value can come back"
                          % ", ".join(sorted(live)))
        if live and exits:
            raise Refusal("%s stays live after the range and the range also jumps out of it - the "
                          "return can carry one or the other" % live[0])

    params = derive_parameters(needed, before_decls, bmask, enclosing, (start, end))

    call_args = ", ".join(n for n in needed)
    call = "%s(%s)" % (newname, call_args)

    ret_type = "void"
    ret_name = None
    moved = [line.strip() for line in body_lines]
    call_lines = ["%s;" % call]
    signal = None

    if exits:
        if terminal:
            signal = terminal_signal(enclosing, call)
            ret_type = signal.return_type
            call_lines = signal.call_lines
        else:
            signal = exit_signal(newname, enclosing, exits, call,
                                 set(before_decls) | set(range_decls))
            ret_type = signal.return_type
            moved = [line.strip() for line in signalled_body(body_text, exits, signal).split("\n")]
            moved += ["", signal.fell]
            call_lines = signal.call_lines
    elif live:
        ret_name = live[0]
        ret_type = range_decls[ret_name]
        if ret_type == BINDING:
            raise Refusal("%s is a name of a structured binding declared in the range and read "
                          "after it - a function cannot return one name of a binding, so lift a "
                          "range that leaves the binding where it is" % ret_name)
        if bare_type(ret_type) == "auto":
            raise Refusal("%s is declared '%s' - name its type explicitly, then re-run"
                          % (ret_name, ret_type))
        moved.append("return %s;" % ret_name)
        call_lines = ["%s %s = %s;" % (ret_type, ret_name, call)]

    lifted = LiftedFunction(newname, enclosing.owner, ret_type, params, qualifier)
    if signal is not None and signal.enum_text is not None and enclosing.owner:
        lifted.definition_type = "%s::%s" % (enclosing.owner, ret_type)
    definition = "%s %s(%s)%s\n{\n%s\n}\n" % (lifted.definition_type, lifted.qualified,
                                              ", ".join(params), qualifier, "\n".join(moved))

    new_lines = lines[:start - 1] + call_lines + lines[end:]
    shifted_end = enclosing.end - (end - start + 1) + len(call_lines)
    tail = new_lines[:shifted_end] + ["", definition.rstrip("\n")] + new_lines[shifted_end:]

    if signal is not None:
        lifted.enum_text = signal.enum_text
        lifted.include = signal.include
        if signal.enum_text is not None and not enclosing.owner:
            tail = tail[:enclosing.start - 1] + [signal.enum_text, ""] + tail[enclosing.start - 1:]
    lifted.text = "\n".join(tail)

    if not params and ret_name is None and not exits:
        lifted.repeat_source, lifted.repeat_call = body_text, "%s();" % newname
    return lifted


def statement_shaped(selected):
    """True when a selection ends on a ';' or '}' with every bracket it opened closed."""
    tail = mask(selected).rstrip()
    if not tail.endswith((";", "}")):
        return False
    depth = 0
    for ch in tail:
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
    return depth == 0


def duplicate_pattern(snippet):
    """A regex matching the same code again, whatever its line breaks and indentation."""
    tokens = re.findall(r"[A-Za-z_]\w*|\d[\w.]*|\S", strip_outer_parens(snippet))
    if not tokens:
        return None
    parts = []
    for i, token in enumerate(tokens):
        if i and re.match(r"\w", tokens[i - 1][-1]) and re.match(r"\w", token[0]):
            parts.append(r"\s+")
        elif i:
            parts.append(r"\s*")
        parts.append(re.escape(token))
    body = "".join(parts)
    if re.match(r"\w", tokens[0][0]):
        body = r"\b" + body
    if re.match(r"\w", tokens[-1][-1]):
        body = body + r"\b"
    return re.compile(body)


def absorb_grouping_parens(body, a, b):
    """Widen a match over parentheses that only grouped it, so the call is left bare."""
    while True:
        before = a - 1
        while before >= 0 and body[before] in " \t\n":
            before -= 1
        after = b
        while after < len(body) and body[after] in " \t\n":
            after += 1
        if before < 0 or after >= len(body):
            return a, b
        if body[before] != "(" or body[after] != ")":
            return a, b
        prev = before - 1
        while prev >= 0 and body[prev] in " \t\n":
            prev -= 1
        if prev >= 0 and (re.match(r"\w", body[prev]) or body[prev] in ")]>"):
            return a, b
        a, b = before, after + 1


def duplicate_sites(edits, funcs, enclosing, rel, lifted, members):
    """Every other place in the class where the same member-reading code repeats verbatim."""
    pattern = duplicate_pattern(lifted.repeat_source)
    if pattern is None:
        return []
    used = identifiers(mask(strip_outer_parens(lifted.repeat_source)))
    if not any(word in members for word in used):
        return []
    owned = [word for word in used if word in members]

    pool = [f for f in funcs if f.file != rel] + scan_edited(rel, edits[rel])
    sites = []
    for f in pool:
        if f.owner != enclosing.owner or f.name == lifted.name:
            continue
        body = edits.get(f.file)
        if body is None:
            body = read(f.file)
        lines = body.split("\n")
        if f.end > len(lines):
            continue
        offs = line_offsets(body)
        masked = mask(body)
        head = body[offs[f.start - 1]:]
        brace = mask(head).find("{")
        if brace < 0:
            continue
        signature = head[:brace]
        if not lifted.qualifier.strip() and re.search(r"\)\s*const\b", signature):
            continue
        scope = dict(parse_declarations([signature]))
        for kind, nm in parse_params(signature):
            if nm:
                scope[nm] = kind
        window = (offs[f.start - 1], offs[f.end - 1] + len(lines[f.end - 1]))
        for hit in pattern.finditer(body, window[0], window[1]):
            if not masked[hit.start():hit.end()].strip():
                continue
            at = line_at(offs, hit.start())
            shadowing = dict(scope)
            shadowing.update(parse_declarations(lines[f.start - 1:at - 1]))
            if any(word in shadowing for word in owned):
                continue
            a, b = absorb_grouping_parens(body, hit.start(), hit.end())
            if (f.file, a, b) not in sites:
                sites.append((f.file, a, b))
    return sites


def replace_repeats(edits, funcs, enclosing, rel, lifted, files):
    """Retire every repeat of the lifted code, and say how many went where."""
    sites = duplicate_sites(edits, funcs, enclosing, rel, lifted,
                            scan_members(files).get(enclosing.owner, {}))
    repeats = {}
    for path, a, b in sorted(sites, key=lambda site: (site[0], -site[1])):
        body = edits.get(path)
        if body is None:
            body = read(path)
        edits[path] = body[:a] + lifted.repeat_call + body[b:]
        repeats[path] = repeats.get(path, 0) + 1
    return repeats


def ensure_include(edits, path, header):
    """Put an include at the end of the file's include block, unless it is already there."""
    text = edits.get(path)
    if text is None:
        text = read(path)
    if re.search(r"^\s*#\s*include\s+" + re.escape(header), text, re.M):
        return
    includes = list(re.finditer(r"^\s*#\s*include\s+\S+[^\n]*$", text, re.M))
    line = "#include %s\n" % header
    if not includes:
        edits[path] = line + text
        return
    at = includes[-1].end() + 1
    edits[path] = text[:at] + line + text[at:]


def private_insertion(htext, owner):
    """(offset, blank_after) for inserting into owner's first private section, or None."""
    masked = mask(htext)
    m = re.search(r"\b(?:class|struct)\s+" + re.escape(owner) + r"\b[^;{]*\{", masked)
    if not m:
        return None
    open_brace = m.end() - 1
    depth = 0
    close_brace = None
    for i in range(open_brace, len(masked)):
        if masked[i] == "{":
            depth += 1
        elif masked[i] == "}":
            depth -= 1
            if depth == 0:
                close_brace = i
                break
    if close_brace is None:
        return None

    depth = 1
    private_stop = None
    last_func_stop = None
    pos = open_brace + 1
    while pos < close_brace:
        nl = htext.find("\n", pos, close_brace)
        line_end = close_brace if nl < 0 else nl
        segment = masked[pos:line_end]
        next_pos = close_brace if nl < 0 else nl + 1
        if depth == 1:
            label = re.match(r"^\s*(public|private|protected)\s*:(?!:)", segment)
            if private_stop is None:
                if label and label.group(1) == "private":
                    private_stop = next_pos
            else:
                if label:
                    break
                stripped = segment.strip()
                if (stripped.endswith(";") and "(" in stripped
                        and "{" not in stripped and "}" not in stripped):
                    last_func_stop = next_pos
        for ch in segment:
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
        pos = next_pos

    if private_stop is None:
        return None
    if last_func_stop is not None:
        return last_func_stop, False
    return private_stop, True


def declare_beside_enclosing(edits, files, enclosing, lifted):
    """Put the new declaration, and any enum it returns, in the access section the enclosing
    function was declared in."""
    header = find_header_for(enclosing.owner, files, enclosing.file)
    if header is None:
        raise Refusal("no header declares class %s" % enclosing.owner)
    htext = edits.get(header)
    if htext is None:
        htext = read(header)
    hspan = find_declaration(htext, enclosing.name)
    if hspan is None:
        raise Refusal("no declaration of %s in %s to place the new one beside"
                      % (enclosing.name, header))
    line_start = htext.rfind("\n", 0, hspan[0]) + 1
    indent = re.match(r"[ \t]*", htext[line_start:]).group(0)
    decl = "%s%s %s(%s)%s;\n" % (indent, lifted.return_type, lifted.name,
                                 ", ".join(lifted.params), lifted.qualifier)
    if lifted.enum_text is not None:
        decl = "%s%s\n%s" % (indent, lifted.enum_text, decl)
    target = private_insertion(htext, enclosing.owner)
    if target is not None:
        stop, blank_after = target
        if stop > 0 and htext[stop - 1] != "\n":
            decl = "\n" + decl
        if blank_after:
            decl += "\n"
    else:
        stop = htext.find("\n", hspan[1])
        stop = len(htext) if stop < 0 else stop + 1
    edits[header] = htext[:stop] + decl + htext[stop:]
    if lifted.include is not None:
        ensure_include(edits, header, lifted.include)


def finish_encapsulate(rel, files, funcs, enclosing, lifted):
    """Collect the edits: the rewritten file, the retired repeats, and the new declaration."""
    edits = {rel: lifted.text}
    note = "encapsulated %s (%d parameter(s), returns %s)" % (
        lifted.qualified, len(lifted.params), lifted.return_type)

    if enclosing.owner and lifted.repeat_source is not None:
        repeats = replace_repeats(edits, funcs, enclosing, rel, lifted, files)
        if repeats:
            note += ", and replaced %d repeat(s) of the same code in %s" % (
                sum(repeats.values()), ", ".join(sorted(repeats)))

    if enclosing.owner:
        declare_beside_enclosing(edits, files, enclosing, lifted)
    elif lifted.include is not None:
        ensure_include(edits, rel, lifted.include)

    return edits, note


def parse_location(loc):
    """(file, start line, end line, start column, end column) - columns None for a line range."""
    m = re.fullmatch(r"([^:]+):(\d+):(\d+)-(\d+):(\d+)", loc)
    if m:
        rel = m.group(1)
        start, start_col = int(m.group(2)), int(m.group(3))
        end, end_col = int(m.group(4)), int(m.group(5))
    else:
        m = re.fullmatch(r"([^:]+):(\d+)-(\d+)", loc)
        if not m:
            raise Refusal("range must be <file>:<start>-<end> or "
                          "<file>:<line>:<column>-<line>:<column>")
        rel, start, end = m.group(1), int(m.group(2)), int(m.group(3))
        start_col, end_col = None, None

    given = rel
    if os.path.isabs(given) or not os.path.exists(os.path.join(ROOT, given)):
        found = os.path.realpath(given)
    else:
        found = os.path.realpath(os.path.join(ROOT, given))
    rel = os.path.relpath(found, os.path.realpath(ROOT))
    if not os.path.exists(found) or rel.startswith(os.pardir):
        raise Refusal("no such file: %s" % given)
    if end < start:
        raise Refusal("end line precedes start line")
    return rel, start, end, start_col, end_col


def cmd_encapsulate(loc, newname, opts):
    """Lift the selection into its own function, and declare it beside the one it came from."""
    rel, start, end, start_col, end_col = parse_location(loc)

    files = source_files()
    funcs = scan_functions(files)
    if not re.fullmatch(r"[A-Za-z_]\w*", newname):
        raise Refusal("'%s' is not a usable function name" % newname)
    if any(f.name == newname for f in funcs):
        raise Refusal("a function named %s already exists" % newname)

    holders = [f for f in funcs if f.file == rel and f.start < start and end < f.end]
    if not holders:
        raise Refusal("lines %d-%d are not inside a single function in %s" % (start, end, rel))
    enclosing = min(holders, key=lambda f: f.end - f.start)

    text = read(rel)
    lines = text.split("\n")
    offs = line_offsets(text)

    span = None
    if start_col is not None:
        if end > len(lines):
            raise Refusal("the selection runs past the end of %s" % rel)
        if end == start and end_col < start_col:
            raise Refusal("end column precedes start column")
        first = offs[start - 1] + start_col - 1
        last = min(offs[end - 1] + end_col, offs[end - 1] + len(lines[end - 1]))
        span = (first, last)

    if span is not None and not statement_shaped(text[span[0]:span[1]]):
        lifted = encapsulate_expression(text, enclosing, span, newname, opts)
    else:
        lifted = encapsulate_statements(text, enclosing, start, end, newname, opts)

    return finish_encapsulate(rel, files, funcs, enclosing, lifted)
