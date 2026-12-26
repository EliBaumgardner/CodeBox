"""The gates read every kind of C++ file: a header, a module unit and a source file under any of
their suffixes, and a suffix the project adds under [files]. Each test drives a gate script on a
scratch project whose classes are declared in a module interface unit, a .hpp and a project-named
suffix, and checks that the file is snapshotted, counted as changed and checked."""

import os
import subprocess
import sys
import tempfile
import unittest

BIN = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PLUGIN = os.path.dirname(BIN)

sys.path.insert(0, PLUGIN)

from refactor.workspace import Workspace

SETTINGS = """[gates]

[files]
headers = [".hdr"]
"""

FILES = {
    "Source/Graph.cppm": """export module App:Graph;

export class Graph
{
public:

    Graph();

    int total() const;

private:

    int first = 0;

    void settle();

    int second = 0;
};
""",
    "Source/Graph.cpp": """module App;

Graph::Graph()
{
}

int Graph::total() const
{
    return first + second;
}

void Graph::settle()
{
    first = second;
}
""",
    "Source/Whole.cpp": """export module App;

export int wholeCount();
""",
    "Source/Plain.hpp": """#pragma once

struct Plain
{
    int count = 0;
};
""",
    "Source/Plain.cc": """#include "Plain.hpp"

int plainCount(const Plain& plain)
{
    return plain.count;
}
""",
    "Source/Odd.hdr": """#pragma once

struct Odd
{
    int value = 0;
};
""",
    "Source/Notes.txt": "notes\n",
}

SHELL_KINDS = """
gates_optional=1
. "$1/lib/gates.sh"
for file in Source/*; do
    kind=other
    if file_declares "$file"; then kind=declares; elif file_implements "$file"; then kind=implements; fi
    printf '%s %s %s\\n' "$file" "$kind" "$(file_beside "$file" | tr '\\n' ',')"
done
"""


class GateFileKinds(unittest.TestCase):

    def setUp(self):
        self.scratch = tempfile.TemporaryDirectory()
        self.project = os.path.realpath(os.path.join(self.scratch.name, "project"))
        self.temporary = os.path.join(self.scratch.name, "tmp")
        os.makedirs(os.path.join(self.project, ".claude"))
        os.makedirs(os.path.join(self.project, "Source"))
        os.makedirs(self.temporary)
        with open(os.path.join(self.project, ".claude", "refactor.toml"), "w") as handle:
            handle.write(SETTINGS)
        for rel, text in FILES.items():
            with open(os.path.join(self.project, rel), "w") as handle:
                handle.write(text)
        subprocess.run(["git", "init", "-q", "."], cwd=self.project, check=True)
        self.environment = dict(os.environ, CLAUDE_PROJECT_DIR=self.project, TMPDIR=self.temporary)
        for name in ("CODEBOX_PROJECT_DIR", "CODEBOX_SESSION_ROOT", "CLAUDE_CODE_SESSION_ID", "TREEJEV_SESSION"):
            self.environment.pop(name, None)

    def tearDown(self):
        self.scratch.cleanup()

    def run_tool(self, *words):
        result = subprocess.run(list(words), cwd=self.project, env=self.environment, capture_output=True, text=True)
        return result.stdout + result.stderr

    def append(self, rel, text):
        with open(os.path.join(self.project, rel), "a") as handle:
            handle.write(text)

    def test_shell_and_python_agree_on_every_file(self):
        """The shell helpers the gates use and the workspace the commands use read one definition:
        each names the same part and the same file beside it for every file of the project."""
        workspace = Workspace.from_root(self.project)
        expected = []
        for name in sorted(os.listdir(os.path.join(self.project, "Source"))):
            rel = "Source/" + name
            kind = "other"
            if workspace.declares(rel):
                kind = "declares"
            elif workspace.implements(rel):
                kind = "implements"
            beside = "".join(other + "," for other in workspace.beside(rel)) if kind != "other" else ""
            expected.append("%s %s %s" % (rel, kind, beside))
        told = [row for row in self.run_tool("bash", "-c", SHELL_KINDS, "kinds", PLUGIN).split("\n") if row]
        self.assertEqual(sorted(told), sorted(expected))
        self.assertIn("Source/Graph.cppm declares Source/Graph.cpp,", told)
        self.assertIn("Source/Whole.cpp declares ", told)
        self.assertIn("Source/Odd.hdr declares ", told)
        self.assertIn("Source/Plain.cc implements Source/Plain.hpp,", told)
        self.assertIn("Source/Notes.txt other ", told)

    def test_turn_snapshot_holds_and_reports_every_kind(self):
        """A turn that changes a module unit, a .hpp and a project-named header is measured as
        having changed all three, and a text file is left out."""
        scope = os.path.join(BIN, "turn-scope.sh")
        self.run_tool(scope, "--snapshot", "kinds")
        snapshot = os.path.join(self.temporary, "claude-turnsnap-kinds", "Source")
        self.assertEqual(sorted(os.listdir(snapshot)),
                         ["Graph.cpp", "Graph.cppm", "Odd.hdr", "Plain.cc", "Plain.hpp", "Whole.cpp"])
        for name in ("Graph.cppm", "Plain.hpp", "Odd.hdr", "Notes.txt"):
            self.run_tool(scope, "--record", os.path.join(self.project, "Source", name), "kinds")
            self.append("Source/" + name, "\nstruct Added%s { int a = 0; };\n" % name.split(".")[0])
        changed = self.run_tool(scope, "--files", "kinds").split()
        self.assertEqual(changed, ["Source/Graph.cppm", "Source/Odd.hdr", "Source/Plain.hpp"])

    def test_readability_checks_an_exported_class(self):
        """The declaration-grouping check reads a class a module unit exports."""
        told = self.run_tool(os.path.join(BIN, "readability.sh"), "--file", "Source/Graph.cppm")
        self.assertIn("Graph interleaves member variables and member function declarations", told)

    def test_design_rules_check_a_module_unit(self):
        """The design-rule check runs on a module unit instead of passing it by."""
        self.append("Source/Graph.cppm", "\n// a note\n")
        told = self.run_tool(os.path.join(BIN, "design-rules.sh"), "--file", "Source/Graph.cppm")
        self.assertIn("Source/Graph.cppm:20:// a note", told)

    def test_definition_order_follows_a_module_interface(self):
        """Definition order is compared with the declaration order of the module unit beside the
        implementing file."""
        with open(os.path.join(self.project, "Source", "Graph.cpp"), "w") as handle:
            handle.write("module App;\n\nvoid Graph::settle()\n{\n    first = second;\n}\n\n"
                         "int Graph::total() const\n{\n    return first + second;\n}\n\n"
                         "void Graph::spare()\n{\n}\n")
        with open(os.path.join(self.project, "Source", "Graph.cppm"), "w") as handle:
            handle.write("export module App:Graph;\n\nexport class Graph\n{\npublic:\n\n    int total() const;\n\n"
                         "    void spare();\n    void settle();\n\nprivate:\n\n    int first = 0;\n    int second = 0;\n};\n")
        told = self.run_tool(os.path.join(BIN, "readability.sh"), "--file", "Source/Graph.cpp")
        self.assertIn("out of header order", told)


if __name__ == "__main__":
    unittest.main()
