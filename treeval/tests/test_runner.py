import os
import tempfile
import unittest

from treeval import runner
from treeval.tests.support import STUB, make_root, row


class RunRows(unittest.TestCase):
    def setUp(self):
        self.root = make_root()

    def test_predictions_follow_the_final_action_in_input_order(self):
        rows = [row(f"r{i}", "none" if i % 2 else "app", "none" if i % 3 else "app") for i in range(12)]
        results = runner.run_rows(rows, "skill_select", self.root, workers=4, treejev_bin=STUB)
        self.assertEqual([r["id"] for r in results], [r["id"] for r in rows])
        for source, result in zip(rows, results):
            self.assertEqual(result["label"], source["label"])
            self.assertEqual(result["predicted"], source["state"]["stub_action"])
            self.assertEqual(result["confidence"], 0.9)
            self.assertEqual(result["decisionPath"], ["stub"])
            self.assertIsNone(result["error"])

    def test_result_rows_carry_exactly_the_documented_keys(self):
        results = runner.run_rows([row("a", "none", "none")], "skill_select", self.root, treejev_bin=STUB)
        self.assertEqual(set(results[0]), {"id", "label", "predicted", "confidence", "decisionPath", "effects", "error"})

    def test_failures_become_error_predictions_instead_of_exceptions(self):
        rows = [row("crash", "none", "none", stub_crash=True),
                row("garbage", "none", "none", stub_garbage=True),
                row("fine", "none", "none")]
        results = runner.run_rows(rows, "skill_select", self.root, treejev_bin=STUB)
        self.assertEqual([r["predicted"] for r in results], ["error", "error", "none"])
        self.assertIn("boom", results[0]["error"])
        self.assertTrue(results[1]["error"])
        self.assertLessEqual(len(results[0]["error"]), 300)

    def test_a_tree_that_does_not_complete_is_an_error(self):
        results = runner.run_rows([row("a", "none", "none")], "missing_tree", self.root, treejev_bin=STUB)
        self.assertEqual(results[0]["predicted"], "error")
        self.assertIn("tree not found", results[0]["error"])

    def test_cache_skips_the_second_run_and_tree_edits_invalidate_it(self):
        cache = tempfile.mkdtemp(prefix="treeval-cache-")
        counter = os.path.join(tempfile.mkdtemp(), "calls")
        os.environ["STUB_COUNTER"] = counter
        try:
            rows = [row("a", "none", "none"), row("b", "app", "app")]
            first = runner.run_rows(rows, "skill_select", self.root, cache_dir=cache, treejev_bin=STUB)
            second = runner.run_rows(rows, "skill_select", self.root, cache_dir=cache, treejev_bin=STUB)
            with open(counter, encoding="utf-8") as handle:
                self.assertEqual(len(handle.readlines()), 2)
            self.assertEqual(first, second)

            tree = os.path.join(self.root, "treejev", "trees", "skill_select.json")
            with open(tree, "a", encoding="utf-8") as handle:
                handle.write("\n")
            runner.run_rows(rows, "skill_select", self.root, cache_dir=cache, treejev_bin=STUB)
            with open(counter, encoding="utf-8") as handle:
                self.assertEqual(len(handle.readlines()), 4)
        finally:
            del os.environ["STUB_COUNTER"]


class TreeHash(unittest.TestCase):
    def test_hash_changes_with_any_tree_file_and_is_stable_otherwise(self):
        root = make_root()
        first = runner.tree_hash(root)
        self.assertEqual(first, runner.tree_hash(root))
        self.assertRegex(first, r"^[0-9a-f]{64}$")
        with open(os.path.join(root, "treejev", "trees", "other.json"), "w", encoding="utf-8") as handle:
            handle.write("{}")
        self.assertNotEqual(first, runner.tree_hash(root))


if __name__ == "__main__":
    unittest.main()
