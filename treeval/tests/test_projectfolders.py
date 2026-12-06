import tempfile
import unittest
from pathlib import Path

from treeval.projectfolders import analyst_dir, treejev_dir


class ProjectFoldersTest(unittest.TestCase):
    def test_plain_project_uses_the_root_folders(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            self.assertEqual(treejev_dir(root), root / "treejev")
            self.assertEqual(analyst_dir(root), root / ".analyst")

    def test_tooling_folders_win_when_they_exist(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "tooling" / "treejev").mkdir(parents=True)
            (root / "tooling" / "analyst").mkdir(parents=True)
            (root / "treejev").mkdir()
            (root / ".analyst").mkdir()
            self.assertEqual(treejev_dir(root), root / "tooling" / "treejev")
            self.assertEqual(analyst_dir(root), root / "tooling" / "analyst")


if __name__ == "__main__":
    unittest.main()
