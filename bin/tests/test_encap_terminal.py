import json
import os
import re
import subprocess
import sys
import tempfile
import unittest

PLUGIN = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, PLUGIN)

from refactor.reading.cxx_scan import param_form
from refactor.workspace import Refusal

HEADER = """#pragma once

struct Token
{
    int line = 0;
};

class Parser
{
public:
    int pick(const Token& token, int mode);

    int measure(const Token& token);

    int shadowed(const Token& token);

private:
    int position = 0;
};
"""

SOURCE = """#include "Fixture.h"

int Parser::pick(const Token& token, int mode)
{
    if (mode == 1) {
        int doubled = token.line * 2;

        if (doubled > 10) {
            return doubled;
        }

        ++position;

        return doubled + position;
    }

    int doubled = mode * 3;

    return doubled;
}

int Parser::measure(const Token& token)
{
    int total = token.line;

    ++position;

    return total + position;
}

int Parser::shadowed(const Token& token)
{
    {
        int count = token.line;

        ++position;

        position += count;
    }

    int count = position * 2;

    return count;
}
"""

CONFIG = 'sources = "Source"\nbuild_dir = "build"\nbuild_trees = ["build"]\n'


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)


class Fixture(unittest.TestCase):
    header = HEADER
    source = SOURCE

    def setUp(self):
        self.root = os.path.realpath(tempfile.mkdtemp(prefix="encap-terminal-"))
        write(os.path.join(self.root, ".claude", "refactor.toml"), CONFIG)
        write(os.path.join(self.root, "Source", "Fixture.h"), self.header)
        write(os.path.join(self.root, "Source", "Fixture.cpp"), self.source)
        database = [{"directory": self.root, "command": "clang++ -std=c++20 -c Source/Fixture.cpp -o Fixture.o",
                     "file": os.path.join(self.root, "Source", "Fixture.cpp")}]
        write(os.path.join(self.root, "build", "compile_commands.json"), json.dumps(database))

    def encap(self, lines, name):
        environment = dict(os.environ, PYTHONPATH=PLUGIN)
        return subprocess.run([sys.executable, "-m", "refactor.refactor", "encap",
                               "Source/Fixture.cpp:%s" % lines, name, "--no-build"],
                              cwd=self.root, env=environment, capture_output=True, text=True)

    def text(self, name):
        with open(os.path.join(self.root, "Source", name), encoding="utf-8") as handle:
            return re.sub(r"(\w) &(\w)", r"\1& \2", handle.read())


class TerminalRange(Fixture):
    def test_a_range_that_always_returns_hands_back_the_enclosing_return_value(self):
        result = self.encap("6-14", "pickFirst")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        source = self.text("Fixture.cpp")
        self.assertIn("return pickFirst(token);", source)
        self.assertIn("int Parser::pickFirst(const Token& token)", source)
        self.assertNotIn("optional", source)
        self.assertNotIn("escaped", source)
        self.assertNotIn("nullopt", source)

    def test_the_helper_keeps_its_own_returns_unchanged(self):
        self.encap("6-14", "pickFirst")
        source = self.text("Fixture.cpp")
        helper = source[source.index("int Parser::pickFirst"):]
        self.assertIn("return doubled;", helper)
        self.assertIn("return doubled + position;", helper)

    def test_the_header_declares_the_helper_with_the_same_return_type(self):
        self.encap("6-14", "pickFirst")
        header = self.text("Fixture.h")
        self.assertIn("int pickFirst(const Token& token);", header)
        self.assertNotIn("optional", header)

    def test_a_range_that_can_fall_off_its_end_still_uses_the_optional_form(self):
        result = self.encap("8-10", "pickEarly")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        source = self.text("Fixture.cpp")
        self.assertIn("std::optional<int>", source)
        self.assertNotIn("return pickEarly(token);", source)

    def test_a_range_without_a_return_is_lifted_as_before(self):
        result = self.encap("26-26", "countOnce")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        source = self.text("Fixture.cpp")
        self.assertNotIn("optional", source)
        self.assertNotIn("return countOnce", source)


class LiveAfterTheRange(Fixture):
    def span(self, first, last):
        lines = SOURCE.split("\n")
        begin = next(n for n, line in enumerate(lines, 1) if first in line)
        end = next(n for n, line in enumerate(lines, 1) if last in line and n >= begin)
        return "%d-%d" % (begin, end)

    def test_a_name_declared_in_the_range_and_again_after_it_is_not_live(self):
        result = self.encap(self.span("int count = token.line;", "position += count;"), "bumpPosition")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        source = self.text("Fixture.cpp")
        self.assertIn("void Parser::bumpPosition(const Token& token)", source)
        self.assertNotIn("int count = bumpPosition", source)
        header = self.text("Fixture.h")
        self.assertIn("void bumpPosition(const Token& token);", header)

    def test_a_name_declared_in_the_range_and_read_after_it_is_still_returned(self):
        result = self.encap(self.span("int total = token.line;", "++position;"), "startTotal")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        source = self.text("Fixture.cpp")
        self.assertIn("int total = startTotal(token);", source)


OWNER_HEADER = """#pragma once

#include <memory>

struct Token
{
    int line = 0;
};

class Holder
{
public:
    Holder();

    int run(const Token& input);

private:
    int step(const Token& input);

    int position = 0;
};
"""

OWNER_SOURCE = """#include "Fixture.h"

Holder::Holder()
{
}

int Holder::run(const Token& input)
{
    auto copy = std::make_unique<Token>();

    copy->line = input.line;

    ++position;

    copy->line += position;

    position += copy->line;

    return position;
}

int Holder::step(const Token& input)
{
    int total = input.line;

    ++position;

    total += position;

    position += total;

    return position;
}
"""


class HelperDeclarations(Fixture):
    header = OWNER_HEADER
    source = OWNER_SOURCE

    def lift(self, first, last, name):
        result = self.encap("%d-%d" % (first, last), name)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return self.text("Fixture.h"), self.text("Fixture.cpp")

    def test_a_helper_lifted_from_a_public_function_is_declared_private(self):
        header, _ = self.lift(15, 17, "finishRun")
        self.assertIn("finishRun(", header)
        self.assertGreater(header.index("finishRun("), header.index("private:"))

    def test_a_helper_lifted_from_a_private_function_stays_in_the_private_section(self):
        header, _ = self.lift(28, 30, "finishStep")
        self.assertGreater(header.index("finishStep("), header.index("private:"))

    def test_the_helper_follows_the_existing_private_functions(self):
        header, _ = self.lift(15, 17, "finishRun")
        self.assertLess(header.index("int step("), header.index("finishRun("))
        self.assertLess(header.index("finishRun("), header.index("int position"))

    def test_a_pointer_made_by_make_unique_keeps_its_declared_type(self):
        header, source = self.lift(15, 17, "finishRun")
        self.assertNotIn("__unique_if", header + source)
        self.assertNotIn("__unique_single", header + source)
        self.assertIn("unique_ptr<Token>", header)


SCANNER_HEADER = """#pragma once

struct Token
{
    int line = 0;
};

class Scanner
{
public:
    int mark(const Token& token);

    int markEdit(Token& token);

private:
    int position = 0;
};
"""

SCANNER_SOURCE = """#include "Fixture.h"

int Scanner::mark(const Token& token)
{
    int total = 0;

    const Token* first = &token;

    total += first->line;

    position += total;

    return total;
}

int Scanner::markEdit(Token& token)
{
    int total = 0;

    Token* first = &token;

    first->line += 1;

    position += total;

    return total;
}
"""


class AddressOfConst(Fixture):
    header = SCANNER_HEADER
    source = SCANNER_SOURCE

    def test_taking_the_address_of_a_const_reference_does_not_write_it(self):
        result = self.encap("7-9", "readFirst")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("const Token& token", self.text("Fixture.h"))

    def test_taking_the_address_of_a_plain_reference_still_writes_it(self):
        result = self.encap("20-22", "editFirst")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("Token& token", self.text("Fixture.h"))
        self.assertNotIn("const Token& token", self.text("Fixture.h").split("editFirst")[1])


class PointerParameters(unittest.TestCase):
    def test_a_pointer_to_const_that_the_range_assigns_is_passed_by_reference(self):
        self.assertEqual(param_form("const Token*", "nameToken", True), "const Token*& nameToken")

    def test_a_plain_pointer_that_the_range_assigns_is_passed_by_reference(self):
        self.assertEqual(param_form("Token*", "cursor", True), "Token*& cursor")

    def test_a_pointer_the_range_only_reads_is_passed_by_value(self):
        self.assertEqual(param_form("const Token*", "nameToken", False), "const Token* nameToken")
        self.assertEqual(param_form("Token*", "cursor", False), "Token* cursor")

    def test_a_const_pointer_that_the_range_assigns_is_refused(self):
        with self.assertRaises(Refusal):
            param_form("const Token* const", "nameToken", True)

    def test_a_const_reference_or_value_that_the_range_assigns_is_refused(self):
        with self.assertRaises(Refusal):
            param_form("const Token&", "token", True)
        with self.assertRaises(Refusal):
            param_form("const int", "count", True)

    def test_other_types_keep_their_forms(self):
        self.assertEqual(param_form("int", "count", False), "int count")
        self.assertEqual(param_form("std::string", "text", True), "std::string& text")
        self.assertEqual(param_form("const std::string&", "text", False), "const std::string& text")


if __name__ == "__main__":
    unittest.main()
