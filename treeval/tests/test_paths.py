"""The path check: paths with a folder or a line must name a file on disk, and lines must be in range."""

import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest import mock

from treeval import paths


class PathCheckTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.root = Path(self.folder.name) / "Project"
        (self.root / "Source" / "Editor" / "Menus").mkdir(parents=True)
        (self.root / "Source" / "Editor" / "Menus" / "MenuArea.cpp").write_text("a\nb\nc\n")
        (self.root / "cmake-build-debug").mkdir()
        (self.root / "cmake-build-debug" / "Stray.cpp").write_text("x\n")
        self.sibling = Path(self.folder.name) / "Sibling"
        self.sibling.mkdir()
        (self.sibling / "Tool.py").write_text("x\n")

    def tearDown(self):
        self.folder.cleanup()

    def problems(self, text: str) -> list[str]:
        return paths.problems(text, [self.root], [Path(self.folder.name)])

    def test_full_and_suffix_paths_pass(self):
        self.assertEqual(self.problems("`Source/Editor/Menus/MenuArea.cpp:2` and `Menus/MenuArea.cpp` and `MenuArea.cpp:3`"), [])

    def test_wrong_folder_is_reported(self):
        self.assertEqual(len(self.problems("`Editor/Bars/MenuArea.cpp:2`")), 1)

    def test_a_module_unit_is_a_path_like_any_source_file(self):
        (self.root / "Source" / "Editor" / "Menus" / "MenuPanel.cppm").write_text("a\nb\n")
        self.assertEqual(self.problems("see `Source/Editor/Menus/MenuPanel.cppm:2` and `MenuPanel.cppm:1`"), [])
        self.assertEqual(len(self.problems("see `Editor/Bars/MenuPanel.cppm:1`")), 1)
        self.assertEqual(len(self.problems("see `Source/Editor/Menus/MenuPanel.cppm:9`")), 1)

    def test_line_past_the_end_is_reported(self):
        found = self.problems("`MenuArea.cpp:2-9`")
        self.assertEqual(len(found), 1)
        self.assertIn("past the end", found[0])

    def test_bare_name_without_line_is_not_checked(self):
        self.assertEqual(self.problems("the findings.md file"), [])

    def test_variable_placeholder_and_url_paths_are_skipped(self):
        self.assertEqual(self.problems("$ROOT/bin/x.sh <scratchpad>/a/findings.md https://example.com/a/b.md"), [])

    def test_build_folders_are_not_searched(self):
        self.assertEqual(len(self.problems("`debug/Stray.cpp:1`")), 1)

    def test_near_folder_is_looked_up_as_written(self):
        self.assertEqual(self.problems("`Sibling/Tool.py:1`"), [])

    def test_pre_write_checks_only_project_documents(self):
        inside = {"tool_input": {"file_path": str(self.root / "Report.md"), "content": "x"}}
        outside = {"tool_input": {"file_path": str(Path(self.folder.name) / "note.md"), "content": "x"}}
        code = {"tool_input": {"file_path": str(self.root / "Source" / "A.cpp"), "content": "x"}}
        self.assertEqual(paths.hook_text("pre-write", inside, self.root), "x")
        self.assertEqual(paths.hook_text("pre-write", outside, self.root), "")
        self.assertEqual(paths.hook_text("pre-write", code, self.root), "")

    def test_stop_blocks_once_per_problem(self):
        payload = json.dumps({"session_id": "s1", "last_assistant_message": "see `Editor/Bars/MenuArea.cpp:1`"})
        with mock.patch.object(paths, "FLAGGED_FOLDER", Path(self.folder.name) / "flagged"):
            for expected in (2, 0):
                with mock.patch("sys.stdin", io.StringIO(payload)), redirect_stderr(io.StringIO()):
                    self.assertEqual(paths.main(["--hook", "stop", "--root", str(self.root)]), expected)


if __name__ == "__main__":
    unittest.main()
