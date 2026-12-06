import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from refactor.editing.encapsulate import visible_declarations


class LambdaParametersAreInScope(unittest.TestCase):
    """A selection inside a lambda body sees the lambda's own parameters, so lifting it must pass
    them in."""

    def test_open_lambda_parameter_is_visible(self):
        pre = ["    nodeCanvas.onActiveToolChanged = [this](NodeCanvas::CanvasTool tool) {"]
        decls = visible_declarations(pre, "BottomBar::BottomBar(NodeCanvas& nodeCanvas)")
        self.assertEqual(decls.get("tool"), "NodeCanvas::CanvasTool")
        self.assertEqual(decls.get("nodeCanvas"), "NodeCanvas&")

    def test_closed_lambda_parameter_is_not_visible(self):
        pre = ["    auto add = [this](int itemId) {",
               "        use(itemId);",
               "    };",
               "    const int count = 2;"]
        decls = visible_declarations(pre, "void Bar::configure()")
        self.assertNotIn("itemId", decls)
        self.assertEqual(decls.get("count"), "const int")


if __name__ == "__main__":
    unittest.main()
