"""One type family's declarations: when a blank line inside the family is called a division by name or
by initializer call and when it is left unmeasured, that sub-groups of one family standing next to
each other are not reported as one operation scattered, and when a group left whole is reported for
the smaller group it holds."""

import unittest
from unittest import mock

from refactor.reading.cxx_blocks import Statement
from refactor.reporting import grouping

HEADER = """class Editor
{
    static constexpr int seedWidth  = 682;
    static constexpr int seedHeight = 500;

    static constexpr int maximumWindowSide = 8192;
    static constexpr int barCanvasGap      = 8;

    static constexpr int horizontalGutterCount = 3;
    static constexpr int verticalGutterCount   = 2;
};
"""

WHOLE = """class Editor
{
    static constexpr int seedWidth             = 682;
    static constexpr int seedHeight            = 500;
    static constexpr int maximumWindowSide     = 8192;
    static constexpr int barCanvasGap          = 8;
    static constexpr int horizontalGutterCount = 3;
    static constexpr int verticalGutterCount   = 2;
};
"""

INTERRUPTED = """class Editor
{
    static constexpr int seedWidth  = 682;
    static constexpr int seedHeight = 500;

    static constexpr float openingScale = 2.0f;

    static constexpr int horizontalGutterCount = 3;
    static constexpr int verticalGutterCount   = 2;
};
"""


def declared(*lines):
    return [Statement(number, number, line, line) for number, line in enumerate(lines, 1)]


def checks(text):
    with mock.patch.object(grouping, "read", return_value=text):
        return [(fact["check"], fact["line"], fact.get("division", "")[:3]) for fact in grouping.member_facts("Editor.h")]


class Division(unittest.TestCase):
    def test_a_word_every_name_on_one_side_shares_and_the_other_lacks_divides(self):
        above = declared("const int seedWidth = 682;", "const int seedHeight = 500;")
        below = declared("const int maximumWindowSide = 8192;")
        self.assertEqual(grouping.division(above, below),
                         "yes - every declaration above the blank line has seed in its name, and none on the other side does")

    def test_a_word_both_sides_have_divides_nothing(self):
        above = declared("const int seedWidth = 682;", "const int seedHeight = 500;")
        below = declared("const int seedDepth = 4;")
        self.assertTrue(grouping.division(above, below).startswith("unmeasured"))

    def test_a_call_every_initializer_on_one_side_makes_divides(self):
        above = declared("const int barHeight = Theme::barHeight;")
        below = declared("const int spacing = juce::roundToInt(barHeight * spacingRatio);", "const int inset = juce::roundToInt(barHeight * insetRatio);")
        self.assertEqual(grouping.division(above, below),
                         "yes - every declaration below the blank line calls juce::roundToInt in its initializer, and none on the other side does")

    def test_one_declaration_on_each_side_is_left_unmeasured(self):
        above = declared("juce::ValueTree node = addChildNode(parentId);")
        below = declared("juce::ValueTree childIds {identifier};")
        self.assertTrue(grouping.division(above, below).startswith("unmeasured"))


class Undivided(unittest.TestCase):
    def test_a_whole_group_is_reported_with_the_adjacent_declarations_that_share_a_word(self):
        with mock.patch.object(grouping, "read", return_value=WHOLE):
            facts = grouping.member_facts("Editor.h")
        self.assertEqual([(fact["check"], fact["line"], fact["clusters"]) for fact in facts],
                         [("undividedFamily", 3, "seedWidth, seedHeight share seed in their names; "
                           "horizontalGutterCount, verticalGutterCount share count in their names and gutter in their names")])

    def test_a_word_every_declaration_has_names_no_smaller_group(self):
        group = declared("const int seedWidth = 1;", "const int seedHeight = 2;", "const int seedDepth = 3;", "const int seedCount = 4;")
        self.assertIsNone(grouping.undivided_family([d.code for d in group], group, "const int"))

    def test_declarations_that_share_a_word_but_stand_apart_are_no_smaller_group(self):
        group = declared("const int seedWidth = 1;", "const int rowCount = 2;", "const int seedHeight = 3;", "const int gap = 4;")
        self.assertIsNone(grouping.undivided_family([d.code for d in group], group, "const int"))

    def test_a_group_of_three_is_not_reported(self):
        group = declared("const int seedWidth = 1;", "const int seedHeight = 2;", "const int gap = 4;")
        self.assertIsNone(grouping.undivided_family([d.code for d in group], group, "const int"))


class MemberFacts(unittest.TestCase):
    def test_adjacent_groups_of_one_family_are_divisions_and_never_scattered(self):
        self.assertEqual(checks(HEADER), [("splitFamily", 6, "yes"), ("splitFamily", 9, "yes")])

    def test_one_family_with_another_between_its_groups_is_scattered(self):
        self.assertEqual(checks(INTERRUPTED), [("scatteredOperation", 8, "")])


if __name__ == "__main__":
    unittest.main()
