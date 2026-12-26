"""Compare delegated writes with the file targets in the approved edit list."""

import argparse
import os
import re
import subprocess
import sys
from pathlib import Path


def targets(brief: str, root: Path) -> set[Path]:
    """Read the file column of structured edit lists. Prose-only briefs retain manual review."""
    active = False
    result = set()
    fence = False
    for line in brief.splitlines():
        if line.lstrip().startswith("```"):
            fence = not fence
        if fence:
            continue
        if line.startswith("#"):
            active = line.lstrip("#").strip().casefold() == "edit list"
        elif active and re.search(r"(?<!\|)\|(?!\|)", line):
            column = line.strip().strip("|").split("|", 1)[0]
            name = re.sub(r"^(?:[-*]|\d+[.)]|\[[\w.-]+\])\s*", "", column).strip().strip("`")
            if re.fullmatch(r"[^|<>\r\n]+\.[\w+-]+", name):
                result.add((root / Path(name).expanduser()).resolve())
    return result


def changed(before: Path, root: Path, sources: str):
    """Include deletions and both sides of renames, relative to the run's starting files."""
    diff = subprocess.run(["git", "diff", "--no-index", "--name-status", "--no-renames", "-z", "--",
                           str(before / sources), sources], cwd=root, stdout=subprocess.PIPE)
    if diff.returncode not in (0, 1):
        raise OSError("could not compare the source snapshot")
    fields = os.fsdecode(diff.stdout).split("\0")
    for name in fields[1::2]:
        path = Path(name)
        if path.is_absolute():
            path = path.relative_to(before)
        yield root / path
    build = root / "CMakeLists.txt"
    saved = before / build.name
    if saved.exists() != build.exists() or (saved.exists() and saved.read_bytes() != build.read_bytes()):
        yield build


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("brief", type=Path)
    parser.add_argument("sources")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--before", type=Path)
    group.add_argument("--file", type=Path)
    args = parser.parse_args()
    root = Path.cwd()
    allowed = targets(args.brief.read_text(), root)
    if not allowed:
        return 0
    if args.file:
        path = (root / args.file).resolve()
        if not path.is_relative_to(root / args.sources) and path != root / "CMakeLists.txt":
            return 0
        files = [path]
    else:
        files = changed(args.before.resolve(), root, args.sources)
    extra = sorted({path for path in files if path.resolve() not in allowed})
    for path in extra:
        print(f"Outside the edit list: {path.relative_to(root)}")
    return int(bool(extra))


if __name__ == "__main__":
    sys.exit(main())
