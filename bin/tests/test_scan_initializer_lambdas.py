import json
import os
import subprocess
import sys
import tempfile
import unittest

PLUGIN = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, PLUGIN)

HEADER = """#pragma once

#include <functional>

class Launcher
{
public:
    Launcher();

    Launcher(int start);

    int after(int input);

private:
    std::function<int()> make;
    std::function<int()> other;

    int count = 0;
};
"""

SOURCE = """#include "Fixture.h"

Launcher::Launcher()
    : make ([this]() { return count + 1; }),
      other([this]() { return count + 2; })
{
    count = 1;
    count = 2;
    count = 3;
    count = 4;
    count = 5;
    count = 6;
    count = 7;
    count = 8;
}

Launcher::Launcher(int start)
    : make ([this]() {
          return count + 1;
      }),
      other([this]() { return count + 2; }), count(start)
{
    count = 1;
    count = 2;
    count = 3;
    count = 4;
    count = 5;
    count = 6;
    count = 7;
    count = 8;
}

int Launcher::after(int input)
{
    count += input;
    count += 1;
    count += 2;
    count += 3;
    count += 4;
    count += 5;

    return count;
}
"""

CONFIG = 'sources = "Source"\nbuild_dir = "build"\nbuild_trees = ["build"]\n'


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)


def line_of(text):
    return next(number for number, line in enumerate(SOURCE.split("\n"), 1) if text in line)


class InitializerLambdas(unittest.TestCase):
    def setUp(self):
        self.root = os.path.realpath(tempfile.mkdtemp(prefix="scan-initializer-lambdas-"))
        write(os.path.join(self.root, ".claude", "refactor.toml"), CONFIG)
        write(os.path.join(self.root, "Source", "Fixture.h"), HEADER)
        write(os.path.join(self.root, "Source", "Fixture.cpp"), SOURCE)
        database = [{"directory": self.root, "command": "clang++ -std=c++20 -c Source/Fixture.cpp -o Fixture.o",
                     "file": os.path.join(self.root, "Source", "Fixture.cpp")}]
        write(os.path.join(self.root, "build", "compile_commands.json"), json.dumps(database))

    def units(self):
        environment = dict(os.environ, PYTHONPATH=PLUGIN)
        result = subprocess.run([sys.executable, "-m", "refactor.refactor", "decompose", "Source/Fixture.cpp", "--lines", "5"],
                                cwd=self.root, env=environment, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return [(unit["function"], int(unit["line"]), int(unit["lines"])) for unit in json.loads(result.stdout)]

    def test_a_constructor_whose_initializer_list_holds_lambdas_is_found(self):
        found = self.units()
        self.assertIn(("Launcher::Launcher", line_of("Launcher::Launcher()"), 13), found)

    def test_a_lambda_spread_over_lines_in_the_initializer_list_is_found(self):
        found = self.units()
        self.assertIn(("Launcher::Launcher", line_of("Launcher::Launcher(int start)"), 15), found)

    def test_the_function_after_such_a_constructor_keeps_its_own_range(self):
        found = self.units()
        self.assertIn(("Launcher::after", line_of("int Launcher::after"), 11), found)

    def test_each_function_is_found_once(self):
        names = [name for name, _, _ in self.units()]
        self.assertEqual(sorted(names), ["Launcher::Launcher", "Launcher::Launcher", "Launcher::after"])


if __name__ == "__main__":
    unittest.main()
