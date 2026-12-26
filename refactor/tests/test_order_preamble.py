"""Where a module unit's preamble ends, which the ordering command never moves a definition past."""

import unittest

from refactor.editing.order import module_preamble


class ModulePreamble(unittest.TestCase):
    def test_the_preamble_ends_at_the_last_module_or_import_line(self):
        lines = ["module;", "#include <vector>", "export module App:Graph;", "", 'import "Libraries/Scripting.h";',
                 "import :Detail;", "export import :Other;", "import <vector>;", "", "int count = 0;"]
        self.assertEqual(module_preamble(lines), 8)

    def test_a_file_with_no_module_line_has_no_preamble(self):
        self.assertEqual(module_preamble(['#include "Graph.h"', "", "int count = 0;"]), 0)

    def test_a_variable_named_module_is_not_a_module_line(self):
        self.assertEqual(module_preamble(["module App;", "int module = 3;", "void run() {", "    module = 4;", "}"]), 1)


if __name__ == "__main__":
    unittest.main()
