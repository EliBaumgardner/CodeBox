"""The unit checks read what a module unit declares: an exported class is a class, an exported
constant is a constant, and a base class that lives in a module unit is found."""

import json
import os
import subprocess
import sys
import tempfile
import unittest

BIN = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

ARROW = """export module App:Arrow;

import std;
import :CanvasArrow;

export class Arrow : public CanvasArrow
{
public:

    Arrow(Node* startNode, Node* endNode, UndoManager& undoManager);

    void place();
};

export namespace ArrowInfo
{

export inline constexpr int maximumArrowLength = 4000;

}

void Arrow::place()
{
    setBounds(left + width, top, width, height);
}
"""

CANVAS_ARROW = """export module Kit:CanvasArrow;

export class CanvasArrow : public Component
{
public:

    virtual void beginLabelEdit();
};
"""

SHAPES = """export module App:Shapes;

export
{

inline constexpr int maximumSides = 12;

class Shape
{
public:

    int sides = 0;
};

}

export {
struct Corner
{
    int angle = 0;
};
}
"""


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)


class ModuleDeclarations(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = os.path.realpath(scratch.name)
        write(os.path.join(self.root, ".claude", "refactor.toml"), 'sources = "Source"\n')
        write(os.path.join(self.root, "Source", "Arrows", "Arrow.cppm"), ARROW)
        write(os.path.join(self.root, "Kit", "Canvas", "CanvasArrow.cppm"), CANVAS_ARROW)
        write(os.path.join(self.root, "Source", "Arrows", "Use.cpp"), "module App;\n\nint length = ArrowInfo::maximumArrowLength;\n")
        write(os.path.join(self.root, "cmake-build-debug", "compile_commands.json"), json.dumps([
            {"directory": os.path.join(self.root, "cmake-build-debug"),
             "file": os.path.join(self.root, "Kit", "Canvas", "CanvasArrow.cppm"),
             "command": "clang++ -I%s -c %s" % (os.path.join(self.root, "Kit", "Include"),
                                                os.path.join(self.root, "Kit", "Canvas", "CanvasArrow.cppm"))}]))

    def run_tool(self, name, *words):
        return subprocess.run([sys.executable, os.path.join(BIN, name)] + list(words), cwd=self.root, capture_output=True, text=True)

    def test_a_constructor_an_exported_class_declares_is_not_a_call(self):
        told = self.run_tool("call-arguments.py", "Source/Arrows/Arrow.cppm").stdout
        self.assertNotIn("arguments of Arrow", told)
        self.assertIn("Source/Arrows/Arrow.cppm:24  arithmetic in the arguments of setBounds", told)

    def test_an_exported_constant_is_a_declaration_and_an_import_is_not(self):
        units = {unit["name"]: unit for unit in json.loads(self.run_tool("home-units.py", "Source").stdout)}
        self.assertIn("ArrowInfo::maximumArrowLength", units)
        self.assertIn("Source/Arrows/Use.cpp", units["ArrowInfo::maximumArrowLength"]["users"])
        self.assertIn("Arrow", units)
        self.assertEqual([name for name in units if name.split("::")[-1] in ("std", "CanvasArrow", "App")], [])

    def test_declarations_in_an_export_block_stand_at_file_scope(self):
        write(os.path.join(self.root, "Source", "Shapes", "Shapes.cppm"), SHAPES)
        units = {unit["name"]: unit["kind"] for unit in json.loads(self.run_tool("home-units.py", "Source/Shapes").stdout)}
        self.assertEqual(units, {"maximumSides": "constant", "Shape": "class", "Corner": "struct"})

    def test_a_base_class_in_a_module_unit_is_found(self):
        found = self.run_tool("base-declares.py", self.root, "Source/Arrows/Arrow.cppm", "Arrow", "beginLabelEdit")
        self.assertEqual(found.returncode, 0)
        self.assertEqual(found.stdout.strip(), os.path.join(self.root, "Kit", "Canvas", "CanvasArrow.cppm"))
        missing = self.run_tool("base-declares.py", self.root, "Source/Arrows/Arrow.cppm", "Arrow", "noSuchFunction")
        self.assertEqual(missing.returncode, 1)


if __name__ == "__main__":
    unittest.main()
