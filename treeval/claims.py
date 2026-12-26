"""The claim check: every line under a report's `## Claims` carries the exact text it rests on, and that text is at the place it cites.

A claim line opens with its sites (`path:line` or `path:first-last`, relative to one of the roots or absolute) or a
link, before the first ` - `; a `file:line` later in the line, in the claim or a measured result, is not a site. It quotes what it rests on with `quote: "..."` (or a backticked quote). The check reads each cited file and
looks for the quote in the cited lines, two lines either side, with runs of whitespace treated as one space, and a
`\"` inside a double-quoted quote read either as written or as a plain `"`. A line
with no quote, a site whose file is under no root, and a quote that is not at any cited site are problems; a quote
found elsewhere in the file names the line it is really at. A claim that places a C, C++ or Objective-C++ source line in
a function of that file, by opening with the function's name or by naming it after "in", is checked against the
function the line is really in, the nearest definition that starts at column 0 above it; a placement, in a claim that
names none of the functions the cited lines and the two lines either side are in, or a `Class::name` of the file's own class that the file never defines, is a problem
naming the real function. A linked claim is checked for its quote only. A claim measured by a text search for a C or
C++ name that several scopes declare (treeval/evidence.py measures it) is a problem too when the project's
claim_evidence tree judges that the claim takes the search's lines as one symbol's uses; it names the scopes and the
command that measures one symbol. Problems
print one per line as `- ...`, the shape the analyst's correction prompt reads, and the exit status is 1 when any
were found.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

from treeval import evidence
from treeval.projectfolders import treejev_dir

SITE = re.compile(r"(?<![\w/.~-])((?:/|~/)?[\w.~-]+(?:/[\w.~-]+)*\.[A-Za-z0-9]+):(\d+)(?:-(\d+))?")
LINK = re.compile(r"https?://\S+")
QUOTE = re.compile(r'quote:\s*(?:"(.*?)"|`(.*?)`)(?=\s*(?:quote:|measured:|\((?:verified|traced|suspected)\)|$))')
MARGIN = 2
DEFINITION_NAME = re.compile(r"(?:(\w+)::)?(~?\w+)\s*$")
PLACEMENT = re.compile(r"(?:\b[Ii]n\s+|^)((?:\w+::)*~?\w+)(?!\w|\.\w|->)")


def claim_lines(text: str, section: str = "Claims") -> list[str]:
    lines, inside = [], False
    for line in text.splitlines():
        if line.startswith("## "):
            inside = line[3:].strip().startswith(section)
            continue
        if inside and line.startswith("- "):
            lines.append(line)
    return lines


def squeeze(text: str) -> str:
    return " ".join(text.split())


def quotes_of(line: str) -> list[str]:
    return [squeeze(first or second) for first, second in QUOTE.findall(line) if squeeze(first or second)]


def readings(quote: str) -> list[str]:
    unescaped = quote.replace('\\"', '"')
    if unescaped == quote:
        return [quote]
    return [quote, unescaped]


def resolve(path: str, roots: list[Path]) -> Path | None:
    candidate = Path(path).expanduser()
    if candidate.is_absolute():
        return candidate if candidate.is_file() else None
    for root in roots:
        if (root / candidate).is_file():
            return root / candidate
    return None


def found_at(quote: str, lines: list[str]) -> int | None:
    span = quote.count(" ") + 1
    holding = {index for index in range(len(lines)) if quote in squeeze(" ".join(lines[index:index + span]))}
    starts = sorted(index for index in holding if index + 1 not in holding)
    if not starts:
        return None
    return starts[0] + 1


def definitions(lines: list[str]) -> list[tuple[int, str | None, str]]:
    found = []
    for number, text in enumerate(lines, start=1):
        if not text or text[0] in " \t#}{/*" or "(" not in text or text.rstrip().endswith(";"):
            continue
        named = DEFINITION_NAME.search(text.split("(", 1)[0])
        if named:
            found.append((number, named.group(1), named.group(2)))
    return found


def enclosing(lines: list[str], line: int) -> tuple[str, set[str], set[str], str] | None:
    defined = definitions(lines)
    above = [entry for entry in defined if entry[0] <= line]
    if not above:
        return None
    _, owner, name = above[-1]
    real = f"{owner}::{name}" if owner else name
    return name, {cls for _, cls, _ in defined if cls}, {function for _, _, function in defined}, real


def placements(claim: str, classes: set[str], names: set[str], lines: list[str]) -> set[str]:
    text = claim.split(" - ", 1)[-1].split("quote:", 1)[0].strip()
    body = "\n".join(lines)
    placed = set()
    for match in PLACEMENT.finditer(text):
        parts = match.group(1).split("::")
        function, cls = parts[-1], parts[-2] if len(parts) > 1 else None
        if cls is not None and cls in classes and (function in names or not re.search(rf"\b{re.escape(function)}\b", body)):
            placed.add(function)
        elif cls is None and function in names and function not in classes:
            placed.add(function)
    return placed


def misplaced(claim: str, sources: list[tuple[str, list[str], int, int]]) -> str | None:
    found, inside, placed, mentioned = [], set(), set(), set()
    words = set(re.findall(r"~?\w+", claim.split(" - ", 1)[-1].split("quote:", 1)[0]))
    for path, lines, start, end in sources:
        site = enclosing(lines, start)
        if site is None:
            continue
        name, classes, names, real = site
        found.append((path, start, name, real))
        inside |= {entry[0] for line in range(max(start - MARGIN, 1), end + MARGIN + 1) if (entry := enclosing(lines, line))}
        placed |= placements(claim, classes, names, lines)
        mentioned |= words & names
    if not found or not placed or inside & (placed | mentioned):
        return None
    where = ", ".join(f"{path}:{line} is in {real}" for path, line, _, real in found)
    return f"The claim places its line in {', '.join(sorted(placed))}, but {where}: {claim}"


def check_line(line: str, roots: list[Path]) -> list[str]:
    claim = line[2:].strip()
    head = claim.split(" - ", 1)[0]
    sites = SITE.findall(head)
    quotes = quotes_of(line)
    if not quotes:
        return [f"Claim line without a quote of the text it rests on: {claim}"]
    if not sites:
        if LINK.search(head):
            return []
        return [f"Claim line names no path:line or link: {claim}"]
    problems, files, sources = [], [], []
    for path, first, last in sites:
        resolved = resolve(path, roots)
        if resolved is None:
            problems.append(f"{path} does not exist under {', '.join(str(root) for root in roots)}: {claim}")
            continue
        start = int(first)
        end = int(last) if last else start
        text = resolved.read_text(errors="replace").splitlines()
        files.append((path, text, start, end))
        if evidence.implements(resolved, roots):
            sources.append((path, text, start, end))
    if sources and (placement := misplaced(claim, sources)):
        problems.append(placement)
    if not files:
        return problems
    for quote in quotes:
        windows = [squeeze(" ".join(text[max(start - 1 - MARGIN, 0):end + MARGIN])) for _, text, start, end in files]
        if any(reading in window for reading in readings(quote) for window in windows):
            continue
        elsewhere = [f"{path}:{at}" for path, text, _, _ in files for reading in readings(quote)
                     if (at := found_at(reading, text)) is not None]
        if elsewhere:
            problems.append(f"The quote \"{quote}\" is at {', '.join(elsewhere)}, not at the line cited: {claim}")
        else:
            problems.append(f"The quote \"{quote}\" is not in {', '.join(path for path, _, _, _ in files)}: {claim}")
    return problems


def judged(units: list[dict[str, str]], root: Path, tree: str = "claim_evidence") -> tuple[set[str], list[str]] | None:
    """Return flagged and unresolved units separately. An unavailable judge gives no verdict."""
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as handle:
        json.dump(units, handle)
    try:
        run = subprocess.run(["treejev", "run", tree, "--units-file", handle.name], cwd=root,
                             capture_output=True, text=True, timeout=180)
        if run.returncode:
            return None
        report = json.loads(run.stdout.partition("\n")[2])
        flagged = {entry["id"] for entry in report["flagged"]}
        passed = {entry["id"] for entry in report["passed"]}
        resolved = flagged | passed
        return flagged, [unit["id"] for unit in units if unit["id"] not in resolved]
    except (OSError, subprocess.TimeoutExpired, ValueError, TypeError, KeyError):
        return None
    finally:
        os.unlink(handle.name)


def effect_questions(lines: list[str], root: Path) -> list[str]:
    """Ask for a causal trace on the first analyst draft. Only send excerpts from local project source."""
    if not (treejev_dir(root) / "trees" / "claim_effect.json").is_file():
        return []
    units = []
    for number, line in enumerate(lines, 1):
        claim = line[2:].split(" quote:", 1)[0]
        excerpts = []
        for path, first, last in SITE.findall(claim.split(" - ", 1)[0]):
            file = (root / path).resolve()
            if file.suffix not in evidence.code_suffixes(root) or not file.is_relative_to(root) or not file.is_file():
                continue
            source = file.read_text(errors="replace").splitlines()
            excerpt = "\n".join(source[max(int(first) - 5, 0):int(last or first) + 4])
            if excerpt:
                excerpts.append(f"{path}\n{excerpt}")
        if excerpts:
            units.append({"id": str(number), "claim": claim, "source": "\n".join(excerpts)})
    if not units:
        return []
    verdict = judged(units, root, "claim_effect")
    if verdict is None:
        print("claims: effect review unavailable. Check the causal paths manually.", file=sys.stderr)
        return []
    flagged, unresolved = verdict
    if unresolved:
        print(f"claims: review the effects in claims {', '.join(unresolved)} manually.", file=sys.stderr)
    return [f"Trace the effect in claim {unit['id']} through the paths that could prevent or reverse it. "
            f"Keep supported findings and cite the decisive steps. Separate unresolved effects from facts. {unit['claim']}"
            for unit in units if unit["id"] in flagged]


def evidence_problems(lines: list[str], roots: list[Path]) -> list[str]:
    """The claims whose text searches the claim_evidence tree judges they take as one symbol's uses, each reported with
    the scopes the searched name belongs to. A run that cannot judge them says so on stderr and reports none."""
    names = evidence.NameScopes(roots)
    units, claims_of = [], {}
    for number, line in enumerate(lines, start=1):
        claim = line[2:].strip()
        for index, candidate in enumerate(evidence.candidates(claim, names)):
            unit_id = f"claim{number}-{index}"
            units.append({"id": unit_id, "claim": claim, **candidate})
            claims_of[unit_id] = (claim, candidate)
    if not units:
        return []
    verdict = judged(units, roots[0])
    if verdict is None:
        print(f"claims: {len(units)} text search(es) for a name several scopes declare were not judged: treejev could "
              f"not run the claim_evidence tree from {roots[0]}", file=sys.stderr)
        return []
    flagged, uncertain = verdict
    if uncertain:
        print(f"claims: the claim_evidence tree was unsure of {', '.join(uncertain)}; read those claims' searches "
              f"yourself", file=sys.stderr)
    return [evidence.problem(*claims_of[unit["id"]]) for unit in units if unit["id"] in flagged]


def check(text: str, roots: list[Path], section: str = "Claims") -> list[str]:
    lines = claim_lines(text, section)
    return [problem for line in lines for problem in check_line(line, roots)] + evidence_problems(lines, roots)


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="tree-eval claims")
    parser.add_argument("file")
    parser.add_argument("--root", action="append", default=[])
    parser.add_argument("--section", default="Claims")
    parser.add_argument("--review-effects", action="store_true", help="request causal traces for the first analyst draft")
    args = parser.parse_args(argv)
    roots = [Path(root).resolve() for root in args.root] or [Path.cwd()]
    text = Path(args.file).read_text(errors="replace")
    problems = check(text, roots, args.section)
    if args.review_effects:
        problems.extend(effect_questions(claim_lines(text, args.section), roots[0]))
    for problem in problems:
        print(f"- {problem}")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
