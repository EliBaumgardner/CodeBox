#!/usr/bin/env python3
"""Deny a Bash command that writes into the project's guarded folders by hand - a Python, Perl,
Ruby or Node script, sed -i, a shell redirect or tee, or a copy or move - so the edit goes through
the refactor.* commands or the Edit and Write tools, which run the gates and record undo history.

Run as a pre-tool route check: the hook payload arrives on standard input and the guarded folders
are the arguments (Source when none are given). It prints a PreToolUse deny, or nothing."""

import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from refactor.workspace import CONFIG_NAMES, guess_sources, load_config

LITERAL = re.compile(r"""(?:[rbfRBF]{0,2})("[^"\n]*"|'[^'\n]*')""")
INTERPRETER = re.compile(r"\b(python3?|perl|ruby|node)\b")
WRITE_TARGETS = (
    re.compile(r"""\bopen\(\s*([^,()]+(?:\([^()]*\))?[^,()]*?)\s*,\s*[rbfRBF]?['"](?:w|a|x|r\+|w\+|a\+)b?['"]"""),
    re.compile(r"""((?:[\w.]+\([^()]*\)|[\w.]+))\.write_(?:text|bytes)\("""),
    re.compile(r"""\b(?:os\.replace|os\.rename|shutil\.copy\w*|shutil\.move)\([^,]+,\s*([^)]+)\)"""),
    re.compile(r"""\bwriteFileSync\(\s*([^,]+),"""),
)
COPY = re.compile(r"(?<!git )(?<![\w.-])(cp|mv|install|rsync|ln)\s+([^|;&\n]+)")
SED = re.compile(r"(?<![\w.-])(sed|gsed|perl)\s+((?:[^|;&\n]*\s)?(?:-i|-pi|--in-place)\b[^|;&\n]*)")
REDIRECT = re.compile(r"(?<![<>0-9&])>>?\|?\s*([^\s;&|<>()]+)")
TEE = re.compile(r"\btee\s+(?:-a\s+)?([^\s;&|<>()]+)")
CD = re.compile(r"""(?:^|[;&|]\s*|\n)\s*cd\s+("[^"]+"|'[^']+'|[^\s;&|]+)""")

REASON = """This command writes into %s with %s, which skips the gates an edit owes. Edits there \
go through the refactor.* commands or the Edit and Write tools, so the design-rule, readability \
and refactor gates run and refactor.undo can put them back:
  refactor.edit      exact text, all or none across files; '<<< all' for every copy, '<<< regex' \
for a pattern with groups, '<<< after' / '<<< before' to insert lines beside an anchor, --build \
to build and restore every file on failure
  refactor.rewrite   one syntax shape rewritten at many sites
  refactor.encap / refactor.decap / refactor.replace   extract, inline, rename
  refactor.order     definition order
  Write              a new file"""


HEREDOC = re.compile(r"""<<-?\s*['"]?(\w+)['"]?[^\n]*\n""")


def guarded_folders(repository):
    """The folders another repository than the project guards: the edit_roots its refactor.toml
    names, else its guessed source tree and Tests."""
    for name in CONFIG_NAMES:
        if os.path.isfile(os.path.join(repository, name)):
            return load_config(os.path.join(repository, name))["edit_roots"]
    return [guess_sources(repository), "Tests"]


def shell_view(text, keep_quoted):
    """The command as the shell splits it, offsets kept: heredoc bodies blanked, and inside quotes
    either the separators and redirects neutralised, so a quoted sed script holding ; or > cannot
    end a command early or pose as a redirect, or - when quoted text is not kept - every
    character blanked, so the words a sed script spells are not read as its files."""
    view = list(text)
    for match in HEREDOC.finditer(text):
        close = re.search(r"(?m)^\s*%s\s*$" % re.escape(match.group(1)), text[match.end():])
        stop = len(text)
        if close:
            stop = match.end() + close.start()
        for index in range(match.end(), stop):
            if view[index] != "\n":
                view[index] = " "
    quote = None
    for index, character in enumerate(view):
        if quote is None and character in "'\"":
            quote = character
        elif character == quote:
            quote = None
        elif quote is not None and not keep_quoted:
            view[index] = " "
        elif quote is not None and character in "|;&<>\n":
            view[index] = "_"
    return "".join(view)


class Command:
    """One Bash command as the guard reads it: its text, its shell view with quoted text kept and
    with it blanked, the project root, the directory each cd in it moves to (None when the guard
    cannot tell), the folders it may not write into by hand, and the guarded folders of the
    repository the last guarded path it found lies in, for the deny message."""

    def __init__(self, text, root, folders, start=None):
        self.text = text
        self.view = shell_view(text, True)
        self.bare = shell_view(text, False)
        self.root = os.path.normpath(root)
        self.folders = folders
        self.cds = []
        here = os.path.normpath(start or root)
        for match in CD.finditer(self.view):
            target = os.path.expanduser(match.group(1).strip("\"'"))
            if "$" in target or here is None:
                here = None
            else:
                here = os.path.normpath(os.path.join(here, target))
            self.cds.append((match.start(), here))
        self.start = os.path.normpath(start or root)
        self.hit = folders

    def guarded(self, word, at):
        """Whether a path written at an offset of the command lands in a guarded folder of the
        repository it lies in - the project's, or any other a turn reaches into - a relative one
        resolving against the directory the last cd before it moved to."""
        path = os.path.expanduser(word.strip("\"'"))
        here = self.start
        for offset, directory in self.cds:
            if offset < at:
                here = directory
        if "$" in path:
            return False
        if not os.path.isabs(path):
            if here is None:
                return False
            path = os.path.join(here, path)
        path = os.path.normpath(path)
        repository = os.path.dirname(path)
        while repository != os.path.dirname(repository):
            markers = (".git", os.path.join(".claude", "refactor.toml"), ".refactor.toml")
            if any(os.path.exists(os.path.join(repository, marker)) for marker in markers):
                break
            repository = os.path.dirname(repository)
        if repository == os.path.dirname(repository):
            return False
        folders = self.folders
        if repository != self.root:
            folders = guarded_folders(repository)
        relative = path[len(repository) + 1:]
        inside = relative.split(os.sep)[0] in folders
        if inside and repository != self.root:
            self.hit = [os.path.join(repository, folder) for folder in folders]
        elif inside:
            self.hit = folders
        return inside

    def guarded_text(self, text, at):
        """Whether any string literal or bare word in a stretch of script, written at an offset of
        the command, names a guarded path."""
        literals = [match.group(1)[1:-1] for match in LITERAL.finditer(text)]
        words = [word for word in re.findall(r"[\w./~-]+", text) if "/" in word]
        return any(self.guarded(word, at) for word in literals + words if word)


def binding_text(script, start):
    """The right-hand side of an assignment that starts at an offset - to the end of its line, or
    on through the lines until every bracket it opens is closed."""
    depth = 0
    for index in range(start, len(script)):
        character = script[index]
        if character in "([{":
            depth += 1
        elif character in ")]}":
            depth -= 1
        elif character == "\n" and depth <= 0:
            return script[start:index]
    return script[start:]


def resolved(command, script, expression, at, depth=0):
    """Whether a script's write target names a guarded path - read directly when it holds a
    literal, or through what binds each name in it: assignments, for loops, and the calls that
    pass a function its parameters, three levels deep."""
    if command.guarded_text(expression, at):
        return True
    if depth > 2:
        return False
    bindings = []
    for name in set(re.findall(r"\b[A-Za-z_]\w*\b", expression)):
        for match in re.finditer(r"(?m)^\s*%s\s*=\s*" % re.escape(name), script):
            bindings.append(binding_text(script, match.end()))
        for match in re.finditer(r"\bfor\s+([^:\n]*?)\s+in\s+", script):
            if name in re.findall(r"\w+", match.group(1)):
                bindings.append(binding_text(script, match.end()))
        for function, parameters in re.findall(r"\bdef\s+(\w+)\(([^)]*)\)", script):
            if name in re.findall(r"\w+", parameters):
                bindings += re.findall(r"(?<!def )\b%s\(([^\n]*)" % re.escape(function), script)
    return any(resolved(command, script, bound, at, depth + 1) for bound in bindings)


def finding(command):
    """How the command writes into a guarded folder by hand, or None when it does not."""
    lead = re.sub(r"^\s*(?:cd\s+\S+\s*&&\s*)*", "", command.text)
    if re.match(r"refactor\.", lead):
        return None
    interpreter = INTERPRETER.search(command.text)
    if interpreter:
        for pattern in WRITE_TARGETS:
            for match in pattern.finditer(command.text):
                if resolved(command, command.text, match.group(1), interpreter.start()):
                    return "a %s script" % interpreter.group(1)
    for match in SED.finditer(command.view):
        files = command.bare[match.start(2):match.end(2)].split()
        if any(command.guarded(word, match.start()) for word in files):
            return "%s in place" % match.group(1)
    for match in REDIRECT.finditer(command.view):
        if command.guarded(match.group(1), match.start()):
            return "a shell redirect"
    for match in TEE.finditer(command.view):
        if command.guarded(match.group(1), match.start()):
            return "tee"
    for match in COPY.finditer(command.view):
        words = [word for word in match.group(2).split() if not word.startswith("-")]
        if len(words) < 2 or not command.guarded(words[-1], match.start()):
            continue
        if not all(command.guarded(word, match.start()) for word in words[:-1]):
            return match.group(1)
    return None


def main():
    """Read the hook payload, and print a deny when the command writes a guarded folder by hand."""
    try:
        payload = json.load(sys.stdin)
    except ValueError:
        return 0
    text = payload.get("tool_input", {}).get("command", "")
    root = os.environ.get("CLAUDE_PROJECT_DIR") or payload.get("cwd") or os.getcwd()
    start = payload.get("cwd") or root
    folders = sys.argv[1:] or ["Source"]
    command = Command(text, root, folders, start)
    how = finding(command)
    if how is None:
        return 0
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": "PreToolUse",
        "permissionDecision": "deny",
        "permissionDecisionReason": REASON % (", ".join(f + "/" for f in command.hit), how)}}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
