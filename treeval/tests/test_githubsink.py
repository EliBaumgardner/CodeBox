import subprocess
import tempfile
import unittest
from pathlib import Path

from treeval import githubsink


SETTINGS = {"project": "P", "github": "owner/repo"}


def bare_repo() -> Path:
    clone = Path(tempfile.mkdtemp(prefix="sink-")) / "hub.git"
    subprocess.run(["git", "init", "-q", "--bare", str(clone)], check=True)
    subprocess.run(["git", "-C", str(clone), "config", "user.name", "t"], check=True)
    subprocess.run(["git", "-C", str(clone), "config", "user.email", "t@example.com"], check=True)
    return clone


class Removal(unittest.TestCase):
    def test_a_removed_path_leaves_the_tree_and_the_subject_counts_it(self):
        clone = bare_repo()
        kept, dropped = "P/replay/runs/good/summary.json", "P/replay/runs/bad/summary.json"
        githubsink.commit_files(SETTINGS, clone, {kept: b"good\n", dropped: b"bad\n"}, "replay dev", None, False)
        githubsink.commit_files(SETTINGS, clone, {dropped: None, "P/replay/runs/never/x": None}, "replay drop", None, False)
        self.assertEqual(sorted(githubsink.tree_of(clone)), [kept])
        subject = subprocess.run(["git", "-C", str(clone), "log", "-1", "--format=%s", githubsink.BRANCH], capture_output=True, text=True).stdout
        self.assertEqual(subject.strip(), "replay drop: replay +0 ~0 -1")

    def test_bytes_go_in_unchanged(self):
        clone = bare_repo()
        data = b"\x00\xffbinary patch"
        githubsink.commit_files(SETTINGS, clone, {"P/snapshots/patches/a.patch": data}, "snapshot", None, False)
        sha = githubsink.tree_of(clone)["P/snapshots/patches/a.patch"]
        self.assertEqual(githubsink.read_blobs(clone, [sha])[sha], data)


if __name__ == "__main__":
    unittest.main()
