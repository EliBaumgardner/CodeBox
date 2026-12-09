import json
import os
import subprocess
import sys
import tempfile
import unittest

TOOL = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "home-units.py")

NODE_INFO = """#pragma once

/*
    The plain values that describe a node.
*/

namespace NodeInfo
{

inline constexpr int maximumProbability = 100;
inline constexpr int maximumMidiPitch = 127;
inline constexpr int maximumMidiVelocity = 127;
inline constexpr int minimumTraversalTranspose = -24;

enum class DisplayMode { Pitch, Velocity };

struct Note {
    int pitch;
};

}
"""

TRAVERSAL_INFO = """#pragma once

namespace TraversalInfo
{

struct Settings {
    static constexpr double minimumTempoMultiplier = 0.01;
    int transpose = 0;
};

}
"""

SNAPSHOT = """#pragma once

#define TRUSTED(...)                     \\
    _Pragma("clang diagnostic push")     \\
    __VA_ARGS__

namespace GraphSnapshot
{

struct Node {
    static constexpr int probabilityScale = 100;
};

}
"""


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)


class HomeUnits(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="home-units-")
        write(os.path.join(self.root, ".claude", "refactor.toml"), 'sources = "Source"\n[gates]\nroots = ["Source", "Tests"]\n')
        write(os.path.join(self.root, "Source", "Core", "Model", "NodeInfo.h"), NODE_INFO)
        write(os.path.join(self.root, "Source", "Core", "Model", "TraversalInfo.h"), TRAVERSAL_INFO)
        write(os.path.join(self.root, "Source", "Core", "Model", "GraphSnapshot.h"), SNAPSHOT)
        write(os.path.join(self.root, "Source", "Editor", "Bars", "Titlebar.cpp"),
              "void Titlebar::show() { NodeInfo::DisplayMode mode; int t = NodeInfo::minimumTraversalTranspose; }\n")
        write(os.path.join(self.root, "Source", "Editor", "Nodes", "Node.cpp"),
              "int p = NodeInfo::maximumProbability; int v = NodeInfo::maximumMidiVelocity;\n")
        write(os.path.join(self.root, "Source", "Processor", "Engine.cpp"),
              "int s = GraphSnapshot::Node::probabilityScale; double m = TraversalInfo::Settings::minimumTempoMultiplier;\n"
              "NodeInfo::Note note; int q = NodeInfo::maximumMidiPitch;\n")
        write(os.path.join(self.root, "Source", "Editor", "Menu.cpp"),
              "double m = TraversalInfo::Settings::minimumTempoMultiplier; NodeInfo::Note n;\n")

    def units(self):
        proc = subprocess.run([sys.executable, TOOL, "Source/Core/Model"], cwd=self.root, capture_output=True, text=True, check=True)
        return {unit["name"]: unit for unit in json.loads(proc.stdout)}

    def test_twin_needs_the_same_subject_and_a_matching_role(self):
        units = self.units()
        self.assertIn("GraphSnapshot::Node::probabilityScale", units["NodeInfo::maximumProbability"]["sameValue"])
        self.assertEqual(units["NodeInfo::maximumMidiPitch"]["sameValue"], "none")

    def test_name_carrying_a_sibling_subject_is_measured(self):
        units = self.units()
        self.assertIn("TraversalInfo.h", units["NodeInfo::minimumTraversalTranspose"]["otherSubject"])
        self.assertEqual(units["NodeInfo::maximumProbability"]["otherSubject"], "none")

    def test_users_confined_to_another_layer(self):
        units = self.units()
        self.assertEqual(units["NodeInfo::DisplayMode"]["otherLayerOnly"], "yes")
        self.assertEqual(units["NodeInfo::DisplayMode"]["usersFolder"], "Source/Editor/Bars")
        self.assertEqual(units["NodeInfo::Note"]["otherLayerOnly"], "no")
        self.assertEqual(units["TraversalInfo::Settings::minimumTempoMultiplier"]["otherLayerOnly"], "no")

    def test_macro_continuation_is_one_declaration(self):
        units = self.units()
        self.assertIn("TRUSTED", units)
        self.assertNotIn("_Pragma", units)
        self.assertEqual(units["GraphSnapshot::Node::probabilityScale"]["nested"], "yes")
        self.assertEqual(units["TRUSTED"]["nested"], "no")


if __name__ == "__main__":
    unittest.main()
