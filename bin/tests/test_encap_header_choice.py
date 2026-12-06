import json
import os
import subprocess
import sys
import tempfile
import unittest

PLUGIN = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, PLUGIN)

OTHER_HEADER = """#pragma once

struct Item
{
    int weight = 0;
};
"""

OWN_HEADER = """#pragma once

class Item
{
public:
    Item();

    int total() const;

private:
    int count = 0;
    int limit = 0;
};
"""

SOURCE = """#include "Item.h"

Item::Item()
{
    count = 1;
    count += 2;
    limit = count * 2;
    limit += 3;
}

int Item::total() const
{
    return count + limit;
}
"""

CONFIG = 'sources = "Source"\nbuild_dir = "build"\nbuild_trees = ["build"]\n'


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)


class HeaderChoice(unittest.TestCase):
    def setUp(self):
        self.root = os.path.realpath(tempfile.mkdtemp(prefix="encap-header-choice-"))
        write(os.path.join(self.root, ".claude", "refactor.toml"), CONFIG)
        write(os.path.join(self.root, "Source", "Aaa.h"), OTHER_HEADER)
        write(os.path.join(self.root, "Source", "Item.h"), OWN_HEADER)
        write(os.path.join(self.root, "Source", "Item.cpp"), SOURCE)
        database = [{"directory": self.root, "command": "clang++ -std=c++20 -c Source/Item.cpp -o Item.o",
                     "file": os.path.join(self.root, "Source", "Item.cpp")}]
        write(os.path.join(self.root, "build", "compile_commands.json"), json.dumps(database))

    def encap(self, lines, name):
        environment = dict(os.environ, PYTHONPATH=PLUGIN)
        return subprocess.run([sys.executable, "-m", "refactor.refactor", "encap",
                               "Source/Item.cpp:%s" % lines, name, "--no-build"],
                              cwd=self.root, env=environment, capture_output=True, text=True)

    def text(self, name):
        with open(os.path.join(self.root, "Source", name), encoding="utf-8") as handle:
            return handle.read()

    def test_the_helper_is_declared_in_the_header_named_like_the_source_file(self):
        result = self.encap("5-8", "settleCounts")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("settleCounts", self.text("Item.h"))

    def test_the_other_header_declaring_the_same_name_is_left_alone(self):
        self.encap("5-8", "settleCounts")
        self.assertEqual(self.text("Aaa.h"), OTHER_HEADER)

    def test_the_helper_is_defined_in_the_source_file(self):
        self.encap("5-8", "settleCounts")
        self.assertIn("void Item::settleCounts()", self.text("Item.cpp"))


if __name__ == "__main__":
    unittest.main()
