"""Exact-text edits across one or more files, applied all together or not at all, passed through
the same gates an Edit call meets and recorded for refactor.undo.

A batch is read from a file or from standard input in this form, one marker per line:

    @@@ Source/Audio/Foo.cpp
    <<<
    the text to find, exactly as the file holds it
    ===
    the text to put in its place
    >>>

Any number of `<<< ... >>>` pairs may follow one `@@@` line, and any number of `@@@` sections may
follow one another. Words after `<<<` change what a pair does, in any order:

    all      act on every copy instead of exactly one
    regex    the text before === is a Python regular expression (multiline), and the text after
             it may name its groups as \\1 or \\g<name>
    after    keep the text found, and put the new lines on the lines below the last line it
             touches
    before   keep the text found, and put the new lines on the lines above the first line it
             touches

Within a file the pairs apply in the order written, each to the text the previous one left."""

import json
import os
import re
import subprocess
import sys
import tempfile

from ..workspace import ROOT, SOURCES, Refusal, current_session, gate, read

FILE_MARK = "@@@ "
OLD_MARK = "<<<"
OLD_WORDS = ("all", "regex", "after", "before")
NEW_MARK = "==="
END_MARK = ">>>"


class Replacement:
    """One replacement: the file, the text or pattern found, the text put back, whether every
    copy is acted on, whether the old text is a regular expression, where the new text goes
    (replace, after or before), and the line of the batch it was written on, for refusals to
    point at. found and put hold what it actually matched and wrote, for the pre-edit gate."""

    def __init__(self, rel, old, new, words, written_at):
        self.rel = rel
        self.old = old
        self.new = new
        self.every = "all" in words
        self.regex = "regex" in words
        self.placement = "replace"
        if "after" in words:
            self.placement = "after"
        if "before" in words:
            self.placement = "before"
        self.written_at = written_at
        self.found = []
        self.put = []


def project_path(written):
    """The project-relative path a batch names, refused when it lies outside or does not exist."""
    candidate = written.strip()
    if os.path.isabs(candidate):
        candidate = os.path.relpath(candidate, ROOT)
    if candidate.startswith(os.pardir):
        raise Refusal("%s is outside the project" % written.strip())
    if not os.path.isfile(os.path.join(ROOT, candidate)):
        raise Refusal("%s does not exist - refactor.edit changes files, it does not create them"
                      % candidate)
    return candidate


def opening_words(line, number):
    """The words after a `<<<` line's marker, or None when the line does not open a pair -
    refused when a word is unknown or when after and before are both given."""
    parts = line.split()
    if not parts or parts[0] != OLD_MARK:
        return None
    words = parts[1:]
    unknown = [word for word in words if word not in OLD_WORDS]
    if unknown:
        raise Refusal("batch line %d opens a pair with %s - the words after <<< are %s"
                      % (number, " ".join(unknown), ", ".join(OLD_WORDS)))
    if "after" in words and "before" in words:
        raise Refusal("batch line %d asks for both after and before - a pair puts its new text "
                      "on one side" % number)
    return words


def parse_batch(text):
    """The replacements a batch spells out, in the order written, refused at the first line that
    breaks the form."""
    lines = text.split("\n")
    found = []
    rel = None
    state = "between"
    old, new, words, opened_at = [], [], [], 0
    for number, line in enumerate(lines, 1):
        if state == "between":
            if line.startswith(FILE_MARK):
                rel = project_path(line[len(FILE_MARK):])
            elif opening_words(line, number) is not None:
                if rel is None:
                    raise Refusal("batch line %d opens a replacement before any @@@ <file> line"
                                  % number)
                state, old, new = "old", [], []
                words = opening_words(line, number)
                opened_at = number
            elif line.strip():
                raise Refusal("batch line %d is outside any <<< ... >>> pair: %s" % (number, line))
        elif state == "old":
            if line.rstrip() == NEW_MARK:
                state = "new"
            else:
                old.append(line)
        elif line.rstrip() == END_MARK:
            if not "".join(old).strip():
                raise Refusal("the replacement opened on batch line %d finds nothing - the text "
                              "before === is empty" % opened_at)
            found.append(Replacement(rel, "\n".join(old), "\n".join(new), words, opened_at))
            state = "between"
        else:
            new.append(line)
    if state != "between":
        raise Refusal("the replacement opened on batch line %d is never closed with >>>" % opened_at)
    if not found:
        raise Refusal("the batch holds no replacements")
    return found


def near_misses(text, old):
    """Where the first line of the missing text does appear, trimmed, so a refusal can say whether
    the text is gone or only differs in whitespace or in a line further down."""
    first = next((line.strip() for line in old.split("\n") if line.strip()), "")
    return [number for number, line in enumerate(text.split("\n"), 1)
            if first and line.strip() == first]


def matches(item, text, where):
    """(start, end, text put back) for each place the item's old text matches, in file order -
    refused when the regular expression does not compile or a match is empty."""
    if not item.regex:
        spans = []
        start = text.find(item.old)
        while start != -1:
            spans.append((start, start + len(item.old), item.new))
            start = text.find(item.old, start + len(item.old))
        return spans
    try:
        pattern = re.compile(item.old, re.MULTILINE)
    except re.error as error:
        raise Refusal("%s holds a regular expression that does not compile: %s" % (where, error))
    spans = []
    for match in pattern.finditer(text):
        if match.start() == match.end():
            raise Refusal("%s matches empty text at offset %d - anchor it on something the file "
                          "holds" % (where, match.start()))
        try:
            spans.append((match.start(), match.end(), match.expand(item.new)))
        except (re.error, IndexError) as error:
            raise Refusal("%s names a group its expression lacks: %s" % (where, error))
    return spans


def placed(item, text, spans):
    """The text with the item's new text put at every span - in place of it, or on the lines
    below or above it - working from the last span back so earlier offsets stay true."""
    for start, end, new in reversed(spans):
        low, high = start, end
        if item.placement == "after":
            high = text.find("\n", end - 1)
            if high == -1:
                high = len(text)
        if item.placement == "before":
            low = text.rfind("\n", 0, start) + 1
        segment = text[low:high]
        written = new
        if item.placement == "after":
            written = segment + "\n" + new
        if item.placement == "before":
            written = new + "\n" + segment
        text = text[:low] + written + text[high:]
        item.found.insert(0, segment)
        item.put.insert(0, written)
    return text


def apply_replacements(replacements):
    """{file: new text} with every replacement applied in order, refused - naming the pair - when
    a text is missing, or found more than once without `all`, or changes nothing."""
    texts = {}
    for item in replacements:
        if item.rel not in texts:
            texts[item.rel] = read(item.rel)
        text = texts[item.rel]
        where = "the replacement on batch line %d (%s)" % (item.written_at, item.rel)
        if item.placement == "replace" and not item.regex and item.old == item.new:
            raise Refusal("%s would change nothing - its two texts are the same" % where)
        if item.placement != "replace" and not item.new.strip():
            raise Refusal("%s inserts nothing - the text after === is empty" % where)
        spans = matches(item, text, where)
        count = len(spans)
        if count == 0:
            hint = ""
            lines = []
            if not item.regex:
                lines = near_misses(text, item.old)
            if lines:
                hint = " - its first line does appear, at line %s, so a later line or the " \
                       "whitespace differs" % ", ".join(str(n) for n in lines[:5])
            raise Refusal("%s finds no copy of its text%s" % (where, hint))
        if count > 1 and not item.every:
            raise Refusal("%s finds %d copies of its text - widen it until it is unique, or open "
                          "it with '<<< all' to act on every copy" % (where, count))
        result = placed(item, text, spans)
        if result == text:
            raise Refusal("%s would change nothing - every match is already what it writes"
                          % where)
        texts[item.rel] = result
    return texts


def is_source(rel):
    """Whether the gates that guard Source/ C++ apply to the file."""
    return rel.startswith(SOURCES + os.sep) and rel.endswith((".cpp", ".h"))


def transcript_path(session):
    """The transcript Claude Code keeps for the session, which the deep-mode gate reads."""
    folder = re.sub(r"[^A-Za-z0-9]", "-", os.path.realpath(ROOT))
    return os.path.expanduser(os.path.join("~/.claude/projects", folder, session + ".jsonl"))


def denial(output):
    """The reason a PreToolUse hook gave for denying, or None when it let the edit through.

    The hooks print one JSON object, pretty-printed by jq across several lines, or nothing."""
    try:
        decision = json.loads(output)
    except ValueError:
        return None
    if not isinstance(decision, dict):
        return None
    specific = decision.get("hookSpecificOutput", {})
    if specific.get("permissionDecision") == "deny":
        return specific.get("permissionDecisionReason", "denied")
    return None


def pre_edit_gates(replacements, edits):
    """Run each Source/ replacement past the PreToolUse gate an Edit call meets - the
    extraction and decapsulation gate - refused if it denies.

    The gate judges the batch as a whole: it is handed the files as the batch leaves them, so a
    definition removed together with its last call sites is not refused for callers the same
    batch rewrites."""
    with tempfile.TemporaryDirectory(prefix="refactor-batch-") as overlay:
        for rel, text in edits.items():
            path = os.path.join(overlay, rel)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w") as fh:
                fh.write(text)
        run_pre_edit_gates(replacements, overlay)


def run_pre_edit_gates(replacements, overlay):
    """Each Source/ replacement past refactor-gate.sh, with the batch's result in `overlay`."""
    session = current_session() or ""
    environment = dict(os.environ, REFACTOR_GATE_OVERLAY=overlay)
    for item in replacements:
        if not is_source(item.rel):
            continue
        payload = {"session_id": session or "unknown",
                   "transcript_path": transcript_path(session) if session else "",
                   "tool_name": "Edit",
                   "tool_input": {"file_path": os.path.join(ROOT, item.rel),
                                  "old_string": "\n".join(item.found),
                                  "new_string": "\n".join(item.put)}}
        for check in (["refactor-gate.sh"],):
            script = gate(check[0])
            if script is None:
                continue
            proc = subprocess.run([script] + check[1:], cwd=ROOT, env=environment,
                                  input=json.dumps(payload), capture_output=True, text=True)
            reason = denial(proc.stdout)
            if reason is not None:
                raise Refusal("%s denied the replacement on batch line %d (%s):\n%s"
                              % (check[0], item.written_at, item.rel, reason))


def post_edit_reports(paths):
    """What repeat-check.sh says about the Source/ files the batch rewrote -
    the report an Edit call adds beside design-rules.sh and readability.sh."""
    notes = []
    sources = [rel for rel in paths if is_source(rel)]
    script = gate("repeat-check.sh")
    if sources and script is not None:
        proc = subprocess.run([script, "--files"] + sources,
                              cwd=ROOT, capture_output=True, text=True)
        if proc.stdout.strip():
            notes.append(proc.stdout.strip())
    return notes


def read_batch(source):
    """The batch text, from the named file or, given none or '-', from standard input."""
    if source in (None, "-"):
        if sys.stdin.isatty():
            raise Refusal("refactor.edit reads its batch from a file or from standard input - "
                          "pipe one in, for example with a quoted heredoc")
        return sys.stdin.read()
    with open(source) as fh:
        return fh.read()


def cmd_edit(opts):
    """({file: new text}, note) for the batch, after it has passed the pre-edit gates."""
    replacements = parse_batch(read_batch(opts.batch))
    edits = apply_replacements(replacements)
    pre_edit_gates(replacements, edits)
    files = len(edits)
    note = "applied %d replacement(s) across %d file(s)" % (len(replacements), files)
    if opts.note:
        note = "%s - %s" % (note, opts.note)
    return edits, note
