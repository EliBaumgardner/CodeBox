import hashlib
import os
import subprocess
import tempfile
import unittest

CODEBOX = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TOOL = os.path.join(CODEBOX, "skills", "implement", "delegate-step.sh")


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)


class OneRunPerWorkingTree(unittest.TestCase):
    """A delegated run snapshots, guards and restores the whole source and test folders, so a
    second run in the same working tree must not start while the first one is alive."""

    def setUp(self):
        self.root = os.path.realpath(tempfile.mkdtemp(prefix="delegate-lock-"))
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="delegate-lock-tmp-"))
        write(os.path.join(self.root, ".claude", "research.toml"), "[pipeline]\nimplement_writer = \"\"\n")
        write(os.path.join(self.root, "Source", "Pane.cpp"), "void Pane::paint()\n{\n}\n")
        write(os.path.join(self.root, "Tests", "PaneTests.cpp"), "TEST_CASE(\"paint\") {}\n")
        self.brief = os.path.join(self.tmp, "brief.md")
        write(self.brief, "Goal: nothing\n")
        subprocess.run(["git", "init", "-q", self.root], check=True)
        key = hashlib.sha1(self.root.encode()).hexdigest()[:16]
        self.lock = os.path.join(self.tmp, "codebox-delegate", "locks", key)

    def run_tool(self):
        env = dict(os.environ, CLAUDE_PROJECT_DIR=self.root, TMPDIR=self.tmp + "/")
        return subprocess.run(["bash", TOOL, self.brief], cwd=self.root, env=env,
                              capture_output=True, text=True)

    def hold_lock(self, pid, run):
        write(os.path.join(self.lock, "owner"), "%d %s\n" % (pid, run))

    def test_refuses_while_another_run_is_alive(self):
        self.hold_lock(os.getpid(), "20261122-191715-7568")
        result = self.run_tool()
        self.assertEqual(result.returncode, 4, result.stderr)
        self.assertIn("20261122-191715-7568", result.stderr)
        self.assertTrue(os.path.isdir(self.lock))

    def test_takes_over_a_lock_whose_run_has_exited(self):
        dead = subprocess.Popen(["true"])
        dead.wait()
        self.hold_lock(dead.pid, "20261122-000000-1")
        result = self.run_tool()
        self.assertNotEqual(result.returncode, 4, result.stderr)
        self.assertIn("delegation is off", result.stderr)

    def test_releases_its_lock_when_it_exits(self):
        result = self.run_tool()
        self.assertIn("delegation is off", result.stderr)
        self.assertFalse(os.path.exists(self.lock))


if __name__ == "__main__":
    unittest.main()
