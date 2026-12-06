"""The evidence check: a text search for a name several C++ scopes declare is a candidate for the claim_evidence tree,
a search the name cannot mislead is not, and the claim check reports the candidates the tree flags."""

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from treeval import claims, evidence

FIRST = """class Bar
{
public:
    void refresh();

    juce::UndoManager& undoManager;
    int uniqueThing = 0;
};
"""

SECOND = """class Menu
{
public:
    void refresh();

    juce::UndoManager& undoManager;
};
"""

BODY = """void Bar::refresh()
{
    undoManager.beginNewTransaction();
}
"""


def claim(measured: str) -> str:
    return f"Source/Bar.cpp:3 - Bar::refresh opens a transaction. quote: \"undoManager.beginNewTransaction();\" measured: `{measured}` -> 4 lines (verified)"


class EvidenceTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.root = Path(self.folder.name)
        (self.root / "Source").mkdir()
        (self.root / "documentation").mkdir()
        (self.root / "Source" / "Bar.h").write_text(FIRST)
        (self.root / "Source" / "Menu.h").write_text(SECOND)
        (self.root / "Source" / "Bar.cpp").write_text(BODY)
        (self.root / "documentation" / "Guide.md").write_text("undoManager is shared\n")
        self.names = evidence.NameScopes([self.root])

    def tearDown(self):
        self.folder.cleanup()

    def found(self, measured: str) -> list[dict[str, str]]:
        return evidence.candidates(claim(measured), self.names)

    def test_a_search_of_the_tree_for_a_name_two_classes_declare_is_a_candidate_naming_both(self):
        found = self.found("rg -n -w undoManager Source")
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["scopes"], "Bar::undoManager, Menu::undoManager")
        self.assertIn("refactor.refs <Owner>::undoManager", evidence.problem("the claim", found[0]))

    def test_a_search_that_found_nothing_is_not_a_candidate(self):
        quiet = "Source/Bar.cpp:3 - No class reads undoManager. quote: \"undoManager.beginNewTransaction();\" measured: `rg -n -w undoManager Source` -> no matches (verified)"
        self.assertEqual(evidence.candidates(quiet, self.names), [])

    def test_a_search_of_one_class_files_is_not_a_candidate(self):
        self.assertEqual(self.found("rg -n undoManager Source/Bar.*"), [])
        self.assertEqual(self.found("rg -n undoManager Source/Bar.h Source/Bar.cpp"), [])

    def test_regex_escapes_and_a_pipeline_still_read_the_name(self):
        self.assertEqual(len(self.found("rg -n '\\bundoManager\\b' Source | wc -l")), 1)

    def test_a_name_one_scope_declares_is_not_a_problem(self):
        self.assertEqual(self.found("rg -n -w uniqueThing Source"), [])

    def test_a_qualified_pattern_is_not_a_problem(self):
        self.assertEqual(self.found("rg -n 'Bar::refresh' Source"), [])

    def test_a_pattern_that_pins_the_receiver_or_the_type_is_not_a_problem(self):
        self.assertEqual(self.found("rg -n 'undoManager\\.beginNewTransaction\\(' Source"), [])
        self.assertEqual(self.found("rg -n 'UndoManager& undoManager' Source"), [])

    def test_a_call_pattern_of_the_bare_name_is_a_problem(self):
        self.assertEqual(len(self.found("rg -n 'refresh\\s*\\(' Source")), 1)

    def test_a_grep_of_a_pipe_is_not_a_problem(self):
        self.assertEqual(self.found("cat Source/Bar.h | grep -o undoManager"), [])
        self.assertEqual(self.found("jq -r .x flow.json | grep refresh"), [])

    def test_a_search_of_one_file_is_not_a_problem(self):
        self.assertEqual(self.found("rg -n undoManager Source/Bar.cpp"), [])

    def test_a_search_outside_the_code_is_not_a_problem(self):
        self.assertEqual(self.found("rg -n undoManager documentation"), [])

    def test_a_compiler_backed_measurement_is_not_a_problem(self):
        self.assertEqual(self.found("refactor.refs Bar::undoManager"), [])

    def report(self) -> str:
        return "# Q\nCommit: abc\n\n## Claims\n- " + claim("grep -rn refresh Source") + "\n\n## Open\nNone.\n"

    def test_the_claim_check_reports_a_candidate_the_tree_flags(self):
        with mock.patch.object(claims, "judged", return_value=({"claim1-0"}, [])) as judged:
            found = claims.check(self.report(), [self.root])
        self.assertEqual(judged.call_args.args[0][0]["name"], "refresh")
        self.assertEqual(len(found), 1)
        self.assertIn("2 scopes declare", found[0])

    def test_the_claim_check_reports_nothing_the_tree_passes_or_cannot_judge(self):
        with mock.patch.object(claims, "judged", return_value=(set(), ["claim1-0"])):
            self.assertEqual(claims.check(self.report(), [self.root]), [])
        with mock.patch.object(claims, "judged", return_value=None):
            self.assertEqual(claims.check(self.report(), [self.root]), [])


if __name__ == "__main__":
    unittest.main()
