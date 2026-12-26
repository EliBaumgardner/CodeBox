import hashlib
import json
import os
import subprocess
import tempfile
import unittest

CODEBOX = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TOOL = os.path.join(CODEBOX, "skills", "implement", "delegate-step.sh")
GUARD = os.path.join(CODEBOX, "bin", "delegate-guard.sh")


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


class OrchestratorWaitsForTheRun(unittest.TestCase):
    """A run compares the source and test folders before and after and blames its writer for every
    difference: a test the orchestrator adds meanwhile is put back and the run is rejected. So
    while a run is alive, the session that started it may not write into those folders."""

    def setUp(self):
        self.root = os.path.realpath(tempfile.mkdtemp(prefix="delegate-hold-"))
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="delegate-hold-tmp-"))
        write(os.path.join(self.root, "Source", "Pane.cpp"), "void Pane::paint()\n{\n}\n")
        write(os.path.join(self.root, "Tests", "PaneTests.cpp"), "TEST_CASE(\"paint\") {}\n")
        key = hashlib.sha1(self.root.encode()).hexdigest()[:16]
        self.lock = os.path.join(self.tmp, "codebox-delegate", "locks", key)

    def hold_lock(self, pid, run):
        write(os.path.join(self.lock, "owner"), "%d %s\n" % (pid, run))

    def guard(self, tool_input, delegate=None):
        env = dict(os.environ, CLAUDE_PROJECT_DIR=self.root, TMPDIR=self.tmp + "/", CODEBOX_EDIT_SOURCES="Source")
        env.pop("CODEBOX_DELEGATE", None)
        env.pop("CODEBOX_EDIT_SCOPE", None)
        if delegate is not None:
            env["CODEBOX_DELEGATE"] = delegate
        return subprocess.run(["bash", GUARD, "Tests"], cwd=self.root, env=env, capture_output=True, text=True,
                              input=json.dumps({"tool_input": tool_input})).stdout

    def test_holds_a_test_file_while_a_run_is_alive(self):
        self.hold_lock(os.getpid(), "20261225-140455-6537")
        held = self.guard({"file_path": os.path.join(self.root, "Tests", "PaneTests.cpp")})
        self.assertIn('"deny"', held)
        self.assertIn("20261225-140455-6537", held)

    def test_holds_a_source_file_and_a_writing_refactor_command_while_a_run_is_alive(self):
        self.hold_lock(os.getpid(), "20261225-140455-6537")
        self.assertIn('"deny"', self.guard({"file_path": "Source/Pane.cpp"}))
        self.assertIn('"deny"', self.guard({"command": "refactor.edit /tmp/batch.txt --note fix"}))

    def test_leaves_other_files_and_reading_commands_free_while_a_run_is_alive(self):
        self.hold_lock(os.getpid(), "20261225-140455-6537")
        self.assertEqual(self.guard({"file_path": os.path.join(self.root, ".claude", "notes", "log.md")}), "")
        self.assertEqual(self.guard({"file_path": "/tmp/elsewhere/Tests/PaneTests.cpp"}), "")
        self.assertEqual(self.guard({"command": "refactor.edit /tmp/batch.txt --dry-run"}), "")
        self.assertEqual(self.guard({"command": "git status --short Tests"}), "")

    def test_holds_nothing_once_the_run_has_exited_or_when_none_started(self):
        self.assertEqual(self.guard({"file_path": "Tests/PaneTests.cpp"}), "")
        dead = subprocess.Popen(["true"])
        dead.wait()
        self.hold_lock(dead.pid, "20261225-000000-1")
        self.assertEqual(self.guard({"file_path": "Tests/PaneTests.cpp"}), "")

    def test_the_run_s_own_writer_is_not_held_from_the_source_folder(self):
        self.hold_lock(os.getpid(), "20261225-140455-6537")
        self.assertEqual(self.guard({"file_path": "Source/Pane.cpp"}, delegate="20261225-140455-6537"), "")
        self.assertIn('"deny"', self.guard({"file_path": "Tests/PaneTests.cpp"}, delegate="20261225-140455-6537"))


if __name__ == "__main__":
    unittest.main()
