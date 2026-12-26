"""Exercise the real analyst runner with a local worker and a concurrently edited project."""

import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

RUNNER = Path(__file__).resolve().parents[2] / "skills/analyst/run-analyst.sh"
WORKER = """#!/bin/bash
set -e
if [ "$CASE" = concurrent ]; then
    touch "$OUT/started"
    for ((i=0;i<200;i++)); do [ -f "$OUT/edited" ] && break; sleep .05; done
fi
if [ "$CASE" = write ] || [ "$CASE" = correction ]; then
    if [ "$CASE" = correction ] && [ ! -e "$OUT/findings.md" ]; then
        echo incomplete > "$OUT/findings.md"
        exit 0
    fi
    echo changed >> sample.cpp
fi
touch build/output
cat > "$OUT/findings.md" <<'END'
## Claims
- sample.cpp:1 - starts. quote: "start();" (verified)
## Coverage
Read the file.
## Open
None.
END
"""


@unittest.skipUnless(Path("/usr/bin/sandbox-exec").exists(), "macOS profile")
class AnalystGuard(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.temp = Path(directory.name).resolve()
        self.out = self.temp / "scratch"
        self.root = self.temp / "project"
        for folder in [".claude", ".analyst", "build"]:
            (self.root / folder).mkdir(parents=True)
        (self.root / ".claude/research.toml").write_text(
            'build_dir = "build"\n[pipeline]\nanalyst = "agy"\nanalyst_model = "fixture"\n')
        (self.root / ".analyst/profile.md").write_text("Test project")
        self.source = self.root / "sample.cpp"
        self.source.write_text("start();\n")
        for command in (["init", "-q"], ["add", "."], ["-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                                                     "-c", "commit.gpgsign=false", "commit", "-qm", "initial"]):
            subprocess.run(["git", *command], cwd=self.root, capture_output=True, check=True)
        worker = self.temp / "agy"
        worker.write_text(WORKER)
        worker.chmod(0o700)

    def run_case(self, case):
        env = dict(os.environ, PATH=str(self.temp) + os.pathsep + os.environ["PATH"],
                   CLAUDE_PROJECT_DIR=str(self.root), CASE=case, OUT=str(self.out),
                   XDG_STATE_HOME=str(self.temp / "state"))
        proc = subprocess.Popen([str(RUNNER), "--out", str(self.out), "--brief", "inquiry", "Read sample.cpp."],
                                cwd=self.root, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        if case == "concurrent":
            for _ in range(200):
                if (self.out / "started").exists():
                    break
                time.sleep(.05)
            (self.root / ".claude/design-rules.md").write_text("owner edit")
            (self.root / "unrelated.h").write_text("owner edit")
            (self.out / "edited").touch()
        output = proc.communicate(timeout=30)[0]
        return proc.returncode, output

    def test_concurrent_editor_does_not_get_attributed_to_worker(self):
        status, log = self.run_case("concurrent")
        self.assertEqual(status, 0, log)
        self.assertTrue((self.root / "build/output").exists())
        self.assertEqual((self.root / "unrelated.h").read_text(), "owner edit")
        self.assertIn("changed during", log)

    def test_worker_cannot_write_to_previously_modified_file(self):
        self.source.write_text("start();\nlocal();\n")
        status, log = self.run_case("write")
        self.assertNotEqual(status, 0, log)
        self.assertEqual(self.source.read_text(), "start();\nlocal();\n")

    def test_correction_is_protected(self):
        status, log = self.run_case("correction")
        self.assertNotEqual(status, 0, log)
        self.assertTrue((self.out / "run/analyze-correction.log").is_file())
        self.assertEqual(self.source.read_text(), "start();\n")
