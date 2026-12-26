import os
from pathlib import Path
import tempfile
import unittest

from refactor.workspace import Workspace


class FileKindTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.write("Source/Plain.hpp", "class Plain {};\n")
        self.write("Source/Plain.cc", '#include "Plain.hpp"\n')
        self.write("Source/Old.hh", "class Old {};\n")
        self.write("Source/Old.cxx", '#include "Old.hh"\n')
        self.write("Source/Window.h", "class Window {};\n")
        self.write("Source/Window.mm", '#include "Window.h"\n')
        self.write("Source/Graph.cppm", "export module App:Graph;\nexport class Graph {};\n")
        self.write("Source/Graph.cpp", "module App;\n")
        self.write("Source/Detail.ixx", "module App:Detail;\nstruct Detail {};\n")
        self.write("Source/Whole.cpp", "module;\n#include <vector>\nexport module App;\nexport import :Graph;\n")
        self.write("Source/Body.cppm", "module App;\nint body() { return 1; }\n")
        self.write("Source/Notes.txt", "module App;\n")

    def write(self, name, text):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def workspace(self):
        return Workspace.from_root(str(self.root))

    def test_every_kind_of_file_is_listed(self):
        self.assertEqual(self.workspace().source_files(), [
            "Source/Body.cppm", "Source/Detail.ixx", "Source/Graph.cpp", "Source/Graph.cppm", "Source/Old.cxx",
            "Source/Old.hh", "Source/Plain.cc", "Source/Plain.hpp", "Source/Whole.cpp", "Source/Window.h",
            "Source/Window.mm"])

    def test_a_file_without_a_module_line_goes_by_its_suffix(self):
        workspace = self.workspace()
        for rel in ("Source/Plain.hpp", "Source/Old.hh", "Source/Window.h"):
            self.assertTrue(workspace.declares(rel), rel)
        for rel in ("Source/Plain.cc", "Source/Old.cxx", "Source/Window.mm"):
            self.assertTrue(workspace.implements(rel), rel)

    def test_a_module_unit_goes_by_its_module_line_whatever_its_suffix(self):
        workspace = self.workspace()
        for rel in ("Source/Graph.cppm", "Source/Detail.ixx", "Source/Whole.cpp"):
            self.assertTrue(workspace.declares(rel), rel)
        for rel in ("Source/Graph.cpp", "Source/Body.cppm"):
            self.assertTrue(workspace.implements(rel), rel)

    def test_a_file_that_is_not_cxx_plays_no_part(self):
        workspace = self.workspace()
        self.assertFalse(workspace.declares("Source/Notes.txt"))
        self.assertFalse(workspace.implements("Source/Notes.txt"))

    def test_beside_gives_the_files_of_the_other_part_with_the_same_name(self):
        workspace = self.workspace()
        self.assertEqual(workspace.beside("Source/Graph.cpp"), ["Source/Graph.cppm"])
        self.assertEqual(workspace.beside("Source/Graph.cppm"), ["Source/Graph.cpp"])
        self.assertEqual(workspace.beside("Source/Plain.hpp"), ["Source/Plain.cc"])
        self.assertEqual(workspace.beside("Source/Window.mm"), ["Source/Window.h"])
        self.assertEqual(workspace.beside("Source/Whole.cpp"), [])

    def test_a_project_adds_suffixes_of_its_own(self):
        self.write("Source/Table.def", "struct Table {};\n")
        self.write("Source/Table.unit", '#include "Table.def"\n')
        self.assertFalse(self.workspace().is_cxx("Source/Table.def"))
        self.write(".claude/refactor.toml", 'sources = "Source"\n[files]\nheaders = [".def"]\nsources = [".unit"]\n')
        workspace = self.workspace()
        self.assertTrue(workspace.declares("Source/Table.def"))
        self.assertTrue(workspace.implements("Source/Table.unit"))
        self.assertEqual(workspace.beside("Source/Table.unit"), ["Source/Table.def"])
        self.assertIn("Source/Table.def", workspace.source_files())

    def test_a_rewritten_module_line_is_read_again(self):
        workspace = self.workspace()
        self.assertTrue(workspace.implements("Source/Graph.cpp"))
        self.write("Source/Graph.cpp", "export module App:GraphBody;\n")
        stamp = os.stat(self.root / "Source/Graph.cpp")
        os.utime(self.root / "Source/Graph.cpp", ns=(stamp.st_atime_ns, stamp.st_mtime_ns + 1000000000))
        self.assertTrue(workspace.declares("Source/Graph.cpp"))


if __name__ == "__main__":
    unittest.main()
