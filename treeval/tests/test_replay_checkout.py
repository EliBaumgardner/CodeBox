import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from treeval import githubsink, replay, worktree


def git(folder, *args):
    return subprocess.check_output(["git", "-C", str(folder), *args], text=True).strip()


class ReplayCheckout(unittest.TestCase):
    def test_session_has_private_scratch_space_outside_the_checkout(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            registry = root / "plugins.json"
            registry.write_text("{}")
            args = SimpleNamespace(arm="current", submodules=False, model="test", timeout=10)
            task = {"id": "test", "index": 1, "prompt": "test"}

            def prepare(settings, source, task, attempt, submodules):
                checkout = attempt / "project"
                checkout.mkdir()
                return checkout, ""

            def launch(command, cwd, env, **kwargs):
                scratch = Path(command[command.index("--add-dir") + 1])
                self.assertEqual(scratch, Path(env["TMPDIR"]))
                self.assertEqual(scratch.parent, cwd.parent)
                self.assertNotEqual(scratch, cwd)
                self.assertEqual(scratch.stat().st_mode & 0o077, 0)
                (scratch / "draft.md").write_text("draft")
                return subprocess.CompletedProcess(command, 1, json.dumps({"is_error": True, "result": str(scratch)}))

            with patch.object(replay, "setup_of", return_value={}), patch.object(replay, "prepared_worktree", prepare), \
                 patch.object(replay.snapshot, "working_tree", return_value={}), patch.object(replay, "PLUGINS_FILE", registry), \
                 patch.object(replay, "replay_settings", return_value="{}"), patch.object(replay.subprocess, "run", launch):
                result = replay.replay_once({}, root, task, args, [], root)
            self.assertEqual(Path(result["error"]).name, "scratchpad")
            self.assertFalse(Path(result["error"]).exists())

    def test_only_recorded_history_and_the_saved_patch_are_visible(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / "project"
            root.mkdir()
            git(root, "init", "-q", "-b", "main")
            file = root / "example"

            def commit(text):
                file.write_text(text + "\n")
                git(root, "add", "example")
                git(root, "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                    "-c", "commit.gpgsign=false", "commit", "-qm", text)
                return git(root, "rev-parse", "HEAD")

            parent = commit("parent")
            head = commit("recorded")
            file.write_text("local change\n")
            saved = subprocess.check_output(["git", "-C", str(root), "diff", "--binary"])
            later = commit("later")
            git(root, "tag", "after")
            task = {"head": head, "patch": githubsink.blob_sha(saved)}
            with patch.object(worktree.githubsink, "read_file", return_value=saved):
                copy, error = worktree.prepared_worktree({}, root, task, Path(folder) / "attempt", False)
            self.assertFalse(error)
            self.assertEqual((copy / "example").read_text(), "local change\n")
            self.assertEqual(git(copy, "rev-parse", "HEAD"), head)
            self.assertEqual(git(copy, "rev-list", "--all", "HEAD").splitlines(), [head, parent])
            self.assertNotEqual(subprocess.run(["git", "-C", str(copy), "cat-file", "-e", later],
                                               capture_output=True).returncode, 0)
            self.assertEqual(git(copy, "remote"), "")
            self.assertEqual(git(root, "rev-parse", "main"), later)
            self.assertEqual(file.read_text(), "later\n")

    def test_abbreviated_revision_and_submodule_keep_their_own_history(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / "project"
            root.mkdir()
            git(root, "init", "-q")
            lib = root / "library"
            lib.mkdir()
            git(lib, "init", "-q")
            for repo in (root, lib):
                git(repo, "config", "user.email", "test@example.invalid")
                git(repo, "config", "user.name", "Test")
                git(repo, "config", "commit.gpgsign", "false")
            git(lib, "commit", "--allow-empty", "-qm", "recorded")
            recorded = git(lib, "rev-parse", "HEAD")
            git(root, "update-index", "--add", "--cacheinfo", f"160000,{recorded},library")
            git(root, "commit", "-qm", "project")
            git(lib, "commit", "--allow-empty", "-qm", "later")
            task = {"head": git(root, "rev-parse", "--short=12", "HEAD"), "patch": None}
            copy, error = worktree.prepared_worktree({}, root, task, Path(folder) / "attempt", True)
            self.assertFalse(error)
            self.assertEqual(git(copy / "library", "rev-list", "--all", "HEAD"), recorded)
            self.assertEqual(git(copy / "library", "remote"), "")
