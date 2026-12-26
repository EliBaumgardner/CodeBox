import io
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from treeval import githubsink, ledger, snapshot


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=True).stdout


def make_repo() -> Path:
    repo = Path(tempfile.mkdtemp(prefix="snapshot-repo-"))
    git(repo, "init", "-q")
    git(repo, "config", "user.email", "t@example.com")
    git(repo, "config", "user.name", "t")
    (repo / ".gitignore").write_text("*.log\n")
    (repo / "kept.txt").write_text("first\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "start")
    return repo


class WorkingTree(unittest.TestCase):
    def test_clean_tree_has_no_patch(self):
        repo = make_repo()
        tree = snapshot.working_tree(repo)
        self.assertFalse(tree["dirty"])
        self.assertIsNone(snapshot.patch_of(repo, tree))

    def test_patch_rebuilds_uncommitted_and_untracked_work_without_ignored_files_or_touching_the_index(self):
        repo = make_repo()
        (repo / "kept.txt").write_text("changed\n")
        (repo / "new.txt").write_text("untracked\n")
        (repo / "build.log").write_text("ignored\n")
        git(repo, "add", "kept.txt")
        staged_before = git(repo, "diff", "--cached", "--name-only")
        tree = snapshot.working_tree(repo)
        patch = snapshot.patch_of(repo, tree)
        self.assertTrue(tree["dirty"])
        self.assertEqual(git(repo, "diff", "--cached", "--name-only"), staged_before)
        self.assertIn("?? new.txt", git(repo, "status", "--porcelain"))
        copy = Path(tempfile.mkdtemp(prefix="snapshot-copy-")) / "copy"
        subprocess.run(["git", "clone", "-q", str(repo), str(copy)], check=True)
        subprocess.run(["git", "-C", str(copy), "checkout", "-q", tree["head"]], check=True)
        subprocess.run(["git", "-C", str(copy), "apply", "--binary"], input=patch, check=True)
        self.assertEqual((copy / "kept.txt").read_text(), "changed\n")
        self.assertEqual((copy / "new.txt").read_text(), "untracked\n")
        self.assertFalse((copy / "build.log").exists())


class Setup(unittest.TestCase):
    def testRuntimeIdentifiesInstalledFilesAndBundle(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            for directory in ["plugins", "dist", ".treejev/bin", ".claude-plugin"]:
                (root / directory).mkdir(parents=True)
            entry = {"scope": "project", "projectPath": temp, "installPath": temp}
            (root / "plugins/installed_plugins.json").write_text(json.dumps({"plugins": {"codebox@codebox": [entry]}}))
            for name in ["settings.json", "dist/cli.js", ".treejev/bin/treejev-hook", ".claude-plugin/plugin.json"]:
                (root / name).write_text("v1")
            with mock.patch.object(snapshot, "CLAUDE_HOME", root), mock.patch.object(Path, "home", return_value=root), \
                    mock.patch.object(snapshot.versions, "treejev_repo", return_value=root):
                original = snapshot.runtimePins(root)
                (root / "dist/cli.js").write_text("v2")
                self.assertNotEqual(original["bundle"], snapshot.runtimePins(root)["bundle"])

    def test_manifest_names_every_setup_file_by_its_blob_id_and_the_blobs_read_back(self):
        root = make_repo()
        home = Path(tempfile.mkdtemp(prefix="snapshot-home-"))
        (root / ".claude").mkdir()
        (root / ".claude" / "settings.json").write_text('{"a": 1}\n')
        (root / ".claude" / ".DS_Store").write_text("x")
        (root / "tooling" / "treejev" / "trees").mkdir(parents=True)
        (root / "tooling" / "treejev" / "trees" / "turn.json").write_text("{}\n")
        memory = home / "projects" / "p" / "memory"
        memory.mkdir(parents=True)
        (memory / "MEMORY.md").write_text("- one\n")
        (home / "CLAUDE.md").write_text("rules\n")
        with mock.patch.object(snapshot, "CLAUDE_HOME", home), mock.patch.object(snapshot, "memory_dir", return_value=memory):
            manifest = snapshot.setup_manifest(root)
        self.assertEqual(sorted(manifest), [".claude/settings.json", "@memory/MEMORY.md", "@user/CLAUDE.md", "tooling/treejev/trees/turn.json"])
        self.assertEqual(manifest["@memory/MEMORY.md"], githubsink.blob_sha(b"- one\n"))
        blobs = snapshot.blobs_of(root, sorted(set(manifest.values())))
        self.assertEqual(blobs[manifest[".claude/settings.json"]], b'{"a": 1}\n')


class Hook(unittest.TestCase):
    def test_a_replayed_prompt_saves_nothing(self):
        with mock.patch.dict(os.environ, {ledger.REPLAY_ENV: "1"}), mock.patch.object(snapshot, "capture") as capture, \
                mock.patch("sys.stdin", io.StringIO(json.dumps({"session_id": "s"}))):
            self.assertEqual(snapshot.cmd_hook(None), 0)
        capture.assert_not_called()


class ReplayLedger(unittest.TestCase):
    def test_rows_filed_inside_a_replay_go_to_the_replay_file_and_never_to_the_hub(self):
        target = Path(tempfile.mkdtemp(prefix="replay-ledger-")) / "ledger.jsonl"
        row = ledger.make_row("turn", "orchestrator:claude", "1", unit="u")
        with mock.patch.dict(os.environ, {ledger.REPLAY_ENV: "1", ledger.REPLAY_LEDGER_ENV: str(target)}), \
                mock.patch.object(ledger.sessiondata, "hub_of", return_value={"github": "x"}), \
                mock.patch.object(ledger.githubsink, "send_rows") as send:
            ledger.append("/nowhere/ledger.jsonl", [row])
        send.assert_not_called()
        self.assertEqual(json.loads(target.read_text())["id"], row["id"])


if __name__ == "__main__":
    unittest.main()
