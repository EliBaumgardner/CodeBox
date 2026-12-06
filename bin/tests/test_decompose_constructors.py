import json
import os
import subprocess
import sys
import tempfile
import unittest

PLUGIN = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, PLUGIN)

HEADER = """#pragma once

struct Button
{
    int value = 0;
    int tag = 0;

    void configure(int amount) { value = amount; }
};

class Panel
{
public:
    Panel();

    explicit Panel(int small);

    int plain(int input);

    int long_plain(int input);

private:
    Button first;
    Button second;
    Button third;

    int count = 0;
};
"""


def long_plain_body():
    lines = []
    for group in range(11):
        lines.append("    first.value  = input + %d;" % group)
        lines.append("    second.value = input + %d;" % group)
        lines.append("    third.value  = input + %d;" % group)
        lines.append("")
    return "\n".join(lines)


SOURCE = """#include "Fixture.h"

Panel::Panel()
{
    first.value  = 1;
    first.tag    = 2;
    second.value = 3;

    second.tag   = 4;
    third.value  = 5;
    third.tag    = 6;

    count = 7;
    first.configure(8);
    second.configure(9);
    third.configure(10);
}

Panel::Panel(int small)
{
    count        = small;
    first.value  = small;
}

int Panel::plain(int input)
{
    first.value  = input;
    first.tag    = input + 1;
    second.value = input + 2;

    second.tag   = input + 3;
    third.value  = input + 4;
    third.tag    = input + 5;

    count = input;

    return count;
}

int Panel::long_plain(int input)
{
%s
    return first.value + second.value + third.value;
}
""" % long_plain_body()

CONFIG = 'sources = "Source"\nbuild_dir = "build"\nbuild_trees = ["build"]\n'


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)


class DecomposeUnits(unittest.TestCase):
    def setUp(self):
        self.root = os.path.realpath(tempfile.mkdtemp(prefix="decompose-constructors-"))
        write(os.path.join(self.root, ".claude", "refactor.toml"), CONFIG)
        write(os.path.join(self.root, "Source", "Fixture.h"), HEADER)
        write(os.path.join(self.root, "Source", "Fixture.cpp"), SOURCE)
        database = [{"directory": self.root, "command": "clang++ -std=c++20 -c Source/Fixture.cpp -o Fixture.o",
                     "file": os.path.join(self.root, "Source", "Fixture.cpp")}]
        write(os.path.join(self.root, "build", "compile_commands.json"), json.dumps(database))

    def units(self):
        environment = dict(os.environ, PYTHONPATH=PLUGIN)
        result = subprocess.run([sys.executable, "-m", "refactor.refactor", "decompose", "Source/Fixture.cpp"],
                                cwd=self.root, env=environment, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return {unit["function"]: unit for unit in json.loads(result.stdout)}

    def test_a_constructor_of_twelve_lines_or_more_is_listed(self):
        self.assertIn("Panel::Panel", self.units())

    def test_a_short_constructor_is_not_listed(self):
        listed = [unit for unit in self.units().values() if unit["lines"] == "6"]
        self.assertEqual(listed, [])

    def test_a_constructor_offers_its_blocks_of_three_lines(self):
        unit = self.units()["Panel::Panel"]
        self.assertIn("(3 lines)", unit["candidates"])
        self.assertGreaterEqual(int(unit["separable"]), 3)

    def test_a_function_that_is_not_a_constructor_keeps_the_forty_line_threshold(self):
        self.assertNotIn("Panel::plain", self.units())

    def test_a_long_function_that_is_not_a_constructor_keeps_the_ten_line_block_minimum(self):
        unit = self.units()["Panel::long_plain"]
        self.assertNotIn("(3 lines)", unit["candidates"])


if __name__ == "__main__":
    unittest.main()
