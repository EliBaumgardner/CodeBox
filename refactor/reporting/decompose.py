"""The units the decomposition tree runs over (`treejev run decomposition --units-file`): one per
function long enough that it may carry phases worth a helper of their own. Each unit lists the
blocks of the function that could be lifted - a statement, a run of statements between blank lines,
the body of a compound statement, a switch case - and what lifting each would cost, measured by the
same data-flow reading `refactor.encap` uses to derive a helper's parameters. A block whose helper
would take more parameters than the cap, or that cannot come out as one function, is listed apart,
because a helper that needs that much of its caller was never separable from it."""

import json
import re
from types import SimpleNamespace

from ..editing import encapsulate
from ..reading import cxx_ast
from ..reading.cxx_scan import parse_params, scan_functions
from ..reading.cxx_text import mask
from ..workspace import CONFIG, Refusal, implements, read
from .turn import added_lines, session_id
from .units import function_text, scoped_files

DEFAULT_THRESHOLD = 40
DEFAULT_PARAMETER_CAP = 4
MINIMUM_BLOCK_LINES = 10
CONSTRUCTOR_THRESHOLD = 12
CONSTRUCTOR_BLOCK_LINES = 3
NEAR_COPY_LINES = 3

CASE_LABEL = re.compile(r"^\s*(case\b.*|default)\s*:\s*(\{)?\s*$")
CHAIN_WORD = re.compile(r"^\s*(else|catch)\b")
LOOP_TAIL = re.compile(r"^\s*while\b")


def readability_setting(name, fallback):
    """One value of [gates.readability] in the project's refactor.toml."""
    gates = CONFIG.get("gates")
    if not isinstance(gates, dict):
        return fallback
    return int(gates.get("readability", {}).get(name, fallback))


def is_constructor(func):
    """Whether func is a class or struct constructor."""
    return bool(func.owner) and func.name == func.owner


def threshold_for(func, threshold, constructor_threshold):
    """Minimum line count for func to be listed for decomposition."""
    return constructor_threshold if is_constructor(func) else threshold


def next_code_line(masked, after):
    """The first non-blank line after a 1-based line, as text, or an empty string."""
    for number in range(after + 1, len(masked) + 1):
        if masked[number - 1].strip():
            return masked[number - 1]
    return ""


def brace_delta(line):
    return line.count("{") - line.count("}")


def statements(masked, first, last):
    """(first, last) of every statement standing at one nesting level between two 1-based lines.

    A statement ends on the line that closes its braces or ends in a semicolon, unless the next
    line carries it on - an else, a catch, or the while of a do."""
    found = []
    depth = 0
    opened = None
    for number in range(first, last + 1):
        line = masked[number - 1]
        if opened is None:
            if not line.strip():
                continue
            opened = number
        depth += brace_delta(line)
        closes = line.rstrip().endswith((";", "}", "};"))
        if depth != 0 or not closes:
            continue
        following = next_code_line(masked, number)
        if number < last and (CHAIN_WORD.match(following) or (LOOP_TAIL.match(following) and line.strip().startswith("}") and masked[opened - 1].strip().startswith("do"))):
            continue
        found.append((opened, number))
        opened = None
    return found


def brace_pairs(masked, first, last):
    """(opening line, closing line) of every brace pair that opens at the nesting level of the range."""
    pairs = []
    depth = 0
    opening = None
    for number in range(first, last + 1):
        for character in masked[number - 1]:
            if character == "{":
                if depth == 0:
                    opening = number
                depth += 1
            elif character == "}":
                depth -= 1
                if depth == 0 and opening is not None:
                    pairs.append((opening, number))
                    opening = None
    return pairs


def paragraphs(masked, stretch, first, last):
    """The runs of statements with no blank line between them, as (first, last) line pairs."""
    runs = []
    begin = None
    end = None
    for opened, closed in stretch:
        if begin is not None and any(not masked[n - 1].strip() for n in range(end + 1, opened)):
            runs.append((begin, end))
            begin = None
        if begin is None:
            begin = opened
        end = closed
    if begin is not None:
        runs.append((begin, end))
    return runs


def case_ranges(masked, first, last):
    """(first, last) of each switch case between two lines, from its label to the line before the next."""
    labels = [n for n in range(first, last + 1) if CASE_LABEL.match(masked[n - 1])]
    ranges = []
    for index, label in enumerate(labels):
        stop = labels[index + 1] - 1 if index + 1 < len(labels) else last
        while stop > label and not masked[stop - 1].strip():
            stop -= 1
        ranges.append((label, stop))
    return ranges


def candidate_ranges(masked, first, last, whole, minimum=MINIMUM_BLOCK_LINES):
    """Every range of the lines first..last worth trying as a helper of its own, nested ones included."""
    found = set()
    stretch = statements(masked, first, last)
    runs = paragraphs(masked, stretch, first, last)
    for begin, end in stretch + runs:
        if (begin, end) != whole and end - begin + 1 >= minimum:
            found.add((begin, end))
    for begin, end in stretch:
        for opened, closed in brace_pairs(masked, begin, end):
            inner = (opened + 1, closed - 1)
            if inner[1] - inner[0] + 1 >= minimum:
                found.add(inner)
                found |= candidate_ranges(masked, inner[0], inner[1], inner, minimum)
    for begin, end in case_ranges(masked, first, last):
        if end - begin + 1 >= minimum:
            found.add((begin, end))
    return found


def measured(text, func, begin, end):
    """What lifting the lines would take: (parameters, return type) or (None, reason)."""
    options = SimpleNamespace(type=None)
    try:
        lifted = encapsulate.encapsulate_statements(text, func, begin, end, "decomposeProbe", options)
    except Refusal as refusal:
        return None, str(refusal)
    except Exception as failure:
        return None, "the data flow could not be read (%s)" % failure
    return lifted.params, lifted.return_type


def cache_parsed_units():
    """Parse each file once for all of its candidates, which the data-flow reading would otherwise
    do for every range. Returns what to put back."""
    original = cxx_ast.parse_unit
    parsed = {}

    def cached(rel):
        if rel not in parsed:
            parsed[rel] = original(rel)
        return parsed[rel]

    cxx_ast.parse_unit = cached
    return original


def distinct_ranges(ranges):
    """The ranges with each near-copy of a wider one dropped: lifting the lines inside a brace pair
    and lifting the pair with its header are one decision, not two."""
    kept = []
    for begin, end in sorted(ranges, key=lambda r: (r[0] - r[1], r[0])):
        if any(b <= begin and end <= e and (e - b) - (end - begin) <= NEAR_COPY_LINES for b, e in kept):
            continue
        kept.append((begin, end))
    return sorted(kept)


def unit_for(func, cap):
    """One unit: the function and the measured cost of lifting each block of it."""
    text = read(func.file)
    masked = mask(text).split("\n")
    opening = next(n for n in range(func.start, func.end + 1) if "{" in masked[n - 1])
    first = opening + 1
    last = func.end - 1
    whole = (first, last)
    minimum = CONSTRUCTOR_BLOCK_LINES if is_constructor(func) else MINIMUM_BLOCK_LINES
    separable = []
    blocked = []
    for begin, end in distinct_ranges(candidate_ranges(masked, first, last, whole, minimum)):
        params, returned = measured(text, func, begin, end)
        span = "lines %d-%d (%d lines)" % (begin, end, end - begin + 1)
        if params is None:
            blocked.append("%s: cannot lift as one function - %s" % (span, returned))
        elif len(params) > cap:
            blocked.append("%s: %d parameters (%s), returns %s" % (span, len(params), ", ".join(params), returned))
        else:
            separable.append("%s: %d parameters (%s), returns %s" % (span, len(params), ", ".join(params), returned))
    name = func.name
    if func.owner:
        name = "%s::%s" % (func.owner, func.name)
    return {
        "id": "%s:%d:%s" % (func.file, func.start, func.name),
        "file": func.file,
        "line": str(func.start),
        "function": name,
        "lines": str(func.end - func.start + 1),
        "parameters": str(len(parse_params(func.signature))),
        "cap": str(cap),
        "separable": str(len(separable)),
        "candidates": "\n".join(separable) or "none",
        "blocked": "\n".join(blocked) or "none",
        "body": function_text(func),
    }


def cmd_decompose(opts):
    """Print one JSON unit per long function - with --diff, only the ones this turn's added lines
    touch - ready for treejev run decomposition --units-file."""
    threshold = opts.lines or readability_setting("decompose_lines", DEFAULT_THRESHOLD)
    constructor_threshold = readability_setting("decompose_constructor_lines", CONSTRUCTOR_THRESHOLD)
    cap = readability_setting("max_helper_parameters", DEFAULT_PARAMETER_CAP)
    files = [rel for rel in scoped_files(opts.paths) if implements(rel) and not rel.startswith("Tests/")]
    added = None
    if opts.diff:
        added = added_lines(session_id(opts.session))
        if not added:
            print("[]")
            return 0
    long_ones = [
        f for f in scan_functions(files) if f.end - f.start + 1 >= threshold_for(f, threshold, constructor_threshold)
    ]
    if added is not None:
        long_ones = [f for f in long_ones if any((f.file, n) in added for n in range(f.start, f.end + 1))]
    original = cache_parsed_units()
    try:
        units = [unit_for(func, cap) for func in long_ones]
    finally:
        cxx_ast.parse_unit = original
    print(json.dumps(units, indent=2))
    return 0
