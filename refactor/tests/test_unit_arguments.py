"""The flags a unit is parsed with: a module unit's response file read from the build directory,
its module files named in full, and the command's own input and outputs left out."""

import os
from pathlib import Path
import tempfile
import unittest

from refactor.reading.cxx_ast import compile_flags, loads_modules
from refactor.workspace import Refusal


class UnitArguments(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.build = str(Path(folder.name).resolve() / "build")
        self.source = str(Path(folder.name).resolve() / "Source" / "Graph.cppm")
        os.makedirs(os.path.join(self.build, "CMakeFiles"))
        with open(os.path.join(self.build, "CMakeFiles", "Graph.modmap"), "w") as handle:
            handle.write("-fmodule-file=App=CMakeFiles/App.pcm\n-fmodule-file=App:Detail=CMakeFiles/App-Detail.pcm\n"
                         "-fmodule-output=CMakeFiles/App-Graph.pcm\n")

    def flags(self, words):
        return compile_flags(words, self.build, self.source)

    def test_a_response_file_is_read_from_the_build_directory_and_its_module_files_named_in_full(self):
        flags = self.flags(["-std=c++23", "@CMakeFiles/Graph.modmap", "-o", "Graph.o", "-c", self.source])
        self.assertEqual(flags, ["-std=c++23",
                                 "-fmodule-file=App=" + os.path.join(self.build, "CMakeFiles", "App.pcm"),
                                 "-fmodule-file=App:Detail=" + os.path.join(self.build, "CMakeFiles", "App-Detail.pcm")])

    def test_a_module_file_given_without_a_name_is_named_in_full_too(self):
        flags = self.flags(["-fmodule-file=Units/Header.pcm", "-fmodule-file=/abs/Other.pcm"])
        self.assertEqual(flags, ["-fmodule-file=" + os.path.join(self.build, "Units", "Header.pcm"),
                                 "-fmodule-file=/abs/Other.pcm"])

    def test_the_input_is_left_out_whatever_its_suffix_and_however_it_is_written(self):
        self.assertEqual(self.flags(["-I", "include", "../Source/Graph.cppm"]), ["-I", "include"])
        self.assertEqual(compile_flags(["-g", "Old.cxx"], self.build, "Old.cxx"), ["-g"])

    def test_the_dependency_file_flags_are_left_out_with_their_values(self):
        flags = self.flags(["-MD", "-MT", "Graph.o", "-MF", "Graph.o.d", "-O0"])
        self.assertEqual(flags, ["-O0"])

    def test_a_missing_response_file_is_refused_with_the_way_out(self):
        with self.assertRaises(Refusal) as refused:
            self.flags(["@CMakeFiles/Absent.modmap"])
        self.assertIn("build the project first", str(refused.exception))

    def test_a_unit_that_names_a_module_file_loads_modules(self):
        self.assertTrue(loads_modules(self.flags(["@CMakeFiles/Graph.modmap"])))
        self.assertFalse(loads_modules(self.flags(["-std=c++23"])))


if __name__ == "__main__":
    unittest.main()
