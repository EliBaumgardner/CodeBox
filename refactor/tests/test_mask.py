"""mask keeps every offset and every line of the text it blanks."""

import unittest

from refactor.reading.cxx_text import mask, parseable


class MaskTests(unittest.TestCase):
    def test_a_raw_string_over_several_lines_keeps_its_lines(self):
        text = 'auto s = R"lua(\na "quoted" { name\n)lua";\nint after = 1;\n'
        masked = mask(text)
        self.assertEqual(len(masked), len(text))
        self.assertEqual(masked.count("\n"), text.count("\n"))
        self.assertNotIn("{", masked)
        self.assertIn("int after = 1;", masked)

    def test_an_ordinary_string_is_blanked(self):
        self.assertEqual(mask('call("a { b", 1);'), 'call("     ", 1);')

    def test_an_exported_declaration_reads_as_the_declaration(self):
        self.assertEqual(mask("export class Graph\n{\n};\n"), "       class Graph\n{\n};\n")
        self.assertEqual(mask('auto word = "export";'), 'auto word = "      ";')
        self.assertEqual(mask("int exported = 1;"), "int exported = 1;")

    def test_an_export_block_loses_its_braces_and_keeps_what_it_holds(self):
        text = "export\n{\nclass Shape\n{\n    int count { 0 };\n};\n}\nexport { int total(); }\n"
        masked = mask(text)
        self.assertEqual(len(masked), len(text))
        self.assertEqual(masked, "      \n \nclass Shape\n{\n    int count { 0 };\n};\n \n         int total();  \n")

    def test_the_parser_is_given_the_same_bytes_with_only_export_blanked(self):
        source = 'export { class Shape {}; }\nconst char* word = "export { }"; // export\n'.encode()
        prepared = parseable(source)
        self.assertEqual(len(prepared), len(source))
        self.assertEqual(prepared.decode(), '         class Shape {};  \nconst char* word = "export { }"; // export\n')


if __name__ == "__main__":
    unittest.main()
