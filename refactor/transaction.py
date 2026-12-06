"""Atomic edit transactions: backup/restore, formatting, build verification, and post-edit gates."""

from dataclasses import dataclass
import os
import shutil
import subprocess
import sys
import tempfile

from refactor.editing.batch_edit import is_source, post_edit_reports
from refactor.editing.cxx_format import format_changed
from refactor.history import line_summary, record_history
from refactor.workspace import BUILD_DIR, ROOT, build_targets, gate, read, write


@dataclass(frozen=True)
class EditPolicy:
    format_changed: bool = True
    allow_gates: bool = True
    post_edit_reports: bool = False


EDIT_POLICIES = {
    "edit": EditPolicy(format_changed=False, allow_gates=True, post_edit_reports=True),
    "rewrite": EditPolicy(format_changed=False, allow_gates=True),
    "order": EditPolicy(format_changed=False, allow_gates=True),
    "replace": EditPolicy(format_changed=False, allow_gates=True),
    "const_exper": EditPolicy(format_changed=True, allow_gates=False),
    "constexpr": EditPolicy(format_changed=True, allow_gates=False),
}


def backup(paths):
    """Copy every file about to be rewritten, so a failed build can put them all back."""
    tmp = tempfile.mkdtemp(prefix="refactor-")
    saved = {}
    for rel in paths:
        dst = os.path.join(tmp, rel.replace("/", "__"))
        shutil.copy2(os.path.join(ROOT, rel), dst)
        saved[rel] = dst
    return tmp, saved


def restore(saved):
    """Put the originals back, stamped now so the next build recompiles them."""
    for rel, dst in saved.items():
        live = os.path.join(ROOT, rel)
        shutil.copy2(dst, live)
        os.utime(live, None)


def verify(paths, do_build):
    """Build the project's build target, and the test targets of any test tree rewritten."""
    if not do_build:
        return True, "build skipped (--no-build)"
    targets = build_targets(paths)
    if not targets:
        return True, "no build_target configured, so nothing was built"
    proc = subprocess.run(
        ["cmake", "--build", BUILD_DIR, "--target"] + targets,
        cwd=ROOT, capture_output=True, text=True)
    if proc.returncode != 0:
        lines = (proc.stdout + proc.stderr).strip().split("\n")
        errors = [i for i, line in enumerate(lines) if "error:" in line or "FAILED:" in line]
        if not errors:
            return False, "\n".join(lines[-25:])
        shown = sorted({j for i in errors[:8] for j in range(i, min(i + 4, len(lines)))})
        return False, "\n".join(lines[j] for j in shown)
    return True, "%s link" % ", ".join(targets)


def run_gates(paths):
    """Run the project's design-rule and readability gates on the rewritten source files."""
    notes = []
    for name in ("design-rules.sh", "readability.sh"):
        script = gate(name)
        if script is None:
            continue
        for rel in paths:
            if not is_source(rel):
                continue
            proc = subprocess.run([script, "--file", rel],
                                  cwd=ROOT, capture_output=True, text=True)
            if proc.returncode != 0:
                notes.append(proc.stdout.strip())
    return notes


def apply_edits(edits, note, opts):
    """Write the edits, verify them, and restore every file when the build rejects them."""
    policy = EDIT_POLICIES.get(opts.cmd, EditPolicy())
    paths = sorted(edits)
    before = {rel: read(rel) for rel in paths}
    notes = []
    if policy.format_changed:
        for rel in paths:
            edits[rel], declined = format_changed(rel, before[rel], edits[rel])
            if declined is not None:
                notes.append(declined)
    if opts.dry_run:
        print("refactor: %s" % note)
        for rel in paths:
            print("  would rewrite %s  %s" % (rel, line_summary(before[rel], edits[rel])))
        return 0

    _, saved = backup(paths)
    for rel in paths:
        write(rel, edits[rel])

    ok, detail = verify(paths, not opts.no_build)
    if not ok:
        restore(saved)
        print("refactor: %s, but the build failed - files restored" % note, file=sys.stderr)
        print(detail, file=sys.stderr)
        return 1

    record_history(opts.cmd, note, before, edits)
    for text in notes:
        print("refactor: %s" % text, file=sys.stderr)
    print("refactor: %s" % note)
    for rel in paths:
        print("  rewrote %s  %s" % (rel, line_summary(before[rel], edits[rel])))
    print("refactor: %s" % detail)
    if policy.post_edit_reports:
        for text in post_edit_reports(paths):
            print(text)
    if opts.gates and policy.allow_gates:
        for text in run_gates([rel for rel in paths if is_source(rel)]):
            print(text)
    return 0
