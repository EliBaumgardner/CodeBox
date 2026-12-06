import unittest

from treeval import score


def result(row_id, label, predicted, confidence=0.9):
    return {"id": row_id, "label": label, "predicted": predicted, "confidence": confidence,
            "decisionPath": [], "error": None if predicted != "error" else "x"}


RESULTS = [
    result("1", "none", "none"),
    result("2", "none", "none"),
    result("3", "none", "app"),
    result("4", "app", "app"),
    result("5", "app", "none"),
    result("6", "docs", "docs"),
    result("7", "none", "error"),
]


class Score(unittest.TestCase):
    def setUp(self):
        self.s = score.score(RESULTS)

    def test_counts_and_majority_baseline(self):
        self.assertEqual(self.s["n"], 7)
        self.assertEqual(self.s["correct"], 4)
        self.assertAlmostEqual(self.s["accuracy"], 4 / 7)
        self.assertEqual(self.s["baseline_label"], "none")
        self.assertAlmostEqual(self.s["baseline_accuracy"], 4 / 7)
        self.assertEqual(self.s["errors"], 1)

    def test_per_label_recall_and_precision(self):
        app = self.s["per_label"]["app"]
        self.assertEqual((app["support"], app["tp"], app["fp"], app["fn"]), (2, 1, 1, 1))
        self.assertAlmostEqual(app["recall"], 0.5)
        self.assertAlmostEqual(app["precision"], 0.5)
        none = self.s["per_label"]["none"]
        self.assertEqual((none["support"], none["tp"], none["fp"], none["fn"]), (4, 2, 1, 2))
        self.assertNotIn("error", self.s["per_label"])

    def test_undefined_ratios_are_none(self):
        s = score.score([result("1", "none", "none"), result("2", "none", "app")])
        self.assertIsNone(s["per_label"]["app"]["recall"])
        self.assertAlmostEqual(s["per_label"]["app"]["precision"], 0.0)

    def test_confusion_and_misses_in_input_order(self):
        self.assertEqual(self.s["confusion"]["none"], {"none": 2, "app": 1, "error": 1})
        self.assertEqual([m["id"] for m in self.s["misses"]], ["3", "5", "7"])
        self.assertEqual(set(self.s["misses"][0]), {"id", "label", "predicted", "confidence"})

    def test_baseline_tie_takes_the_alphabetically_first_label(self):
        s = score.score([result("1", "b", "b"), result("2", "a", "a")])
        self.assertEqual(s["baseline_label"], "a")


class Compare(unittest.TestCase):
    def test_fixed_broken_and_net(self):
        a = [result("1", "app", "none"), result("2", "app", "app"), result("3", "none", "app"), result("4", "none", "none")]
        b = [result("1", "app", "app"), result("2", "app", "none"), result("3", "none", "docs"), result("4", "none", "none")]
        c = score.compare(a, b)
        self.assertEqual(c["fixed"], ["1"])
        self.assertEqual(c["broken"], ["2"])
        self.assertEqual(c["both_wrong"], ["3"])
        self.assertEqual(c["net"], 0)

    def test_mismatched_ids_are_refused(self):
        with self.assertRaises(ValueError):
            score.compare([result("1", "a", "a")], [result("2", "a", "a")])


class Markdown(unittest.TestCase):
    def test_report_shows_totals_baseline_and_optional_misses(self):
        s = score.score(RESULTS)
        text = score.render_markdown(s, "dev run")
        self.assertTrue(text.startswith("# dev run"))
        self.assertIn("Accuracy: 4/7", text)
        self.assertIn("Baseline (none)", text)
        self.assertIn("## Misses", text)
        hidden = score.render_markdown(s, "test run", show_misses=False)
        self.assertNotIn("## Misses", hidden)
        self.assertIn("app", hidden)


if __name__ == "__main__":
    unittest.main()
