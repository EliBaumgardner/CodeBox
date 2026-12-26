"""The evaluation ledger: review parsing, rates, judging, alignments and their re-evaluation, the Stop line, post-fix outcomes."""

import contextlib
import datetime
import io
import json
import os
import subprocess
import tempfile
import unittest
from unittest import mock
from pathlib import Path

from treeval import ledger


REVIEW = """# Some audit

> Reviewed 2026-11-19 at abc1234 by Claude. Source: Unreviewed/ProgramAudits/a.md (agy, opus).
> Verdict: Major revision

## Advisor Review

### Claim Ledger
| # | Claim (short, quoted) | Where (current file:line) | Severity (P0-P3) | Verdict | Cause | Evidence / correction |
|---|---|---|---|---|---|---|
| 1 | "X calls Y" | `Source/A.cpp:10` | P1 | Confirmed | | read it |
| 2 | "Z is per block" | `Source/B.cpp:20` | P2 | **Corrected** | misread | detail |
| 3 | "a race in C" | `Source/C.cpp:30` | P0 | Refuted | invented | no such code |
| 4 | "might stall" | `Source/D.cpp:40` | P2 | Unverified | | needs a profile |
| 5 | "old bug" | `Source/E.cpp:50` | P3 | Stale | | fixed in 1234 |

### Missed Findings
| # | Finding | Where (current file:line) | Severity (P0-P3) | Cause |
|---|---|---|---|---|
| 1 | "a real leak" | `Source/F.cpp:60` | P1 | context |
"""


def run(root, *argv):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = ledger.main(["--root", str(root), *argv])
    return code, out.getvalue()


def make_root(min_n=3, postfix_days=1):
    root = Path(tempfile.mkdtemp(prefix="ledger-root-"))
    (root / ".claude").mkdir()
    (root / ".claude" / "research.toml").write_text(f"[evals]\nmin_n = {min_n}\npostfix_days = {postfix_days}\n", encoding="utf-8")
    return root


def rows(root):
    return ledger.load(str(root / ".analyst" / "evals" / "ledger.jsonl"))


class Wilson(unittest.TestCase):
    def test_seven_of_ten_matches_the_hand_computed_interval(self):
        low, high = ledger.wilson(7, 10)
        self.assertAlmostEqual(low, 0.397, places=3)
        self.assertAlmostEqual(high, 0.892, places=3)


class Review(unittest.TestCase):
    def setUp(self):
        os.environ["CLAUDE_CODE_SESSION_ID"] = "s1"
        self.root = make_root()
        self.report = self.root / "review.md"
        self.report.write_text(REVIEW, encoding="utf-8")
        run(self.root, "ledger", "review", str(self.report), "--subject", "analyst:opus")

    def test_rows_for_every_claim_the_miss_and_the_verdict(self):
        kinds = sorted(row["kind"] for row in rows(self.root))
        self.assertEqual(kinds, ["claim"] * 5 + ["miss", "report"])

    def test_precision_leaves_unverified_out_and_counts_corrected_and_stale_valid(self):
        summary = ledger.subject_summary(rows(self.root), "analyst:opus")
        self.assertEqual(summary["rate"], (3, 4))
        self.assertEqual(summary["recall"], (3, 4))
        self.assertEqual(summary["severeRecall"], (1, 2))

    def test_a_second_run_writes_nothing_new(self):
        run(self.root, "ledger", "review", str(self.report), "--subject", "analyst:opus")
        self.assertEqual(len(rows(self.root)), 7)

    def test_the_refuted_claim_and_the_miss_are_the_unaligned_failures(self):
        labels = sorted(row["label"] for row in ledger.unaligned(rows(self.root)))
        self.assertEqual(labels, ["missed", "refuted"])

    def test_cause_and_severity_come_from_their_columns(self):
        refuted = next(row for row in rows(self.root) if row["label"] == "refuted")
        self.assertEqual((refuted["severity"], refuted["cause"]), ("P0", "invented"))

    def test_a_miss_of_part_of_what_decides_the_result_is_recorded_as_coverage(self):
        code, out = run(self.root, "ledger", "add", "--kind", "miss", "--subject", "coordinator:claude", "--label", "missed",
                        "--cause", "coverage")
        self.assertEqual(code, 0)
        added = next(row for row in rows(self.root) if row["id"] == out.split()[0])
        self.assertEqual(added["cause"], "coverage")

    def test_an_overturned_refutation_becomes_a_valid_claim(self):
        refuted = next(row for row in rows(self.root) if row["label"] == "refuted")
        run(self.root, "ledger", "judge", refuted["id"], "overturned", "--note", "the race is real")
        current = rows(self.root)
        self.assertEqual(ledger.subject_summary(current, "analyst:opus")["rate"], (4, 4))
        self.assertEqual(ledger.subject_summary(current, "coordinator:claude")["rate"], (0, 1))

    def test_state_reports_this_sessions_failures_for_the_realign_tree(self):
        code, out = run(self.root, "ledger", "state", "--session", "s1")
        self.assertEqual(json.loads(out)["fresh"], "yes")
        code, out = run(self.root, "ledger", "state", "--session", "other")
        self.assertEqual(out, "")

    def test_realign_off_silences_the_state_and_the_stop_line_and_on_restores_them(self):
        code, out = run(self.root, "realign", "off")
        self.assertEqual(out, "realign: off\n")
        self.assertIn("realign = false", (self.root / ".claude" / "research.local.toml").read_text(encoding="utf-8"))
        code, out = run(self.root, "ledger", "state", "--session", "s1")
        self.assertEqual(out, "")
        code, out = run(self.root, "ledger", "line", "--session", "s1")
        self.assertNotIn("unaligned", out)
        code, out = run(self.root, "realign", "on")
        self.assertEqual(out, "realign: on\n")
        code, out = run(self.root, "ledger", "state", "--session", "s1")
        self.assertEqual(json.loads(out)["fresh"], "yes")
        code, out = run(self.root, "realign")
        self.assertEqual(out, "realign: on\n")

    def test_realign_off_keeps_the_other_settings_in_the_local_file(self):
        local = self.root / ".claude" / "research.local.toml"
        local.write_text("[pipeline]\nanalyst = \"agy\"\n\n[evals]\nmin_n = 5\n", encoding="utf-8")
        run(self.root, "realign", "off")
        run(self.root, "realign", "off")
        values = ledger.settings(self.root)
        self.assertFalse(values["realign"])
        self.assertEqual(values["min_n"], 5)
        self.assertEqual(local.read_text(encoding="utf-8").count("realign"), 1)
        self.assertIn("[pipeline]", local.read_text(encoding="utf-8"))

    def test_the_stop_line_names_the_subject_and_the_unaligned_failures(self):
        code, out = run(self.root, "ledger", "line", "--session", "s1")
        message = json.loads(out)["systemMessage"]
        self.assertIn("analyst:opus 3 of 4", message)
        self.assertIn("2 failures unaligned", message)


class TurnFailures(unittest.TestCase):
    def setUp(self):
        from treeval import labelturn
        self.labelturn = labelturn
        self.root = make_root(min_n=3)
        os.environ["TREEJEV_PROJECT_DIR"] = str(self.root)

    def tearDown(self):
        del os.environ["TREEJEV_PROJECT_DIR"]

    def file(self, turn, label, *extra):
        err = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            code = self.labelturn.main(["file", str(turn), label, "what happened", "--session", "s1", "--root", str(self.root), *extra])
        return code, err.getvalue()

    def testGradingIsIndependentAndRecordsObservedExposure(self):
        run(self.root, "realign", "off")
        history = self.root / "history"
        history.mkdir()
        record = {"sessionId": "s1", "turn": 2, "startedAt": "2026-01-01T00:00:00Z",
                  "treeRuns": [{"treeId": "answer_check", "outcome": "Final Action: send"}],
                  "steps": {"ran": {"status": "completed"}, "unused": {"status": "skipped"}}}
        (history / "000002.json").write_text(json.dumps(record))
        with mock.patch.dict(os.environ, {"TREEJEV_TURN_FILE": str(self.root / "turn.json"), "CODEBOX_REPLAY": ""}):
            self.assertFalse(self.labelturn.switched_off())
            self.file(2, "1")
            grade = rows(self.root)[0]
            self.assertEqual(grade["started_at"], record["startedAt"])
            self.assertEqual(grade["exposures"], ["step:ran", "tree:answer_check"])
            with mock.patch.dict(os.environ, {"CODEBOX_REPLAY": "1"}):
                self.assertTrue(self.labelturn.switched_off())
            (self.root / ".claude/research.local.toml").write_text("[evals]\ngrading=false\nrealign=true\n")
            self.assertTrue(self.labelturn.switched_off())

    def test_a_turn_labelled_0_is_an_unaligned_failure_the_realign_tree_sees(self):
        self.file(1, "1")
        self.file(2, "0", "--cause", "tooling")
        failures = ledger.unaligned(rows(self.root))
        self.assertEqual([(row["subject"], row["cause"]) for row in failures], [("orchestrator:claude", "tooling")])
        code, out = run(self.root, "ledger", "state", "--session", "s1")
        self.assertIn("orchestrator:claude tooling: 1", json.loads(out)["freshList"])
        self.assertIn(failures[0]["id"], json.loads(out)["freshList"])

    def testUnscopedHistoryDoesNotEstablishABaseline(self):
        self.file(1, "1")
        self.file(2, "0", "--cause", "tooling")
        code, out = run(self.root, "align", "open", "--subject", "orchestrator:claude", "--failures", "all", "--cause", "tooling", "--change", "x")
        self.assertIn("baseline 0 of 0", out)
        self.assertEqual(ledger.unaligned(rows(self.root)), [])

    def test_the_label_prompt_says_whether_the_turn_reached_a_stop(self):
        ended = {"steps": {}, "events": [{"event": "UserPromptSubmit"}, {"event": "Stop"}]}
        cut = {"steps": {}, "events": [{"event": "UserPromptSubmit"}, {"event": "PostToolUse"}]}
        self.assertIn("cutShort: no", self.labelturn.gate_facts(ended))
        self.assertIn("cutShort: yes", self.labelturn.gate_facts(cut))
        self.assertNotIn("cutShort", self.labelturn.gate_facts({"steps": {}}))

    def test_a_label_0_without_a_cause_is_refused(self):
        code, err = self.file(2, "0")
        self.assertEqual(code, 2)
        self.assertIn("needs --cause", err)
        self.assertEqual(rows(self.root), [])

    def test_a_second_label_is_refused_unless_it_is_refiled(self):
        self.file(3, "0", "--cause", "reasoning")
        code, err = self.file(3, "1")
        self.assertEqual(code, 1)
        self.assertIn("--refile", err)
        code, err = self.file(3, "1", "--refile")
        self.assertEqual(code, 0)
        self.assertEqual([row["label"] for row in rows(self.root) if row["kind"] == "turn"], ["1"])
        self.assertEqual(ledger.unaligned(rows(self.root)), [])

    def test_a_refile_never_replaces_the_owners_label(self):
        self.file(3, "1", "--source", "owner")
        code, err = self.file(3, "0", "--cause", "noise", "--refile")
        self.assertEqual(code, 1)
        self.assertIn("only the owner", err)
        self.assertEqual([row["label"] for row in rows(self.root) if row["kind"] == "turn"], ["1"])

    def test_an_alignment_stops_waiting_on_a_failure_refiled_as_a_success(self):
        self.file(2, "0", "--cause", "tooling")
        self.file(3, "0", "--cause", "tooling")
        run(self.root, "align", "open", "--subject", "orchestrator:claude", "--failures", "all", "--cause", "tooling", "--change", "x")
        alignment = ledger.alignments(rows(self.root))[0]
        kept, refiled = sorted(ledger.failures(rows(self.root)), key=lambda row: row["unit"])
        code, _ = run(self.root, "align", "replay", alignment["id"], kept["id"], "fixed")
        self.assertEqual(code, 2)
        self.file(3, "1", "--refile")
        status = ledger.alignment_status(ledger.alignments(rows(self.root))[0], rows(self.root), ledger.settings(self.root))
        self.assertEqual(status["targeted"], 1)
        self.assertEqual(status["state"], "open")


class Alignment(unittest.TestCase):
    def setUp(self):
        os.environ["CLAUDE_CODE_SESSION_ID"] = "s1"
        self.root = make_root(min_n=3)
        for label in ("confirmed", "refuted", "refuted", "refuted"):
            run(self.root, "ledger", "add", "--kind", "claim", "--subject", "analyst:opus", "--label", label, "--cause", "misread",
                "--exposure", "tree:check", "--started-at", "2020-01-01T00:00:00Z")
        code, out = run(self.root, "align", "open", "--mechanism", "tree:check", "--finding", "wrong-header", "--subject", "analyst:opus", "--failures", "all", "--cause", "misread",
                        "--change", "brief requires refactor.find callers before a usage claim")
        self.alignment = out.split()[0]
        self.failures = [row["id"] for row in ledger.failures(rows(self.root))]
        self.control = rows(self.root)[0]["id"]
        self.results = self.root / "results.jsonl"
        self.results.write_text("".join(json.dumps({"unit": key, "pass": True}) + "\n" for key in self.failures + [self.control]))

    def status(self):
        return ledger.alignment_status(ledger.alignments(rows(self.root))[0], rows(self.root), ledger.settings(self.root))

    def test_a_reverted_alignment_leaves_its_failures_unaligned_for_the_next_one(self):
        run(self.root, "align", "revert", self.alignment, "--note", "replay repeated")
        self.assertEqual(sorted(row["id"] for row in ledger.unaligned(rows(self.root))), sorted(self.failures))
        code, out = run(self.root, "align", "open", "--subject", "analyst:opus", "--failures", "all", "--cause", "misread",
                        "--change", "brief requires refactor.units before a usage claim")
        self.assertEqual(code, 0)
        self.assertEqual(ledger.unaligned(rows(self.root)), [])

    def test_open_records_the_baseline_and_covers_every_failure_of_that_cause(self):
        self.assertEqual(self.status()["state"], "open")
        self.assertEqual(self.status()["baseline"], {"k": 1, "n": 4})
        self.assertEqual(ledger.unaligned(rows(self.root)), [])

    def test_a_held_replay_on_a_targeted_failure_and_a_fixed_one_on_another_row_are_refused(self):
        passing = next(row["id"] for row in rows(self.root) if row["kind"] == "claim" and row["label"] == "confirmed")
        code, out = run(self.root, "align", "replay", self.alignment, self.failures[0], "held")
        self.assertEqual(code, 2)
        code, out = run(self.root, "align", "replay", self.alignment, passing, "fixed")
        self.assertEqual(code, 2)
        self.assertEqual([row for row in rows(self.root) if row["kind"] == "replay"], [])
        code, out = run(self.root, "align", "replay", self.alignment, passing, "held", "--evidence", str(self.results))
        self.assertEqual(code, 0)

    def test_a_repeated_failure_on_replay_fails_the_alignment(self):
        run(self.root, "align", "replay", self.alignment, self.failures[0], "repeated")
        self.assertEqual(self.status()["state"], "replay-failed")

    def testLinkedEvidenceAndProtectedSuccessAreRequired(self):
        for failure in self.failures:
            code, _ = run(self.root, "align", "replay", self.alignment, failure, "fixed", "--evidence", str(self.results))
            self.assertEqual(code, 0)
        self.assertEqual(self.status()["state"], "replaying")
        self.assertEqual(self.status()["fixed"], 3)
        for unit in ("unknown", self.control):
            code, _ = run(self.root, "align", "replay", self.alignment, unit, "held")
            self.assertEqual(code, 2)
        broken = self.root / "mixed"
        broken.write_text(self.results.read_text() + json.dumps({"unit": self.control, "pass": False}))
        code, _ = run(self.root, "align", "replay", self.alignment, self.control, "held", "--evidence", str(broken))
        self.assertEqual(code, 2)
        run(self.root, "align", "replay", self.alignment, self.control, "held", "--evidence", str(self.results))
        self.assertEqual(self.status()["state"], "replayed")

    def testOnlyExposedLaterCasesCountAndOnlyMatchingFailuresRecur(self):
        for unit in self.failures + [self.control]:
            result = "fixed"
            if unit == self.control:
                result = "held"
            run(self.root, "align", "replay", self.alignment, unit, result, "--evidence", str(self.results))
        for key, exposure, cause, start in [
            ("early", "tree:check", "misread", "2020-01-01T00:00:00Z"), ("other", "tree:unrelated", "misread", ledger.stamp()),
            ("cut", "tree:check", "noise", ledger.stamp()), ("dup", "tree:check", "misread", ledger.stamp()),
            ("dup", "tree:check", "misread", ledger.stamp()), ("different", "tree:check", "misread", ledger.stamp())]:
            finding = "wrong-header"
            if key == "different":
                finding = "different"
            run(self.root, "ledger", "add", "--kind", "claim", "--subject", "analyst:opus", "--unit", key, "--label", "refuted",
                "--finding", finding, "--cause", cause, "--started-at", start, "--exposure", exposure)
        self.assertEqual(self.status()["online"], {"k": 0, "n": 2})
        self.assertEqual(self.status()["recurred"], 1)
        for _ in range(4):
            run(self.root, "ledger", "add", "--kind", "claim", "--subject", "analyst:opus", "--label", "confirmed",
                "--started-at", ledger.stamp(), "--exposure", "tree:check")
        self.assertEqual(self.status()["online"], {"k": 1, "n": 3})
        self.assertEqual(self.status()["state"], "inconclusive")

    def test_a_label_outside_the_kind_is_refused(self):
        code, out = run(self.root, "ledger", "add", "--kind", "step", "--subject", "builder:x", "--label", "maybe")
        self.assertEqual(code, 2)


class Regression(unittest.TestCase):
    def testDistinctIntervalsDetectBothDirections(self):
        from treeval.ledger_stats import onlineStatus
        for label, baseline, state in [("confirmed", 0, "improved"), ("refuted", 20, "regressed")]:
            alignment = {"mechanism": "step:path", "subject": "analyst:x", "baseline": {"k": baseline, "n": 20}}
            start = datetime.datetime.fromisoformat("2021-01-01T00:00:00Z")
            sample = [ledger.make_row("claim", "analyst:x", label, started_at=ledger.stamp(), exposures=["step:path"]) for _ in range(20)]
            self.assertEqual(onlineStatus(alignment, sample, start, 20)["state"], state)


class Outcomes(unittest.TestCase):
    def git(self, *argv, date=None):
        env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t")
        if date:
            env.update(GIT_AUTHOR_DATE=date, GIT_COMMITTER_DATE=date)
        subprocess.run(["git", *argv], cwd=self.root, env=env, check=True, capture_output=True)

    def setUp(self):
        self.root = make_root(postfix_days=1)
        source = self.root / "Source"
        source.mkdir()
        self.file = source / "A.cpp"
        self.file.write_text("int keepThisLineAsItIs = 1;\nint replaceThisLineLater = 2;\n", encoding="utf-8")
        start = datetime.datetime.now().astimezone() - datetime.timedelta(days=3)
        self.git("init", "-q")
        self.git("add", ".")
        self.git("commit", "-qm", "base", date=(start - datetime.timedelta(hours=1)).isoformat())
        values = ledger.settings(self.root)
        ledger.write_fingerprint(values, "run-1", "builder:flash", ["Source/A.cpp"], ["int replaceThisLineLater = 2;"])
        ledger.write_fingerprint(values, "run-2", "builder:flash", ["Source/A.cpp"], ["int keepThisLineAsItIs = 1;"])
        for path in (ledger.fingerprint_dir(values)).glob("*.json"):
            mark = json.loads(path.read_text(encoding="utf-8"))
            mark["date"] = start.isoformat(timespec="seconds")
            path.write_text(json.dumps(mark), encoding="utf-8")
        self.file.write_text("int keepThisLineAsItIs = 1;\nint replacedByTheFix = 3;\n", encoding="utf-8")
        self.git("commit", "-qam", "fix", date=(start + datetime.timedelta(hours=6)).isoformat())

    def test_a_line_removed_inside_the_window_is_re_edited_and_an_untouched_one_held(self):
        run(self.root, "ledger", "outcomes")
        labels = {row["unit"]: row["label"] for row in rows(self.root) if row["kind"] == "outcome"}
        self.assertEqual(labels, {"run-1": "re-edited", "run-2": "held"})

    def test_outcomes_are_recorded_once(self):
        run(self.root, "ledger", "outcomes")
        run(self.root, "ledger", "outcomes")
        self.assertEqual(sum(1 for row in rows(self.root) if row["kind"] == "outcome"), 2)


class Overlap(unittest.TestCase):
    def test_findings_keyed_alike_count_once_and_unique_ones_per_finder(self):
        os.environ["CLAUDE_CODE_SESSION_ID"] = "s1"
        root = make_root()
        worker = root / "worker.tsv"
        worker.write_text("confirmed\t1\tP1\t\tSource/A.cpp:1\t\tleak\nconfirmed\t2\tP2\t\tSource/B.cpp:2\t\trace\nrefuted\t3\tP2\tmisread\tSource/C.cpp:3\t\tghost\n", encoding="utf-8")
        analyst = root / "analyst.tsv"
        analyst.write_text("confirmed\t1\tP1\t\tSource/A.cpp:1\t\tleak\ncorrected\t2\tP2\t\tSource/D.cpp:4\t\tstall\n", encoding="utf-8")
        run(root, "ledger", "batch", str(worker), "--subject", "worker:explore", "--group", "w", "--question", "q1")
        run(root, "ledger", "batch", str(analyst), "--subject", "analyst:opus", "--group", "a", "--question", "q1")
        code, out = run(root, "ledger", "overlap")
        self.assertEqual(out.splitlines(), [
            "q1: analyst:opus found 2 of 3 valid findings, 1 that no other finder did",
            "q1: worker:explore found 2 of 3 valid findings, 1 that no other finder did",
        ])


class BatchNumbers(unittest.TestCase):
    def test_a_claim_number_that_names_another_place_in_the_findings_file_files_nothing(self):
        os.environ["CLAUDE_CODE_SESSION_ID"] = "s1"
        root = make_root()
        findings = root / "findings.md"
        findings.write_text("## Claims\n- /p/Source/A.cpp:10 - one\n- /p/Source/B.cpp:20-24 - two\n\n## Open\nNone.\n", encoding="utf-8")
        checked = root / "checked.tsv"
        checked.write_text("confirmed\t1\tP3\t\tSource/A.cpp:10\t\tone\nconfirmed\t1\tP3\t\tSource/B.cpp:20\t\ttwo\n", encoding="utf-8")
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            code, out = run(root, "ledger", "batch", str(checked), "--subject", "analyst:x", "--group", str(findings))
        self.assertEqual(code, 2)
        self.assertIn("#1 Source/B.cpp:20", err.getvalue())
        self.assertEqual(rows(root), [])
        checked.write_text("confirmed\t1\tP3\t\tSource/A.cpp:10\t\tone\nconfirmed\t2\tP3\t\tSource/B.cpp:20\t\ttwo\n", encoding="utf-8")
        code, out = run(root, "ledger", "batch", str(checked), "--subject", "analyst:x", "--group", str(findings))
        self.assertEqual((code, len(rows(root))), (0, 2))


class WrittenThisTurn(unittest.TestCase):
    def test_only_files_this_turn_wrote_after_the_last_prompt_count(self):
        root = Path(tempfile.mkdtemp(prefix="ledger-transcript-"))
        batch = root / "batch.txt"
        batch.write_text("@@@ Source/Batch.cpp\n<<<\na\n===\nb\n>>>\n", encoding="utf-8")
        def use(name, tool_input, sidechain=False):
            return {"type": "assistant", "isSidechain": sidechain,
                    "message": {"content": [{"type": "tool_use", "name": name, "input": tool_input}]}}
        entries = [
            {"type": "user", "message": {"content": "earlier prompt"}},
            use("Edit", {"file_path": str(root / "Source/Earlier.cpp")}),
            {"type": "user", "message": {"content": "this prompt"}},
            use("Edit", {"file_path": str(root / "Source/Edited.cpp")}),
            use("Write", {"file_path": str(root / "Tests/NotSource.cpp")}),
            use("Bash", {"command": f"refactor.edit --build {batch}"}),
            use("Bash", {"command": "cat Source/OnlyRead.cpp"}),
            use("Edit", {"file_path": str(root / "Source/Subagent.cpp")}, sidechain=True),
        ]
        transcript = root / "t.jsonl"
        transcript.write_text("\n".join(json.dumps(entry) for entry in entries), encoding="utf-8")
        self.assertEqual(ledger.written_this_turn(str(transcript), root), {"Source/Edited.cpp", "Source/Batch.cpp"})


POSITION = """## Position
The note plays twice because mouseUp previews again.

## Claims
- Source/Editor/Canvas/NodeController.cpp:260 - mouseUp previews. quote: "notePreviewGestures.preview (node);"
- Source/Processor/Playback/TraversalSession.cpp:270 - the queue is never cleared. quote: "previewQueue.read (scratch);"

## Would change it
A clear of the queue after it is read.
"""


class Position(unittest.TestCase):
    def setUp(self):
        os.environ["CLAUDE_CODE_SESSION_ID"] = "s1"
        self.root = make_root()
        self.position = self.root / "position.md"
        self.position.write_text(POSITION, encoding="utf-8")
        batch = self.root / "batch.tsv"
        batch.write_text("confirmed\t1\tP2\t\tSource/Editor/Canvas/NodeController.cpp:260\t\tmouseup\n"
                         "refuted\t2\tP2\tmisread\tSource/Processor/Playback/TraversalSession.cpp:270\t\tqueue\n", encoding="utf-8")
        self.subject = "position:claude/opus-5.5"
        run(self.root, "ledger", "batch", str(batch), "--subject", self.subject, "--group", str(self.position), "--question", "double-note")

    def conclude(self, label):
        return run(self.root, "ledger", "add", "--kind", "conclusion", "--subject", self.subject, "--label", label, "--unit", "cause",
                   "--group", str(self.position), "--question", "double-note")

    def test_the_positions_claims_are_rated_like_a_workers(self):
        summary = ledger.subject_summary(rows(self.root), self.subject)
        self.assertEqual((summary["rate"], summary["word"]), ((1, 2), "valid"))

    def test_each_conclusion_row_is_counted_by_what_the_findings_did_to_the_position(self):
        for label in ("kept", "changed", "changed", "overruled"):
            self.assertEqual(self.conclude(label)[0], 0)
        summary = ledger.subject_summary(rows(self.root), self.subject)
        self.assertEqual(summary["conclusions"], {"kept": 1, "changed": 2, "overruled": 1})
        self.assertIn("2 changed", ledger.summary_line(summary))

    def test_a_conclusion_label_other_than_kept_changed_or_overruled_is_refused(self):
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(self.conclude("adopted")[0], 2)

    def test_a_refuted_position_claim_is_not_a_failure_to_realign(self):
        self.assertEqual(ledger.unaligned(rows(self.root)), [])


if __name__ == "__main__":
    unittest.main()
