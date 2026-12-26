"""A lifted range takes the names of a structured binding it reads as parameters, each with the
type the compiler gives it, as it takes any other local declared above it."""

import json
import os
import subprocess
import sys
import tempfile
import unittest

PLUGIN = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

CONFIG = 'sources = "Source"\nbuild_dir = "build"\nbuild_trees = ["build"]\n'

WALKER_HEADER = """#pragma once

struct Pair
{
    int    key;
    double value;
};

class Walker
{
public:
    void walk();
    int  first() const;

private:
    Pair pairs[4];
    int  total = 0;
};
"""

WALKER_BODY = """#include "Walker.hpp"

void Walker::walk()
{
    const int limit = 4;

    for (auto& [nodeId, node] : pairs) {
        if (nodeId > limit) {
            node += 1.0;
            total += nodeId;
        }
    }
}

int Walker::first() const
{
    const auto [key, value] = pairs[0];

    int sum = 0;

    if (value > 0.0) {
        sum += key;
        sum += 1;
    }

    return sum;
}
"""


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)


class LiftBindings(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="lift-bindings-")
        self.addCleanup(folder.cleanup)
        self.root = os.path.realpath(folder.name)
        write(os.path.join(self.root, ".claude", "refactor.toml"), CONFIG)
        write(os.path.join(self.root, "Source", "Walker.hpp"), WALKER_HEADER)
        write(os.path.join(self.root, "Source", "Walker.cc"), WALKER_BODY)
        database = [{"directory": self.root, "command": "clang++ -std=c++20 -c Source/Walker.cc -o Walker.o",
                     "file": os.path.join(self.root, "Source", "Walker.cc")}]
        write(os.path.join(self.root, "build", "compile_commands.json"), json.dumps(database))

    def command(self, *words):
        environment = dict(os.environ, PYTHONPATH=PLUGIN)
        return subprocess.run([sys.executable, "-m", "refactor.refactor"] + list(words), cwd=self.root,
                              env=environment, capture_output=True, text=True)

    def body(self):
        """The source file, with a reference mark set against its type however the formatter left it."""
        with open(os.path.join(self.root, "Source", "Walker.cc"), encoding="utf-8") as handle:
            return handle.read().replace(" &", "& ").replace("&  ", "& ")

    def test_a_range_inside_a_loop_takes_the_loop_bindings_it_reads(self):
        result = self.command("encap", "Source/Walker.cc:8-11", "raiseAbove", "--no-build")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("void Walker::raiseAbove(int nodeId, const int limit, double& node)", self.body())
        self.assertIn("raiseAbove(nodeId, limit, node);", self.body())

    def test_a_range_takes_the_names_of_a_binding_declared_as_a_statement(self):
        result = self.command("encap", "Source/Walker.cc:21-24", "addKey", "--no-build")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("void Walker::addKey(const double value, int& sum, const int key) const", self.body())
        self.assertIn("addKey(value, sum, key);", self.body())


if __name__ == "__main__":
    unittest.main()
