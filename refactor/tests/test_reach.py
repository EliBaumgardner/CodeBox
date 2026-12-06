"""The reach walk: which functions a start can run through its calls and the overrides of the
virtuals it calls, what it leaves unwalked, and the chain that leads to one, over a stub clangd
whose call graph is written out by hand."""

import unittest
from unittest import mock

from refactor.reporting import lookup
from refactor.workspace import ROOT

INSIDE = "Source"


def item(rel, line, name, detail=""):
    return {"uri": "file://%s/%s" % (ROOT, rel), "name": name, "detail": detail,
            "selectionRange": {"start": {"line": line, "character": 4}}}


START = item(INSIDE + "/Engine.cpp", 10, "processBlock", "Engine")
STEP = item(INSIDE + "/Engine.cpp", 30, "step", "Engine")
HOST = item(INSIDE + "/Host.h", 5, "advance", "Host")
OVERRIDE = item(INSIDE + "/Dispatcher.cpp", 40, "advance", "Dispatcher")
DOUBLE = item("Tests/Unit/HostDouble.cpp", 8, "advance", "HostDouble")
SEND = item(INSIDE + "/Bridge.cpp", 12, "send", "Bridge")
LIBRARY = item("JUCE/modules/juce_core/maths.h", 90, "roundToInt", "juce")
SYSTEM = {"uri": "file:///usr/include/c++/vector", "name": "push_back", "detail": "std::vector",
          "selectionRange": {"start": {"line": 1, "character": 0}}}
EDITOR = item(INSIDE + "/Editor/Canvas.cpp", 3, "repaintAll", "Canvas")

CALLS = {
    lookup.call_key(START): [(STEP, [14]), (LIBRARY, [16])],
    lookup.call_key(STEP): [(HOST, [33]), (SEND, [35]), (SYSTEM, [36])],
    lookup.call_key(OVERRIDE): [(SEND, [44]), (STEP, [45])],
}
OVERRIDES = {lookup.call_key(HOST): [OVERRIDE, DOUBLE]}


class StubSession:
    def open(self, rel):
        pass

    def call(self, method, params):
        return [START]

    def outgoing_calls(self, caller):
        return CALLS.get(lookup.call_key(caller), [])

    def overrides(self, callee):
        return OVERRIDES.get(lookup.call_key(callee), [])


class ReachTest(unittest.TestCase):
    def walk(self, sources=INSIDE):
        with mock.patch.object(lookup, "name_position", return_value=(INSIDE + "/Engine.cpp", 10, 4)), \
                mock.patch.object(lookup, "SOURCES", sources):
            return lookup.reach_from(StubSession(), [{"name": "processBlock"}])

    def test_reaches_callees_and_the_overrides_of_a_virtual_under_the_source_tree(self):
        reached, _ = self.walk()
        names = sorted(lookup.item_name(entry[0]) for entry in reached.values())
        self.assertEqual(names, ["Bridge::send", "Dispatcher::advance", "Engine::processBlock",
                                 "Engine::step", "Host::advance"])

    def test_marks_a_function_only_an_override_reaches(self):
        reached, _ = self.walk()
        self.assertTrue(reached[lookup.call_key(OVERRIDE)][3])
        self.assertFalse(reached[lookup.call_key(HOST)][3])

    def test_counts_library_system_and_test_functions_without_walking_into_them(self):
        _, left = self.walk()
        self.assertEqual(left, {"in JUCE": 1, "in Tests": 1, "outside the project": 1})

    def test_never_reaches_a_function_no_call_leads_to(self):
        reached, _ = self.walk()
        self.assertNotIn(lookup.call_key(EDITOR), reached)

    def test_keeps_the_first_call_that_reaches_each_function(self):
        reached, _ = self.walk()
        _, parent, line, _ = reached[lookup.call_key(SEND)]
        self.assertEqual(parent, lookup.call_key(STEP))
        self.assertEqual(line, 35)

    def test_a_source_tree_at_the_root_walks_every_project_folder_but_not_outside_it(self):
        reached, left = self.walk(".")
        self.assertIn(lookup.call_key(DOUBLE), reached)
        self.assertIn(lookup.call_key(LIBRARY), reached)
        self.assertEqual(left, {"outside the project": 1})

    def test_chain_runs_from_the_start_through_the_override(self):
        reached, _ = self.walk()
        chain = lookup.chain_to(reached, lookup.call_key(OVERRIDE))
        self.assertEqual([lookup.item_name(entry[0]) for entry in chain],
                         ["Engine::processBlock", "Engine::step", "Dispatcher::advance"])


if __name__ == "__main__":
    unittest.main()
