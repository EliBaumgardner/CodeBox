"""Unit tests for codebox_core, refactor.workspace, cxx_blocks, history, and cli_args."""

from pathlib import Path
import tempfile
import unittest

from codebox_core.cmake import main_target
from codebox_core.config import DEFAULT_AGY_FALLBACK_MODEL, load_layered_toml, overlay
from refactor.cli_args import build_parser, extract_select_index, reorder_subcommand_args
from refactor.history import line_summary, styled_line_summary
from refactor.reading.cxx_blocks import Statement, dependency, opens_lambda, type_family
from refactor.reporting import colors
from refactor.workspace import Workspace


class CoreConfigTests(unittest.TestCase):
    def test_overlay_merges_nested_dicts_without_mutating_base_nested(self):
        base = {"a": 1, "nested": {"x": 10, "y": 20}}
        merged = overlay(dict(base), {"nested": {"y": 99, "z": 30}})
        self.assertEqual(merged["nested"], {"x": 10, "y": 99, "z": 30})
        self.assertEqual(base["nested"]["y"], 20)

    def test_load_layered_toml_applies_local_override(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = root / "refactor.toml"
            local = root / "refactor.local.toml"
            cfg.write_text('sources = "Source"\nbuild_dir = "build"\n', encoding="utf-8")
            local.write_text('build_dir = "cmake-build-debug"\n', encoding="utf-8")
            loaded = load_layered_toml(str(cfg), {"sources": "src", "build_dir": "out"})
            self.assertEqual(loaded["sources"], "Source")
            self.assertEqual(loaded["build_dir"], "cmake-build-debug")

    def test_main_target_prefers_standalone_then_project(self):
        self.assertEqual(main_target(["App_Tests", "App_Standalone", "App"], ["App_Tests"], "App"), "App_Standalone")
        self.assertEqual(main_target(["App_Tests", "Helper", "App"], ["App_Tests"], "App"), "App")
        self.assertTrue(DEFAULT_AGY_FALLBACK_MODEL)


class WorkspaceTests(unittest.TestCase):
    def test_workspace_from_root_is_isolated(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "Source").mkdir()
            (root / "Source" / "Foo.cpp").write_text("int x = 1;\n", encoding="utf-8")
            (root / ".claude").mkdir()
            (root / ".claude" / "refactor.toml").write_text(
                'sources = "Source"\nbuild_target = "Demo"\n', encoding="utf-8"
            )
            ws = Workspace.from_root(str(root))
            self.assertEqual(ws.sources, "Source")
            self.assertEqual(ws.source_files(), ["Source/Foo.cpp"])
            self.assertEqual(ws.build_targets(["Source/Foo.cpp"]), ["Demo"])
            self.assertEqual(ws.read("Source/Foo.cpp"), "int x = 1;\n")


class CxxBlocksTests(unittest.TestCase):
    def test_type_family_and_dependency(self):
        self.assertEqual(type_family("const int count = 0;"), "const int")
        self.assertEqual(type_family("std::vector<int> items;"), "std::vector<>")
        self.assertEqual(type_family("Foo* ptr = nullptr;"), "pointer")

        s1 = Statement(1, 1, "int a = 1;", "int a = 1;")
        s2 = Statement(2, 2, "int b = a + 2;", "int b = a + 2;")
        self.assertTrue(dependency(s2, [s1], "before it", {"a", "b"}).startswith("yes"))

    def test_opens_lambda_detects_capture_list(self):
        code = "auto fn = [x](int y) noexcept { return x + y; };"
        brace = code.index("{")
        self.assertTrue(opens_lambda(code, brace))

    def test_opens_lambda_rejects_subscript_operator_body(self):
        code = "constexpr auto& operator[](this auto& table, Enum key) noexcept [[clang::nonblocking]] { return table.rows[0]; }"
        brace = code.index("{")
        self.assertFalse(opens_lambda(code, brace))


class HistoryAndCliTests(unittest.TestCase):
    def test_styled_line_summary_with_color_enabled_does_not_raise(self):
        try:
            colors.set_color_mode("always")
            out = styled_line_summary("a\nb\n", "a\nc\nd\n")
            self.assertIn("+2", out)
            self.assertIn("-1", out)
        finally:
            colors.set_color_mode("auto")

    def test_line_summary_unchanged(self):
        self.assertEqual(line_summary("same\n", "same\n"), "unchanged")

    def test_extract_select_index_and_reorder(self):
        words, idx = extract_select_index(["Source/Audio", "select:3", "all"])
        self.assertEqual(words, ["Source/Audio", "all"])
        self.assertEqual(idx, 3)

        ap, _, _ = build_parser()
        reordered = reorder_subcommand_args(ap, ["find", "repeating", "--summary", "numlines > 3"])
        self.assertEqual(reordered, ["find", "repeating", "numlines > 3", "--summary"])


if __name__ == "__main__":
    unittest.main()
