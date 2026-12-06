import contextlib
import io
import json
import os
import tempfile
import unittest

from treeval import cli
from treeval.tests.support import STUB, make_root, read_jsonl, row, write_jsonl


def run_cli(*argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = cli.main(list(argv))
    return code, out.getvalue(), err.getvalue()


class Split(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="treeval-split-")
        self.dataset = os.path.join(self.dir, "labels.jsonl")
        rows = [row(f"n{i}", "none", "none") for i in range(20)] + [row(f"a{i}", "app", "app") for i in range(10)]
        write_jsonl(self.dataset, rows)

    def split(self, name, seed="7"):
        out = os.path.join(self.dir, name)
        code, _, err = run_cli("split", "--dataset", self.dataset, "--out", out, "--seed", seed, "--test-fraction", "0.4")
        self.assertEqual(code, 0, err)
        return read_jsonl(out)

    def test_stratified_deterministic_and_order_preserving(self):
        first = self.split("a.jsonl")
        self.assertEqual(first, self.split("b.jsonl"))
        self.assertEqual([r["id"] for r in first], [f"n{i}" for i in range(20)] + [f"a{i}" for i in range(10)])
        tests = [r for r in first if r["split"] == "test"]
        self.assertEqual(sum(r["label"] == "none" for r in tests), 8)
        self.assertEqual(sum(r["label"] == "app" for r in tests), 4)
        self.assertEqual({r["split"] for r in first}, {"dev", "test"})

    def test_another_seed_gives_another_split(self):
        self.assertNotEqual(self.split("a.jsonl", "7"), self.split("c.jsonl", "8"))


class Run(unittest.TestCase):
    def setUp(self):
        self.root = make_root()
        self.dir = tempfile.mkdtemp(prefix="treeval-run-")
        self.out = os.path.join(self.dir, "out")
        self.dataset = os.path.join(self.dir, "split.jsonl")
        write_jsonl(self.dataset, [
            row("d1", "none", "none", split="dev"),
            row("d2", "app", "none", split="dev"),
            row("t1", "app", "app", split="test"),
            row("t2", "none", "app", split="test"),
        ])

    def run_split(self, split, *extra):
        return run_cli("run", "--dataset", self.dataset, "--tree", "skill_select", "--root", self.root,
                       "--split", split, "--out", self.out, "--treejev-bin", STUB, "--workers", "2", *extra)

    def test_dev_run_writes_results_score_report_and_log(self):
        code, stdout, err = self.run_split("dev", "--note", "first try")
        self.assertEqual(code, 0, err)
        self.assertIn("Accuracy: 1/2", stdout)
        runs = os.listdir(os.path.join(self.out, "runs"))
        self.assertEqual(len(runs), 1)
        run_dir = os.path.join(self.out, "runs", runs[0])
        self.assertTrue(runs[0].endswith("-dev"))
        results = read_jsonl(os.path.join(run_dir, "results.jsonl"))
        self.assertEqual([r["id"] for r in results], ["d1", "d2"])
        with open(os.path.join(run_dir, "score.json"), encoding="utf-8") as handle:
            self.assertEqual(json.load(handle)["correct"], 1)
        with open(os.path.join(run_dir, "report.md"), encoding="utf-8") as handle:
            self.assertIn("## Misses", handle.read())
        with open(os.path.join(self.out, "runs.tsv"), encoding="utf-8") as handle:
            lines = handle.read().splitlines()
        self.assertEqual(lines[0].split("\t"), ["date", "split", "tree_hash", "n", "correct", "accuracy", "note", "run_dir"])
        self.assertEqual(lines[1].split("\t")[1], "dev")
        self.assertEqual(lines[1].split("\t")[6], "first try")

    def test_two_runs_in_the_same_second_get_separate_directories(self):
        self.assertEqual(self.run_split("dev")[0], 0)
        self.assertEqual(self.run_split("dev")[0], 0)
        self.assertEqual(len(os.listdir(os.path.join(self.out, "runs"))), 2)

    def test_test_split_needs_final_and_writes_nothing_without_it(self):
        code, _, err = self.run_split("test")
        self.assertEqual(code, 2)
        self.assertIn("--final", err)
        self.assertFalse(os.path.exists(os.path.join(self.out, "runs")))

    def test_final_test_run_is_ledgered_once_and_hides_prompts_and_misses(self):
        code, stdout, err = self.run_split("test", "--final", "--note", "frozen v3")
        self.assertEqual(code, 0, err)
        self.assertNotIn("## Misses", stdout)
        self.assertNotIn("prompt text", stdout)
        with open(os.path.join(self.out, "test-ledger.tsv"), encoding="utf-8") as handle:
            ledger = [line.split("\t") for line in handle.read().splitlines()]
        self.assertEqual(len(ledger), 1)
        self.assertIn("frozen v3", ledger[0])

        code, _, err = self.run_split("test", "--final")
        self.assertEqual(code, 3)
        self.assertIn("--allow-retest", err)

        code, _, _ = self.run_split("test", "--final", "--allow-retest")
        self.assertEqual(code, 0)
        with open(os.path.join(self.out, "test-ledger.tsv"), encoding="utf-8") as handle:
            ledger = [line.split("\t") for line in handle.read().splitlines()]
        self.assertEqual(len(ledger), 2)
        self.assertIn("retest", ledger[1])

    def test_no_output_file_ever_contains_prompt_text(self):
        self.run_split("dev")
        self.run_split("test", "--final")
        for folder, _, files in os.walk(self.out):
            for name in files:
                with open(os.path.join(folder, name), encoding="utf-8") as handle:
                    self.assertNotIn("prompt text", handle.read(), name)


class Compare(unittest.TestCase):
    def test_compare_two_run_directories(self):
        root = make_root()
        out = tempfile.mkdtemp(prefix="treeval-cmp-")
        dataset = os.path.join(out, "split.jsonl")
        write_jsonl(dataset, [row("d1", "app", "none", split="dev"), row("d2", "none", "none", split="dev")])
        args = ["run", "--dataset", dataset, "--tree", "skill_select", "--root", root, "--split", "dev",
                "--out", out, "--treejev-bin", STUB]
        self.assertEqual(run_cli(*args)[0], 0)
        write_jsonl(dataset, [row("d1", "app", "app", split="dev"), row("d2", "none", "app", split="dev")])
        self.assertEqual(run_cli(*args)[0], 0)
        first, second = sorted(os.listdir(os.path.join(out, "runs")))
        code, stdout, _ = run_cli("compare", "--a", os.path.join(out, "runs", first), "--b", os.path.join(out, "runs", second))
        self.assertEqual(code, 0)
        self.assertIn("Fixed: 1", stdout)
        self.assertIn("Broken: 1", stdout)
        self.assertIn("Net: 0", stdout)


if __name__ == "__main__":
    unittest.main()
