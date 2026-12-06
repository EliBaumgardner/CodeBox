import json
import os
import subprocess
import sys
import tempfile
import unittest

TOOL = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "delegate-facts.py")

SETTINGS = """
[delegate]
riskyPaths = ["Source/Processor/Playback/*", "Source/Core/Traversal/*"]
riskyTerms = ["processBlock", "std::atomic"]
agentPaths = ["treejev/*", ".claude/*"]
testRoots = ["Tests"]
writesFewMax = 10
writesManyMin = 100
writesManyFiles = 6
"""


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)


class Facts(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="delegate-facts-")
        write(os.path.join(self.root, ".claude", "research.toml"), SETTINGS)
        write(os.path.join(self.root, "Source", "Editor", "Pane.cpp"), "void Pane::paint()\n{\n}\n")
        write(os.path.join(self.root, "Source", "Processor", "Playback", "Session.cpp"), "void Session::step()\n{\n}\n")
        write(os.path.join(self.root, "treejev", "trees", "tree.json"), "{}\n")
        write(os.path.join(self.root, "Tests", "PaneTests.cpp"), "TEST_CASE(\"paint\") { Pane::paint(); }\n")

    def run_tool(self, lines, root=None, stdin=False):
        text = "\n".join(lines) + "\n"
        command = [sys.executable, TOOL, "--root", root or self.root]
        if stdin:
            command.insert(2, "-")
            return subprocess.run(command, input=text, capture_output=True, text=True)
        path = os.path.join(tempfile.mkdtemp(prefix="editlist-"), "list.txt")
        write(path, text)
        command.insert(2, path)
        return subprocess.run(command, capture_output=True, text=True)

    def facts(self, lines, **options):
        result = self.run_tool(lines, **options)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_located_yes_when_file_and_symbol_exist(self):
        facts = self.facts(["Source/Editor/Pane.cpp | Pane::paint | 4 | draw the outline"])
        self.assertEqual(facts["located"], "yes")
        self.assertEqual(facts["unlocated"], [])

    def test_located_no_names_the_missing_symbol_and_the_missing_file(self):
        facts = self.facts([
            "Source/Editor/Pane.cpp | Pane::missing | 4 | change",
            "Source/Editor/Gone.cpp | Gone::paint | 4 | change",
        ])
        self.assertEqual(facts["located"], "no")
        self.assertEqual(len(facts["unlocated"]), 2)
        self.assertIn("Pane::missing", facts["unlocated"][0])
        self.assertIn("Gone.cpp", facts["unlocated"][1])

    def test_new_code_with_dash_symbol_is_located_even_in_a_new_file(self):
        facts = self.facts(["Source/Editor/New.cpp | - | 30 | new class"])
        self.assertEqual(facts["located"], "yes")

    def test_reach_risky_by_path_glob(self):
        facts = self.facts(["Source/Processor/Playback/Session.cpp | Session::step | 4 | change"])
        self.assertEqual(facts["reach"], "risky")
        self.assertIn("Source/Processor/Playback/*", " ".join(facts["reachHits"]))

    def test_reach_risky_by_term_in_the_change_text(self):
        facts = self.facts(["Source/Editor/Pane.cpp | Pane::paint | 4 | read a std::atomic from the paint call"])
        self.assertEqual(facts["reach"], "risky")
        self.assertIn("std::atomic", " ".join(facts["reachHits"]))

    def test_reach_risky_by_term_in_the_symbol(self):
        facts = self.facts(["Source/Editor/Pane.cpp | processBlock | 4 | change"])
        self.assertEqual(facts["reach"], "risky")

    def test_reach_agent_system_by_path_glob(self):
        facts = self.facts(["treejev/trees/tree.json | - | 6 | add a node"])
        self.assertEqual(facts["reach"], "agentSystem")

    def test_reach_risky_wins_over_agent_system(self):
        facts = self.facts([
            "treejev/trees/tree.json | - | 6 | add a node",
            "Source/Processor/Playback/Session.cpp | Session::step | 4 | change",
        ])
        self.assertEqual(facts["reach"], "risky")

    def test_reach_plain_when_nothing_matches(self):
        facts = self.facts(["Source/Editor/Pane.cpp | Pane::paint | 4 | draw the outline"])
        self.assertEqual(facts["reach"], "plain")
        self.assertEqual(facts["reachHits"], [])

    def test_how_command_only_when_every_change_is_a_refactor_command(self):
        facts = self.facts([
            "Source/Editor/Pane.cpp | Pane::paint | 1 | refactor.replace paint draw",
            "Source/Editor/Pane.cpp | Pane::paint | 1 | refactor.edit batch",
        ])
        self.assertEqual(facts["how"], "command")

    def test_how_written_when_any_change_is_code(self):
        facts = self.facts([
            "Source/Editor/Pane.cpp | Pane::paint | 1 | refactor.replace paint draw",
            "Source/Editor/Pane.cpp | Pane::paint | 6 | add a branch",
        ])
        self.assertEqual(facts["how"], "written")

    def test_writes_few_some_many_by_lines(self):
        few = self.facts(["Source/Editor/Pane.cpp | Pane::paint | 10 | change"])
        some = self.facts(["Source/Editor/Pane.cpp | Pane::paint | 11 | change"])
        many = self.facts(["Source/Editor/Pane.cpp | Pane::paint | 100 | change"])
        self.assertEqual(few["writes"], "few")
        self.assertEqual(some["writes"], "some")
        self.assertEqual(many["writes"], "many")

    def test_writes_adds_lines_across_entries(self):
        facts = self.facts([
            "Source/Editor/Pane.cpp | Pane::paint | 60 | change",
            "Source/Editor/Pane.cpp | - | 40 | add",
        ])
        self.assertEqual(facts["newLines"], 100)
        self.assertEqual(facts["writes"], "many")

    def test_writes_many_by_file_count_and_few_needs_one_file(self):
        names = [f"Source/Editor/F{index}.cpp | - | 1 | add" for index in range(6)]
        self.assertEqual(self.facts(names)["writes"], "many")
        two = self.facts(["Source/Editor/A.cpp | - | 1 | add", "Source/Editor/B.cpp | - | 1 | add"])
        self.assertEqual(two["writes"], "some")
        self.assertEqual(two["files"], 2)

    def test_scale_text_states_files_entries_and_lines(self):
        facts = self.facts(["Source/Editor/Pane.cpp | Pane::paint | 4 | change", "Source/Editor/Pane.cpp | - | 6 | add"])
        self.assertEqual(facts["files"], 1)
        self.assertEqual(facts["entries"], 2)
        self.assertIn("1 file", facts["scale"])
        self.assertIn("2 entries", facts["scale"])
        self.assertIn("10 new lines", facts["scale"])

    def test_check_test_when_an_existing_test_names_the_symbol(self):
        facts = self.facts(["Source/Editor/Pane.cpp | Pane::paint | 4 | change"])
        self.assertEqual(facts["check"], "test")
        self.assertEqual(facts["checkHits"], ["Tests/PaneTests.cpp"])
        self.assertNotIn("check", facts["unfilled"])

    def test_check_not_triggered_by_a_common_word_in_an_unrelated_test(self):
        write(os.path.join(self.root, "Source", "Editor", "Other.cpp"), "void say()\n{\n}\n")
        write(os.path.join(self.root, "Tests", "UnrelatedTests.cpp"), "TEST_CASE(\"x\") { say(); usage(); }\n")
        facts = self.facts(["Source/Editor/Other.cpp | say | 1 | change"])
        self.assertNotIn("check", facts)
        self.assertEqual(facts["checkHits"], [])
        self.assertIn("check", facts["unfilled"])

    def test_check_test_when_a_test_names_the_symbol_part_and_the_edited_file(self):
        write(os.path.join(self.root, "Tests", "IncludesTests.cpp"), "#include \"Pane.h\"\nTEST_CASE(\"y\") { paint(); }\n")
        facts = self.facts(["Source/Editor/Pane.cpp | Pane::paint | 4 | change"])
        self.assertEqual(facts["check"], "test")
        self.assertIn("Tests/IncludesTests.cpp", facts["checkHits"])

    def test_check_hits_list_each_test_file_once_when_a_test_root_repeats(self):
        write(os.path.join(self.root, ".claude", "research.toml"), SETTINGS.replace('testRoots = ["Tests"]', 'testRoots = ["Tests", "./Tests"]'))
        facts = self.facts(["Source/Editor/Pane.cpp | Pane::paint | 4 | change"])
        self.assertEqual(facts["checkHits"], ["Tests/PaneTests.cpp"])

    def test_check_test_when_an_entry_is_itself_a_test_file(self):
        facts = self.facts([
            "Source/Editor/New.cpp | - | 40 | add",
            "Tests/NewTests.cpp | - | 20 | pin the new class",
        ])
        self.assertEqual(facts["check"], "test")

    def test_check_left_unfilled_when_no_test_reaches_the_edit(self):
        facts = self.facts(["Source/Editor/New.cpp | - | 40 | add"])
        self.assertNotIn("check", facts)
        self.assertIn("check", facts["unfilled"])

    def test_the_fields_that_need_judgement_are_always_unfilled(self):
        facts = self.facts(["Source/Editor/Pane.cpp | Pane::paint | 4 | change"])
        for name in ("settled", "brief", "tuned"):
            self.assertIn(name, facts["unfilled"])
            self.assertNotIn(name, facts)

    def test_change_text_may_contain_the_separator(self):
        facts = self.facts(["Source/Editor/Pane.cpp | Pane::paint | 4 | draw a | b split"])
        self.assertEqual(facts["located"], "yes")

    def test_blank_lines_and_hash_lines_are_ignored(self):
        facts = self.facts(["# plan", "", "Source/Editor/Pane.cpp | Pane::paint | 4 | change"])
        self.assertEqual(facts["entries"], 1)

    def test_reads_the_edit_list_from_stdin(self):
        facts = self.facts(["Source/Editor/Pane.cpp | Pane::paint | 4 | change"], stdin=True)
        self.assertEqual(facts["located"], "yes")

    def test_local_settings_override_the_shared_ones(self):
        write(os.path.join(self.root, ".claude", "research.local.toml"), "[delegate]\nwritesFewMax = 3\n")
        facts = self.facts(["Source/Editor/Pane.cpp | Pane::paint | 4 | change"])
        self.assertEqual(facts["writes"], "some")

    def test_without_a_settings_file_everything_is_plain_and_bands_use_defaults(self):
        bare = tempfile.mkdtemp(prefix="delegate-facts-bare-")
        write(os.path.join(bare, "a.py"), "def go():\n    pass\n")
        facts = self.facts(["a.py | go | 4 | change"], root=bare)
        self.assertEqual(facts["reach"], "plain")
        self.assertEqual(facts["writes"], "few")

    def test_absolute_path_outside_the_root_is_located_by_that_path(self):
        other = tempfile.mkdtemp(prefix="delegate-facts-other-")
        target = os.path.join(other, "tool.py")
        write(target, "def run():\n    pass\n")
        facts = self.facts([f"{target} | run | 4 | change"])
        self.assertEqual(facts["located"], "yes")

    def test_malformed_line_exits_two_and_names_the_line(self):
        result = self.run_tool(["Source/Editor/Pane.cpp | Pane::paint | change"])
        self.assertEqual(result.returncode, 2)
        self.assertIn("line 1", result.stderr)

    def test_non_integer_line_count_exits_two(self):
        result = self.run_tool(["Source/Editor/Pane.cpp | Pane::paint | many | change"])
        self.assertEqual(result.returncode, 2)
        self.assertIn("line 1", result.stderr)
        self.assertNotIn("can't open file", result.stderr)

    def test_empty_edit_list_exits_two(self):
        result = self.run_tool(["# nothing"])
        self.assertEqual(result.returncode, 2)
        self.assertIn("no entries", result.stderr)
        self.assertNotIn("can't open file", result.stderr)

    def test_missing_edit_list_file_exits_two(self):
        result = subprocess.run([sys.executable, TOOL, "/nonexistent/list.txt", "--root", self.root], capture_output=True, text=True)
        self.assertEqual(result.returncode, 2)
        self.assertIn("/nonexistent/list.txt", result.stderr)
        self.assertNotIn("can't open file", result.stderr)

    def test_malformed_settings_file_exits_two_and_names_the_file(self):
        write(os.path.join(self.root, ".claude", "research.toml"), "[delegate\nbroken")
        result = self.run_tool(["Source/Editor/Pane.cpp | Pane::paint | 4 | change"])
        self.assertEqual(result.returncode, 2)
        self.assertIn("research.toml", result.stderr)


class Parts(Facts):
    LIST = [
        "[tool] Source/Editor/Pane.cpp | Pane::paint | 20 | draw the outline",
        "[gate] .claude/rules.md | - | 6 | state the rule",
        "[gate] treejev/trees/tree.json | - | 40 | add the tree",
    ]

    def test_each_named_part_is_measured_on_its_own(self):
        facts = self.facts(self.LIST)
        self.assertEqual(sorted(facts["parts"]), ["gate", "tool"])
        self.assertEqual(facts["parts"]["tool"]["reach"], "plain")
        self.assertEqual(facts["parts"]["gate"]["reach"], "agentSystem")
        self.assertEqual(facts["parts"]["tool"]["entries"], 1)
        self.assertEqual(facts["parts"]["gate"]["entries"], 2)
        self.assertEqual(facts["parts"]["gate"]["newLines"], 46)
        self.assertEqual(facts["parts"]["tool"]["paths"], ["Source/Editor/Pane.cpp"])
        self.assertEqual(facts["parts"]["tool"]["located"], "yes")
        self.assertEqual(facts["parts"]["tool"]["check"], "test")
        self.assertEqual(facts["parts"]["tool"]["writes"], "some")
        self.assertIn("1 file", facts["parts"]["tool"]["scale"])

    def test_whole_list_facts_stay_as_they_were(self):
        facts = self.facts(self.LIST)
        self.assertEqual(facts["reach"], "agentSystem")
        self.assertEqual(facts["entries"], 3)
        self.assertEqual(facts["newLines"], 66)

    def test_a_part_whose_entries_differ_in_reach_is_mixed(self):
        facts = self.facts([
            "[one] Source/Editor/Pane.cpp | Pane::paint | 4 | draw",
            "[one] .claude/rules.md | - | 2 | rule",
            "[two] Source/Processor/Playback/Session.cpp | Session::step | 4 | change",
        ])
        self.assertEqual(facts["parts"]["one"]["mixed"], "yes")
        self.assertEqual(facts["parts"]["two"]["mixed"], "no")
        self.assertEqual(facts["mixed"], "yes")
        self.assertEqual(facts["parts"]["two"]["reach"], "risky")

    def test_no_part_is_mixed_when_each_holds_one_kind_of_reach(self):
        facts = self.facts(self.LIST)
        self.assertEqual(facts["parts"]["tool"]["mixed"], "no")
        self.assertEqual(facts["parts"]["gate"]["mixed"], "no")
        self.assertEqual(facts["mixed"], "no")

    def test_entries_with_no_part_name_form_one_part_called_main(self):
        facts = self.facts([
            "Source/Editor/Pane.cpp | Pane::paint | 4 | draw",
            "treejev/trees/tree.json | - | 4 | add",
        ])
        self.assertEqual(list(facts["parts"]), ["main"])
        self.assertEqual(facts["parts"]["main"]["mixed"], "yes")
        self.assertEqual(facts["mixed"], "yes")

    def test_a_part_with_a_missing_symbol_names_it_in_that_part_only(self):
        facts = self.facts([
            "[a] Source/Editor/Pane.cpp | Pane::missing | 4 | change",
            "[b] Source/Editor/Pane.cpp | Pane::paint | 4 | change",
        ])
        self.assertEqual(facts["parts"]["a"]["located"], "no")
        self.assertEqual(facts["parts"]["b"]["located"], "yes")
        self.assertEqual(facts["parts"]["b"]["unlocated"], [])

    def test_a_part_of_refactor_commands_is_a_command_part(self):
        facts = self.facts([
            "[mechanical] Source/Editor/Pane.cpp | Pane::paint | 2 | refactor.encap lift the block",
            "[written] Source/Processor/Playback/Session.cpp | Session::step | 30 | write the loop",
        ])
        self.assertEqual(facts["parts"]["mechanical"]["how"], "command")
        self.assertEqual(facts["parts"]["written"]["how"], "written")
        self.assertEqual(facts["how"], "written")

    def test_a_part_name_with_a_space_exits_two(self):
        result = self.run_tool(["[bad name] Source/Editor/Pane.cpp | Pane::paint | 4 | change"])
        self.assertEqual(result.returncode, 2)
        self.assertIn("line 1", result.stderr)


if __name__ == "__main__":
    unittest.main()
