"""The commands read a C++ file of any kind as they read a .h and a .cpp: a header and source file
under other suffixes, a module unit that declares, and the unit that implements it."""

import json
import os
import subprocess
import sys
import tempfile
import unittest

PLUGIN = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

CONFIG = 'sources = "Source"\nbuild_dir = "build"\nbuild_trees = ["build"]\n'

GRAPH_UNIT = """export module App:Graph;

export class Graph
{
public:
    Graph();

    int total() const;
    int weigh(int extra) const
    {
        return count + extra;
    }

    int    count = 0;
    double scale = 1.0;
    int    extra = 0;

private:
    int limit = 0;
};
"""

GRAPH_BODY = """module App;

Graph::Graph()
{
    count = 1;
    count += 2;
    limit = count * 2;
    limit += 3;
}

int Graph::total() const
{
    int sum = count;
    sum += limit;
    sum += extra;
    sum += 1;
    return sum;
}
"""

PLAIN_HEADER = """#pragma once

class Plain
{
public:
    Plain();

    int total() const;

private:
    int count = 0;
    int limit = 0;
};
"""

PLAIN_BODY = """#include "Plain.hpp"

Plain::Plain()
{
    count = 1;
    count += 2;
    limit = count * 2;
    limit += 3;
}

int Plain::total() const
{
    int sum = count;
    sum += limit;
    sum += 1;
    sum += 2;
    return sum;
}
"""

WHOLE_UNIT = """export module App;

export import :Graph;

export struct Whole
{
    int size = 0;
};
"""


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)


class AnyFileKind(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="any-file-kind-")
        self.addCleanup(folder.cleanup)
        self.root = os.path.realpath(folder.name)
        write(os.path.join(self.root, ".claude", "refactor.toml"), CONFIG)
        write(os.path.join(self.root, "Source", "Graph.cppm"), GRAPH_UNIT)
        write(os.path.join(self.root, "Source", "Graph.cpp"), GRAPH_BODY)
        write(os.path.join(self.root, "Source", "Plain.hpp"), PLAIN_HEADER)
        write(os.path.join(self.root, "Source", "Plain.cc"), PLAIN_BODY)
        write(os.path.join(self.root, "Source", "Whole.cpp"), WHOLE_UNIT)
        write(os.path.join(self.root, "Source", "Notes.txt"), "class Notes {};\n")
        database = [{"directory": self.root, "command": "clang++ -std=c++20 -c Source/Plain.cc -o Plain.o",
                     "file": os.path.join(self.root, "Source", "Plain.cc")}]
        write(os.path.join(self.root, "build", "compile_commands.json"), json.dumps(database))

    def ask(self, code):
        """What a line of Python evaluates to when it runs with the scratch project as the project."""
        environment = dict(os.environ, PYTHONPATH=PLUGIN)
        result = subprocess.run([sys.executable, "-c", "import json\n" + code], cwd=self.root, env=environment,
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return json.loads(result.stdout)

    def command(self, *words):
        environment = dict(os.environ, PYTHONPATH=PLUGIN)
        return subprocess.run([sys.executable, "-m", "refactor.refactor"] + list(words), cwd=self.root,
                              env=environment, capture_output=True, text=True)

    def text(self, name):
        with open(os.path.join(self.root, "Source", name), encoding="utf-8") as handle:
            return handle.read()

    def test_mask_blanks_the_export_keyword_and_keeps_every_offset(self):
        masked = self.ask("from refactor.reading.cxx_text import mask\n"
                          "print(json.dumps(mask('export class A {};\\nexport module M;\\nint exported = 1;\\n')))")
        self.assertEqual(masked, "       class A {};\n       module M;\nint exported = 1;\n")

    def test_members_are_read_from_every_file_that_declares(self):
        members = self.ask("from refactor.reading.cxx_scan import scan_members\n"
                           "from refactor.workspace import source_files\n"
                           "print(json.dumps(scan_members(source_files())))")
        self.assertEqual(members["Graph"]["count"], "public")
        self.assertEqual(members["Graph"]["limit"], "private")
        self.assertEqual(members["Plain"]["total"], "public")
        self.assertEqual(members["Plain"]["limit"], "private")
        self.assertEqual(members["Whole"]["size"], "public")
        self.assertNotIn("Notes", members)

    def test_a_function_defined_in_an_exported_class_keeps_its_owner(self):
        owners = self.ask("from refactor.reading.cxx_scan import scan_functions\n"
                          "print(json.dumps({f.name: f.owner for f in scan_functions(['Source/Graph.cppm'])}))")
        self.assertEqual(owners, {"weigh": "Graph"})

    def test_the_declaring_file_of_a_class_is_found_under_any_suffix(self):
        found = self.ask("from refactor.reading.cxx_scan import find_header_for\n"
                         "from refactor.workspace import source_files\n"
                         "files = source_files()\n"
                         "print(json.dumps([find_header_for('Plain', files, 'Source/Plain.cc'),"
                         " find_header_for('Graph', files, 'Source/Graph.cpp'), find_header_for('Whole', files)]))")
        self.assertEqual(found, ["Source/Plain.hpp", "Source/Graph.cppm", "Source/Whole.cpp"])

    def test_an_edit_to_any_cxx_file_under_the_source_tree_is_gated(self):
        gated = self.ask("from refactor.editing.batch_edit import is_source\n"
                         "print(json.dumps([is_source(name) for name in ('Source/Graph.cppm', 'Source/Plain.hpp',"
                         " 'Source/Plain.cc', 'Source/Notes.txt', 'Other/Graph.cppm')]))")
        self.assertEqual(gated, [True, True, True, False, False])

    def test_a_hook_payload_naming_any_cxx_file_is_a_source_target(self):
        targets = self.ask("from refactor.reporting.repeat_check import source_target\n"
                           "print(json.dumps([source_target(name) for name in ('Source/Graph.cppm', 'Source/Plain.cc',"
                           " 'Source/Notes.txt')]))")
        self.assertEqual(targets, ["Source/Graph.cppm", "Source/Plain.cc", None])

    def test_rewrite_lists_every_cxx_file_under_a_folder(self):
        listed = self.ask("from refactor.editing.rewrite import cxx_files_under\n"
                          "print(json.dumps(sorted(cxx_files_under('Source'))))")
        self.assertEqual(listed, ["Source/Graph.cpp", "Source/Graph.cppm", "Source/Plain.cc", "Source/Plain.hpp",
                                  "Source/Whole.cpp"])

    def test_find_reads_the_declaring_file_beside_each_implementing_file(self):
        scoped = self.ask("from refactor.reporting.find import scoped_files\n"
                          "print(json.dumps([scoped_files(['Source/Graph.cpp']), scoped_files(['Source/Plain.cc']),"
                          " scoped_files(['Source/Plain.hpp'])]))")
        self.assertEqual(scoped, [["Source/Graph.cpp", "Source/Graph.cppm"], ["Source/Plain.cc", "Source/Plain.hpp"],
                                  ["Source/Plain.hpp"]])

    def test_show_prints_an_exported_class(self):
        result = self.command("show", "Whole")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("Source/Whole.cpp:5-", result.stdout)

    def test_units_names_the_class_a_match_in_an_exported_class_belongs_to(self):
        result = self.command("units", "scale", "Source/Graph.cppm")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        units = json.loads(result.stdout)
        self.assertEqual([unit["owner"] for unit in units], ["Graph"])

    def test_grouping_measures_the_members_of_a_class_in_any_declaring_file(self):
        result = self.command("grouping", "Source/Graph.cppm")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        facts = json.loads(result.stdout)
        self.assertTrue(any(fact["file"] == "Source/Graph.cppm" for fact in facts), result.stdout)

    def test_decompose_reads_every_implementing_file(self):
        result = self.command("decompose", "Source", "--lines", "5")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        files = sorted({unit["file"] for unit in json.loads(result.stdout)})
        self.assertEqual(files, ["Source/Graph.cpp", "Source/Plain.cc"])

    def test_a_scope_word_naming_a_file_of_any_kind_is_read_as_that_file(self):
        result = self.command("const_exper", "Graph.cppm", "--dry-run")
        self.assertNotIn("no class named", result.stdout + result.stderr)
        result = self.command("const_exper", "Plain.hpp", "--dry-run")
        self.assertNotIn("no class named", result.stdout + result.stderr)

    def test_encap_declares_the_helper_in_the_header_beside_a_source_file_of_another_suffix(self):
        result = self.command("encap", "Source/Plain.cc:5-8", "settleCounts", "--no-build")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("settleCounts", self.text("Plain.hpp"))
        self.assertIn("void Plain::settleCounts()", self.text("Plain.cc"))


if __name__ == "__main__":
    unittest.main()
