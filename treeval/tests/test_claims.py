"""The claim check: quotes present, files real, quotes at the cited lines."""

import tempfile
import unittest
from pathlib import Path

from treeval import claims

SOURCE = """int a = 0;
void Foo::bar ()
{
    undoManager.beginNewTransaction ();
    rescan (ornamentUndoManager);
}
const char* label = "say \\"hi\\"";
"""


def report(*lines: str) -> str:
    return "# Q\nCommit: abc\n\n## Claims\n" + "\n".join(lines) + "\n\n## Open\n- not a claim\n"


class ClaimCheckTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.root = Path(self.folder.name)
        (self.root / "Source").mkdir()
        (self.root / "Source" / "Foo.cpp").write_text(SOURCE)

    def tearDown(self):
        self.folder.cleanup()

    def problems(self, *lines: str) -> list[str]:
        return claims.check(report(*lines), [self.root])

    def test_quote_at_cited_line_passes(self):
        self.assertEqual(self.problems('- Source/Foo.cpp:5 - bar rescans. quote: "rescan (ornamentUndoManager);" (verified)'), [])

    def test_backticked_quote_and_whitespace_runs_pass(self):
        self.assertEqual(self.problems("- Source/Foo.cpp:4 - opens a transaction. quote: `undoManager.beginNewTransaction  ();` (traced)"), [])

    def test_quote_spanning_lines_passes(self):
        self.assertEqual(self.problems('- Source/Foo.cpp:2-3 - bar opens a block. quote: "void Foo::bar () {" (verified)'), [])

    def test_quote_holding_double_quotes_passes(self):
        self.assertEqual(self.problems('- Source/Foo.cpp:7 - a label. quote: "say \\"hi\\"" (verified)'), [])

    def test_escaped_double_quotes_match_plain_ones(self):
        (self.root / "gates.sh").write_text('gates="off"\nsources="Source"\n')
        self.assertEqual(self.problems('- gates.sh:1 - gates default off. quote: "gates=\\"off\\"" (verified)'), [])

    def test_line_without_quote_is_a_problem(self):
        found = self.problems("- Source/Foo.cpp:5 - bar rescans (verified)")
        self.assertEqual(len(found), 1)
        self.assertIn("without a quote", found[0])

    def test_quote_not_in_file_is_a_problem(self):
        found = self.problems('- Source/Foo.cpp:5 - bar waits. quote: "std::chrono::milliseconds (1000)" (verified)')
        self.assertEqual(len(found), 1)
        self.assertIn("is not in Source/Foo.cpp", found[0])

    def test_quote_elsewhere_names_the_real_line(self):
        found = self.problems('- Source/Foo.cpp:1 - bar rescans. quote: "rescan (ornamentUndoManager);" (verified)')
        self.assertEqual(len(found), 1)
        self.assertIn("Source/Foo.cpp:5", found[0])

    def test_missing_file_is_a_problem(self):
        found = self.problems('- docs/refactoring.md:1 - the guide. quote: "Refactoring" (verified)')
        self.assertEqual(len(found), 1)
        self.assertIn("does not exist", found[0])

    def test_any_cited_site_may_hold_the_quote(self):
        (self.root / "Source" / "Bar.h").write_text("struct Bar {};\n")
        self.assertEqual(self.problems('- Source/Bar.h:1, Source/Foo.cpp:5 - bar rescans. quote: "rescan (ornamentUndoManager);" (verified)'), [])

    def test_link_claim_needs_only_its_quote(self):
        self.assertEqual(self.problems('- https://example.org/essence - the pattern. quote: "compulsory properties" (verified)'), [])
        self.assertEqual(len(self.problems("- https://example.org/essence - the pattern (verified)")), 1)

    def test_measured_tag_ends_the_quote(self):
        line = '- Source/Foo.cpp:5 - one use. quote: "rescan (ornamentUndoManager);" measured: `refactor.refs ornamentUndoManager` -> 1 read (verified)'
        self.assertEqual(self.problems(line), [])

    def test_file_names_after_the_head_are_not_sites(self):
        line = '- Source/Foo.cpp:5 - bar rescans, as Other.cpp:9 does. quote: "rescan (ornamentUndoManager);" measured: `rg -n rescan` -> Foo.cpp:5, Gone.cpp:12 (verified)'
        self.assertEqual(self.problems(line), [])

    def test_lines_outside_claims_are_ignored(self):
        self.assertEqual(claims.claim_lines(report('- Source/Foo.cpp:5 - x. quote: "y" (verified)')), ['- Source/Foo.cpp:5 - x. quote: "y" (verified)'])

    def write_two_functions(self):
        (self.root / "Source" / "Walk.cpp").write_text(
            "#include \"Walk.h\"\n"
            "\n"
            "Walk::Result Walk::step (int steps)\n"
            "{\n"
            "    return jump (steps);\n"
            "}\n"
            "\n"
            "void Walk::jump (int steps)\n"
            "{\n"
            "    if (mode == Mode::Live) {\n"
            "        limit = 0;\n"
            "    }\n"
            "}\n")

    def test_line_placed_in_the_wrong_function_is_a_problem(self):
        self.write_two_functions()
        found = self.problems('- Source/Walk.cpp:10 - Walk.cpp checks the mode in step. quote: "if (mode == Mode::Live) {" (verified)')
        self.assertEqual(len(found), 1)
        self.assertIn("Walk::jump", found[0])

    def test_line_placed_in_a_function_the_file_lacks_is_a_problem(self):
        self.write_two_functions()
        found = self.problems('- Source/Walk.cpp:11 - In Walk::drainVoices the limit is cleared. quote: "limit = 0;" (verified)')
        self.assertEqual(len(found), 1)
        self.assertIn("Walk::jump", found[0])

    def test_line_placed_in_its_own_function_passes(self):
        self.write_two_functions()
        self.assertEqual(self.problems('- Source/Walk.cpp:10 - In Walk::jump owned by Walk the mode is checked. quote: "if (mode == Mode::Live) {" (verified)'), [])
        self.assertEqual(self.problems('- Source/Walk.cpp:5 - Walk::step forwards to jump. quote: "return jump (steps);" (verified)'), [])

    def test_naming_a_callee_without_placing_the_line_passes(self):
        self.write_two_functions()
        self.assertEqual(self.problems('- Source/Walk.cpp:5 - the call to jump passes steps. quote: "return jump (steps);" (verified)'), [])

    def test_names_of_other_classes_are_not_placements(self):
        self.write_two_functions()
        self.assertEqual(self.problems('- Source/Walk.cpp:11 - In Walk::jump, the limit set in Pool::acquire is cleared. quote: "limit = 0;" (verified)'), [])

    def test_member_named_as_subject_is_not_a_placement(self):
        self.write_two_functions()
        self.assertEqual(self.problems('- Source/Walk.cpp:11 - Walk::limit is cleared on a live jump. quote: "limit = 0;" (verified)'), [])
        self.assertEqual(self.problems('- Source/Walk.cpp:5 - jump.steps is passed on. quote: "return jump (steps);" (verified)'), [])

    def test_any_cited_site_may_be_in_the_named_function(self):
        self.write_two_functions()
        line = '- Source/Walk.cpp:5, Source/Walk.cpp:11 - the limit cleared in jump is reached from step. quote: "limit = 0;" (verified)'
        self.assertEqual(self.problems(line), [])

    def test_callee_as_subject_at_a_named_caller_passes(self):
        self.write_two_functions()
        self.assertEqual(self.problems('- Source/Walk.cpp:5 - Walk::jump is called only from step. quote: "return jump (steps);" (verified)'), [])

    def test_main_exit_status(self):
        good = self.root / "good.md"
        bad = self.root / "bad.md"
        good.write_text(report('- Source/Foo.cpp:5 - bar rescans. quote: "rescan (ornamentUndoManager);" (verified)'))
        bad.write_text(report("- Source/Foo.cpp:5 - bar rescans (verified)"))
        self.assertEqual(claims.main([str(good), "--root", str(self.root)]), 0)
        self.assertEqual(claims.main([str(bad), "--root", str(self.root)]), 1)


if __name__ == "__main__":
    unittest.main()
