"""The path check: every file path written into a document or a reply names a file that exists.

A path is a token that ends in a known file extension. One that names a folder (`Editor/Canvas/NodeArrowCanvas.cpp`)
or a line (`ScriptLexer.cpp:165`) says where a file is, and is checked; a bare name with no line is not. A path is
found when it exists as written under one of the roots, or when it is the end of the path of a file under a root, so
`Canvas/NodeArrowCanvas.cpp` and `NodeArrowCanvas.cpp:16` are both found. An absolute or `~/` path must exist as
written. A line or a range that runs past the end of every file the path can name is a problem. Tokens that follow
`$`, `}`, `<` or `>` (a variable or placeholder folder) and tokens inside URLs are skipped. A `--root` is searched
both ways; a `--near` folder (the parent of sibling repositories) only as written, so `Kit-Cat/CMakeLists.txt` is found
without walking every repository in it.

As a hook it reads Claude Code's payload on stdin: `--hook pre-write` checks the text a Write or Edit is about to put
into a .md, .txt or .html file under the first root (a document in the project, not a memory or a note
elsewhere, which may record a path as it once was), and `--hook stop` checks the reply Claude just gave. A problem exits 2 with the paths on
stderr, which blocks the write or the Stop. A path already reported in the session is not reported again, so one
false report cannot hold a turn twice.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path

from codebox_core.cxx_files import all_suffixes

CODE_EXTENSIONS = tuple(re.escape(suffix[1:]) for suffix in all_suffixes({}))
EXTENSIONS = CODE_EXTENSIONS + ("c", "m", "py", "md", "json", "jsonl", "toml", "yml", "yaml",
                                "sh", "ts", "tsx", "js", "mjs", "txt", "tsv", "cmake", "html", "css", "plist")
PATH = re.compile(r"(?<![\w/.~$}<>:-])((?:/|~/|\./)?(?:[\w.~-]+/)*[A-Za-z_.][\w.~-]*\.(?:" + "|".join(EXTENSIONS)
                  + r"))(?::(\d+)(?:-(\d+))?)?(?![\w/])")
URL = re.compile(r"https?://\S+")
PRUNED = {".git", "node_modules", "__pycache__", ".venv", ".cache"}
DOCUMENT_SUFFIXES = {".md", ".txt", ".html"}
FLAGGED_FOLDER = Path.home() / ".cache" / "codebox" / "paths-flagged"


def index(roots: list[Path]) -> dict[str, list[Path]]:
    files: dict[str, list[Path]] = {}
    for root in roots:
        for folder, folders, names in os.walk(root):
            folders[:] = [name for name in folders if name not in PRUNED and not name.startswith("cmake-build")]
            for name in names:
                files.setdefault(name, []).append(Path(folder) / name)
    return files


def line_count(path: Path) -> int:
    try:
        with path.open("rb") as handle:
            return sum(1 for _ in handle)
    except OSError:
        return 0


def candidates(token: str, roots: list[Path], files: dict[str, list[Path]], near: list[Path]) -> list[Path]:
    if token.startswith(("/", "~/")):
        written = Path(token).expanduser()
        return [written] if written.is_file() else []
    relative = token.removeprefix("./")
    direct = [root / relative for root in roots + near if (root / relative).is_file()]
    if direct:
        return direct
    ending = "/" + relative
    return [path for path in files.get(Path(relative).name, []) if path.as_posix().endswith(ending)]


def problems(text: str, roots: list[Path], near: list[Path] | None = None,
             files: dict[str, list[Path]] | None = None) -> list[str]:
    near = near or []
    text = URL.sub(" ", text)
    found, seen = [], set()
    for match in PATH.finditer(text):
        token, first, last = match.group(1), match.group(2), match.group(3)
        if "/" not in token and first is None:
            continue
        written = match.group(0)
        if written in seen:
            continue
        seen.add(written)
        if files is None:
            files = index(roots)
        named = candidates(token, roots, files, near)
        if not named:
            found.append(f"{written}: no file at this path under {', '.join(str(root) for root in roots)}")
            continue
        if first is None:
            continue
        end = int(last or first)
        if all(line_count(path) < end for path in named):
            longest = max(line_count(path) for path in named)
            found.append(f"{written}: line {end} is past the end of {token} ({longest} lines)")
    return found


def hook_text(mode: str, payload: dict, project: Path) -> str:
    if mode == "stop":
        return payload.get("last_assistant_message") or ""
    tool_input = payload.get("tool_input") or {}
    target = Path(tool_input.get("file_path") or "").expanduser().resolve()
    if target.suffix.lower() not in DOCUMENT_SUFFIXES or not target.is_relative_to(project.resolve()):
        return ""
    if "content" in tool_input:
        return tool_input.get("content") or ""
    edits = tool_input.get("edits") or [tool_input]
    return "\n".join(edit.get("new_string") or "" for edit in edits)


def unreported(session: str, found: list[str]) -> list[str]:
    if not session:
        return found
    record = FLAGGED_FOLDER / f"{session}.txt"
    earlier = set(record.read_text().splitlines()) if record.is_file() else set()
    fresh = [problem for problem in found if problem not in earlier]
    if fresh:
        FLAGGED_FOLDER.mkdir(parents=True, exist_ok=True)
        with record.open("a") as handle:
            handle.writelines(problem + "\n" for problem in fresh)
    return fresh


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="tree-eval paths")
    parser.add_argument("file", nargs="?", help="the text to check; omitted with --hook")
    parser.add_argument("--root", action="append", default=[])
    parser.add_argument("--near", action="append", default=[])
    parser.add_argument("--hook", choices=("pre-write", "stop"))
    args = parser.parse_args(argv)
    roots = [Path(root).expanduser().resolve() for root in args.root if Path(root).expanduser().is_dir()]
    if not roots:
        roots = [Path.cwd()]
    near = [Path(folder).expanduser().resolve() for folder in args.near if Path(folder).expanduser().is_dir()]

    if args.hook is None:
        if args.file is None:
            parser.error("give a file, or --hook")
        found = problems(Path(args.file).read_text(errors="replace"), roots, near)
        for problem in found:
            print(f"- {problem}")
        return 1 if found else 0

    payload = json.load(sys.stdin)
    found = unreported(payload.get("session_id") or "", problems(hook_text(args.hook, payload, roots[0]), roots, near))
    if not found:
        return 0
    if args.hook == "stop":
        where = "Your reply above names"
        then = "Look each one up (find or ls) and send only the corrected lines, under one line 'Corrected paths:'."
    else:
        where = "This write names"
        then = "Look each one up (find or ls), then write the file again with the paths as they are on disk."
    listing = "\n".join(f"- {problem}" for problem in found)
    print(f"{where} file paths that are not on disk:\n{listing}\n{then} A path meant as an example, or one outside "
          f"these roots, is written without a folder or line.", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
