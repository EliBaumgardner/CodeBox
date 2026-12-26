#!/usr/bin/env python3
"""Print one JSON unit per declaration in a declaring file (a header or a module interface unit,
called the header below) - a constant, an enum, a struct or class, a free
function or a macro - ready for `treejev run --units-file`, so a tree can judge whether the
declaration lives in the right home.

Run from a repository's root as `home-units.py [--diff] [--session ID] [paths...]`. The paths are
headers or folders, the configured source tree when none is given. With `--diff` only the
declarations this turn wrote, or gave a new use, are printed: those whose declaration line, or a
line that uses them, is among the lines turn-scope.sh reports as added for the session.

A unit carries the facts a judge needs without opening a file:
- what the declaration is: its qualified name, kind, line and value
- its home: the header, its folder, the purpose its top comment states and the folder's other headers
- its users: every file that names it outside its header, the folder that holds all of them,
  whether they all sit in one layer (the top two folders, such as Modules/Editor) other than its
  home's, and whether the header itself uses it
- its relatives: other declarations that share a word of its name, the constants that hold the same
  value for what may be the same quantity, and the sibling headers whose subject its name carries"""

import json
import os
import re
import subprocess
import sys
import tomllib

HERE = os.path.dirname(os.path.abspath(__file__))

sys.path.insert(0, os.path.dirname(HERE))

from refactor.workspace import ROOT, beside, cxx_suffixes, declares

EXPORTED = re.compile(r'^\s*export\b\s*')
MODULE_PREAMBLE = re.compile(r'^\s*(?:export\s+)?(?:module|import)\b')
NAMESPACE = re.compile(r'^\s*namespace\s+([A-Za-z_][\w:]*)?\s*(\{)?')
RECORD = re.compile(r'^\s*(?:template\s*<[^>]*>\s*)?(struct|class|union)\s+(?:\[\[[^\]]*\]\]\s*)?([A-Za-z_]\w*)\b(?!\s*;)')
ENUM = re.compile(r'^\s*enum\s+(?:class\s+|struct\s+)?([A-Za-z_]\w*)')
CONSTANT = re.compile(r'^\s*(?:(?:inline|static|extern)\s+)*(?:constexpr|const)\s+(?:(?:inline|static|const)\s+)*'
                      r'([\w:<>,\s]+?[\s\*&]+)([A-Za-z_]\w*)\s*(?:\[[^\]]*\]\s*)?(?:=\s*([^;]+?)|\{([^;]*)\})\s*;')
FIELD = re.compile(r'^\s*(?:mutable\s+)?([A-Za-z_][\w:<>,\s]*?[\s\*&]+)([A-Za-z_]\w*)\s*(?:=\s*([^;]+?)|\{([^;]*)\})?\s*;')
FUNCTION = re.compile(r'^\s*(?:\[\[\w+\]\]\s*)?(?:(?:inline|static|constexpr|consteval)\s+)*'
                      r'(?!return\b|else\b|new\b|delete\b)[\w:<>,\*&\s]+?\s([A-Za-z_]\w*)\s*\([^;]*$')
MACRO = re.compile(r'^\s*#\s*define\s+([A-Za-z_]\w*)')
WORD = re.compile(r'[A-Z]?[a-z]+|[A-Z]+(?![a-z])|\d+')
KEYWORDS = {"return", "else", "if", "for", "while", "switch", "case", "using", "typedef", "friend",
            "public", "private", "protected", "operator", "delete", "default"}
GENERIC = {"minimum", "maximum", "default", "value", "values", "limit", "scale", "fallback", "max",
           "min", "number", "count", "per", "the", "kind", "info", "settings"}
ROLES = {"minimum": "minimum", "min": "minimum", "maximum": "maximum", "max": "maximum", "default": "default",
         "fallback": "fallback", "scale": "scale"}
SENTINELS = {"0", "1", "-1"}
RELATED_LIMIT = 8
USER_LIMIT = 12


def load_config():
    """The source tree and the folders searched for users, from refactor.toml."""
    for name in (".claude/refactor.local.toml", ".claude/refactor.toml", ".refactor.toml"):
        if os.path.isfile(name):
            with open(name, "rb") as handle:
                config = tomllib.load(handle)
            sources = config.get("sources", "Source")
            roots = config.get("gates", {}).get("roots") or config.get("edit_roots") or [sources]
            return sources, [root for root in roots if os.path.isdir(root)]
    sources = "Source" if os.path.isdir("Source") else "."
    return sources, [sources]


def project_path(rel):
    """A path as the workspace names it: relative to the project root."""
    return os.path.relpath(os.path.abspath(rel), ROOT)


def declares_file(rel):
    """Whether other files take their declarations from this one: a header, or a module unit
    whose module line names an interface or a partition."""
    return declares(project_path(rel))


def opens_export_block(code, following):
    """Whether a line's export keyword opens a block: a brace follows it, on its line or as the
    next thing in the file."""
    rest = code[EXPORTED.match(code).end():].strip()
    if rest:
        return rest.startswith("{")
    for later in following:
        if later.strip():
            return later.strip().startswith("{")
    return False


def files_under(paths, suffixes):
    """Every file with one of the suffixes under the given files and folders."""
    found = []
    for path in paths:
        if os.path.isfile(path):
            found.append(os.path.normpath(path))
            continue
        for folder, names, files in os.walk(path):
            names[:] = [name for name in names if not name.startswith(".") and name != "build"]
            found.extend(os.path.normpath(os.path.join(folder, name)) for name in files if name.endswith(suffixes))
    return sorted(set(found))


def code_only(line, state):
    """The line with comments and string contents removed; state carries an open block comment."""
    out = []
    index = 0
    while index < len(line):
        if state["comment"]:
            end = line.find("*/", index)
            if end < 0:
                return "".join(out)
            state["comment"] = False
            index = end + 2
            continue
        if line.startswith("//", index):
            break
        if line.startswith("/*", index):
            state["comment"] = True
            index += 2
            continue
        char = line[index]
        if char in "\"'":
            close = index + 1
            while close < len(line) and line[close] != char:
                close += 2 if line[close] == "\\" else 1
            out.append(char + char)
            index = close + 1
            continue
        out.append(char)
        index += 1
    return "".join(out)


def top_comment(lines):
    """The header's first block comment, joined into one paragraph, or none."""
    text = "\n".join(lines[:80])
    match = re.search(r'/\*(.*?)\*/', text, re.S)
    if not match:
        return "none"
    return " ".join(match.group(1).split()) or "none"


def scan_header(rel, lines):
    """Every declaration in a header with its scope: units (constants, enums, records, functions,
    macros) and fields, which only serve as relatives."""
    found = []
    stack = []
    pending = None
    state = {"comment": False}
    continued = False
    for number, raw in enumerate(lines, 1):
        if continued:
            continued = raw.rstrip().endswith("\\")
            continue
        continued = raw.rstrip().endswith("\\")
        code = code_only(raw, state)
        if MODULE_PREAMBLE.match(code):
            continue
        exported = EXPORTED.match(code)
        block = False
        if exported:
            block = opens_export_block(code, lines[number:])
            code = " " * exported.end() + code[exported.end():]
        owner_kinds = [kind for kind, _ in stack]
        at_scope = not owner_kinds or owner_kinds[-1] in ("namespace", "record")
        scope = [name for kind, name in stack if kind in ("namespace", "record") and name]
        records = sum(1 for kind, _ in stack if kind == "record")
        in_record = bool(owner_kinds) and owner_kinds[-1] == "record"
        opener = None
        macro = MACRO.match(code)
        if macro:
            found.append(declaration(rel, number, raw, "macro", macro.group(1), [], ""))
        elif at_scope:
            namespace = NAMESPACE.match(code)
            enum = ENUM.match(code)
            record = RECORD.match(code)
            constant = CONSTANT.match(code)
            if namespace:
                opener = ("namespace", namespace.group(1) or "")
            elif enum:
                opener = ("other", None)
                found.append(declaration(rel, number, raw, "enum", enum.group(1), scope, "", records))
            elif record and not code.rstrip().endswith(";"):
                opener = ("record", record.group(2))
                found.append(declaration(rel, number, raw, record.group(1), record.group(2), scope, "", records))
            elif constant:
                value = (constant.group(3) or constant.group(4) or "").strip()
                found.append(declaration(rel, number, raw, "constant", constant.group(2), scope, value, records))
            elif in_record and FIELD.match(code) and FIELD.match(code).group(2) not in KEYWORDS and "(" not in code:
                field = FIELD.match(code)
                value = (field.group(3) or field.group(4) or "").strip()
                found.append(declaration(rel, number, raw, "field", field.group(2), scope, value, records))
            elif FUNCTION.match(code) and FUNCTION.match(code).group(1) not in KEYWORDS:
                kind = "member function" if in_record else "function"
                found.append(declaration(rel, number, raw, kind, FUNCTION.match(code).group(1), scope, "", records))
        if block and at_scope and opener is None:
            opener = ("namespace", "")
        if opener and "{" not in code:
            pending = opener
            opener = None
        for char in code:
            if char == "{":
                if opener:
                    stack.append(opener)
                    opener = None
                elif pending:
                    stack.append(pending)
                    pending = None
                else:
                    stack.append(("other", None))
            elif char == "}" and stack:
                stack.pop()
        if code.strip().endswith(";"):
            pending = None
    seen = set()
    unique = []
    for entry in found:
        if (entry["kind"], entry["qualified"]) not in seen:
            seen.add((entry["kind"], entry["qualified"]))
            unique.append(entry)
    return unique


def declaration(rel, number, raw, kind, name, scope, value, records=0):
    return {
        "records": records,
        "file": rel,
        "line": number,
        "kind": kind,
        "name": name,
        "scope": list(scope),
        "qualified": "::".join(list(scope) + [name]),
        "text": raw.strip(),
        "value": value,
    }


def name_words(name):
    """The lower-case words of a camelCase or snake_case name, generic words left out."""
    words = {word.lower() for part in name.split("_") for word in WORD.findall(part)}
    return {word for word in words if len(word) >= 4 and word not in GENERIC}


def roles_of(name):
    """The role words of a constant's name: minimum, maximum, default, fallback or scale."""
    words = {word.lower() for part in name.split("_") for word in WORD.findall(part)}
    return {ROLES[word] for word in words if word in ROLES}


def same_quantity(entry, other):
    """Whether two constants with one value may stand for one quantity: the subject words of one name
    hold all of the other's, and their roles match or one is the scale and the other the maximum."""
    mine, theirs = name_words(entry["name"]), name_words(other["name"])
    if not mine or not theirs or not (mine <= theirs or theirs <= mine):
        return False
    roles = (roles_of(entry["name"]), roles_of(other["name"]))
    return roles[0] == roles[1] or set().union(*roles) == {"scale", "maximum"}


def subject_of(rel):
    """The words of a header's file name that say what it is about, such as traversal for TraversalInfo.h."""
    return name_words(os.path.splitext(os.path.basename(rel))[0])


def other_subjects(entry, headers):
    """Headers in the same folder whose subject a value's own name carries while its home's subject
    is absent from it, such as minimumTraversalTranspose in NodeInfo.h naming TraversalInfo.h."""
    if entry["kind"] not in ("constant", "function"):
        return []
    words = name_words(entry["name"])
    if words & subject_of(entry["file"]):
        return []
    folder = os.path.dirname(entry["file"])
    return [rel for rel in headers
            if rel != entry["file"] and os.path.dirname(rel) == folder and subject_of(rel) and subject_of(rel) <= words]


def normal_value(value):
    """A literal value in one spelling: no spaces, float suffix or trailing .0, so 100 and 100.0 match."""
    text = re.sub(r'\s+', "", value)
    if not re.fullmatch(r'[-+]?\d+(\.\d+)?[fFlLuU]*', text):
        return ""
    text = text.rstrip("fFlLuU")
    number = float(text)
    return repr(int(number)) if number == int(number) else repr(number)


def use_pattern(entry):
    """The regex that finds a use of the declaration outside its own header: Owner::name when it has
    an owner, the bare name otherwise."""
    name = re.escape(entry["name"])
    if entry["scope"] and entry["kind"] != "macro":
        return re.compile(r'\b%s::%s\b' % (re.escape(entry["scope"][-1]), name))
    return re.compile(r'(?<![\w:.>])%s\b' % name)


def sibling_sources(rel):
    """The implementing files beside a header, whose member definitions use the header's names
    unqualified."""
    return [os.path.relpath(os.path.join(ROOT, other)) for other in beside(project_path(rel))]


def uses_of(entry, texts):
    """{file: [line numbers]} of every line that names the declaration, its own line left out."""
    pattern = use_pattern(entry)
    bare = re.compile(r'(?<![\w])%s\b' % re.escape(entry["name"]))
    found = {}
    for rel, lines in texts.items():
        joined = texts_joined(rel, lines)
        if entry["name"] not in joined:
            continue
        local = rel == entry["file"] or rel in sibling_sources(entry["file"])
        rows = []
        for number, row in enumerate(lines, 1):
            if rel == entry["file"] and number == entry["line"]:
                continue
            if pattern.search(row) or (local and bare.search(row)):
                rows.append(number)
        if rows:
            found[rel] = rows
    return found


JOINED = {}


def texts_joined(rel, lines):
    if rel not in JOINED:
        JOINED[rel] = "\n".join(lines)
    return JOINED[rel]


def common_folder(files):
    """The deepest folder that holds every file, or an empty string when they share none."""
    folders = [os.path.dirname(rel).split(os.sep) for rel in files]
    shared = []
    for parts in zip(*folders):
        if len(set(parts)) != 1:
            break
        shared.append(parts[0])
    return os.sep.join(shared)


def layer_of(rel):
    """The top two folders of a path, such as Modules/Core: the library or root a file belongs to."""
    return os.sep.join(rel.split(os.sep)[:2])


def is_test(rel):
    return rel.split(os.sep)[0] in ("Tests", "tests", "test")


def unit_for(entry, users, index, header_texts, headers):
    home = entry["file"]
    home_folder = os.path.dirname(home)
    home_lines = users.get(home, [])
    outside = {rel: rows for rel, rows in users.items() if rel != home and rel not in sibling_sources(home)}
    code_users = sorted(rel for rel in outside if not is_test(rel))
    test_users = sorted(rel for rel in outside if is_test(rel))
    folder = common_folder(code_users) if code_users else ""
    if not code_users:
        narrower = "none: no code outside its header uses it"
    elif home_folder == folder or home_folder.startswith(folder + os.sep) or not folder:
        narrower = "none: its users span %s, which already holds its home" % (folder or "the whole tree")
    else:
        narrower = folder
    used_by_home = "yes, line %s" % ", ".join(str(n) for n in home_lines[:6]) if home_lines else "no"
    user_layers = {layer_of(rel) for rel in code_users}
    other_layer = "yes" if len(user_layers) == 1 and layer_of(home) not in user_layers and not home_lines else "no"
    words = name_words(entry["name"])
    related = sorted((other for other in index
                      if other is not entry and words & name_words(other["name"]) and other["kind"] != "member function"),
                     key=lambda other: (-len(words & name_words(other["name"])), other["kind"] not in ("field", "constant")))
    value = normal_value(entry["value"])
    same_value = [other for other in index
                  if other is not entry and value and value not in SENTINELS and other["kind"] == "constant" and not is_test(other["file"])
                  and normal_value(other["value"]) == value and same_quantity(entry, other)]
    siblings = sorted(name for name in os.listdir(home_folder or ".") if os.path.join(home_folder, name) != home and declares_file(os.path.join(home_folder, name)))
    user_lines = ["%s (%d lines)" % (rel, len(outside[rel])) for rel in code_users[:USER_LIMIT]]
    if len(code_users) > USER_LIMIT:
        user_lines.append("... and %d more" % (len(code_users) - USER_LIMIT))
    return {
        "id": "%s:%d %s" % (home, entry["line"], entry["qualified"]),
        "name": entry["qualified"],
        "kind": entry["kind"],
        "declaration": entry["text"],
        "home": home,
        "homeFolder": home_folder or ".",
        "headerPurpose": header_texts.get(home, "none"),
        "folderSiblings": ", ".join(siblings) or "none",
        "users": "\n".join(user_lines) or "none",
        "testUsers": ", ".join(test_users[:USER_LIMIT]) or "none",
        "usedByHome": used_by_home,
        "usersFolder": narrower,
        "otherSubject": ", ".join(other_subjects(entry, headers)) or "none",
        "nested": "yes" if entry["records"] else "no",
        "homeLayer": layer_of(home),
        "otherLayerOnly": other_layer,
        "related": "\n".join("%s (%s %s, %s:%d)%s" % (other["qualified"], other["kind"], other["text"][:90], other["file"], other["line"], "")
                             for other in related[:RELATED_LIMIT]) or "none",
        "sameValue": "\n".join("%s = %s (%s:%d)" % (other["qualified"], other["value"], other["file"], other["line"])
                               for other in same_value) or "none",
    }


def added_lines(session):
    """{(file, line)} of every line the turn added, as turn-scope.sh measures it."""
    proc = subprocess.run([os.path.join(HERE, "turn-scope.sh"), "--added", session], capture_output=True, text=True)
    found = set()
    for row in proc.stdout.split("\n"):
        rel, _, line = row.rpartition(":")
        if rel and line.isdigit():
            found.add((os.path.normpath(rel), int(line)))
    return found


def main(arguments):
    diff = "--diff" in arguments
    session = os.environ.get("TREEJEV_SESSION") or os.environ.get("CLAUDE_CODE_SESSION_ID") or "none"
    paths = []
    skip = False
    for position, word in enumerate(arguments):
        if skip:
            skip = False
            continue
        if word == "--session":
            session = arguments[position + 1]
            skip = True
        elif word != "--diff":
            paths.append(word)
    sources, roots = load_config()
    texts = {}
    for rel in files_under(roots or [sources], cxx_suffixes()):
        with open(rel, encoding="utf-8", errors="replace") as handle:
            texts[rel] = handle.read().split("\n")
    headers = [rel for rel in texts if declares_file(rel)]
    index = []
    header_texts = {}
    for rel in headers:
        index.extend(scan_header(rel, texts[rel]))
        header_texts[rel] = top_comment(texts[rel])
    wanted = {rel for rel in files_under([path for path in (paths or [sources]) if os.path.exists(path)], cxx_suffixes())
              if declares_file(rel)}
    candidates = [entry for entry in index if entry["file"] in wanted and entry["kind"] not in ("field", "member function")]
    added = added_lines(session) if diff else set()
    units = []
    for entry in candidates:
        users = uses_of(entry, texts)
        if diff:
            touched = (entry["file"], entry["line"]) in added or any(
                (rel, row) in added for rel, rows in users.items() for row in rows)
            if not touched:
                continue
        units.append(unit_for(entry, users, index, header_texts, headers))
    print(json.dumps(units, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
