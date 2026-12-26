"""A header the build compiles to be imported is read through a unit that imports it, and a quoted
name is found through the folders the build searches, not only beside the file that names it."""

import json
import os
import subprocess
import sys
import tempfile
import unittest

PLUGIN = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

ASK = """
import json, sys
from refactor.reading.clang_query import translation_units
print(json.dumps([translation_units(["Source/Libraries/Unit.h"]), translation_units([])]))
"""


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)


class HeaderUnits(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = os.path.realpath(scratch.name)
        build = os.path.join(self.root, "cmake-build-debug")
        write(os.path.join(self.root, ".claude", "refactor.toml"), 'sources = "Source"\n')
        write(os.path.join(self.root, "Source", "Libraries", "Unit.h"), '#pragma once\n\nexport import "Other.h";\n')
        write(os.path.join(self.root, "Source", "App", "App.cpp"), 'import "Libraries/Unit.h";\n\nint run()\n{\n    return 0;\n}\n')
        write(os.path.join(build, "compile_commands.json"), json.dumps([
            {"directory": build, "file": os.path.join(self.root, "Source", "App", "App.cpp"),
             "command": "clang++ -I%s -c %s" % (os.path.join(self.root, "Source"), os.path.join(self.root, "Source", "App", "App.cpp"))},
            {"directory": build, "file": os.path.join(self.root, "Source", "Libraries", "Unit.h"),
             "command": "clang++ -fmodule-header=user -xc++-header %s" % os.path.join(self.root, "Source", "Libraries", "Unit.h")}]))

    def test_a_header_unit_is_parsed_through_the_unit_that_imports_it(self):
        environment = dict(os.environ, PYTHONPATH=PLUGIN)
        environment.pop("CLAUDE_PROJECT_DIR", None)
        told = subprocess.run([sys.executable, "-c", ASK], cwd=self.root, env=environment, capture_output=True, text=True)
        named, whole = json.loads(told.stdout)
        self.assertEqual(named, ["Source/App/App.cpp"])
        self.assertEqual(whole, ["Source/App/App.cpp"])


class ParseBlocker(unittest.TestCase):
    def test_a_module_file_older_than_its_source_is_named_with_the_way_out(self):
        from refactor.reading.clang_query import parse_blocker
        told = parse_blocker("/p/Source/App.cpp:3:8: error: header file \"Unit.h\" cannot be imported because it is not known to be a header unit\n"
                             "fatal error: file '/p/Source/Unit.h' has been modified since the module file 'App.pcm' was built\n")
        self.assertIn("Unit.h changed after the build's module files were made - build the project", told)

    def test_a_fatal_error_with_no_location_is_the_blocker(self):
        from refactor.reading.clang_query import parse_blocker
        self.assertEqual(parse_blocker("warning: something\nfatal error: module file 'App.pcm' not found\n"),
                         "module file 'App.pcm' not found")
        self.assertIsNone(parse_blocker("/elsewhere/lib.h:1:1: warning: skew\n"))


if __name__ == "__main__":
    unittest.main()
