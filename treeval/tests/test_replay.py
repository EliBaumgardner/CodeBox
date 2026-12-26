import io
import hashlib
import os
import json
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from treeval import labelturn, promptrows, replay, snapshot, versions


def prompt_row(row_id, session, index, label=None, prompt="do it", snapshot_pointer=None, dirty=True, started="2026-11-01T00:00:00Z", turn=None):
    return {"id": row_id, "session": session, "index": index, "prompt": prompt, "response": f"response {row_id}", "started_at": started,
            "label": {"value": label} if label is not None else None, "snapshot": snapshot_pointer,
            "versions": {"project": "abc123", "dirty": {"project": dirty}}, "treejev": {"turn": turn} if turn is not None else None}


EXACT = {"manifest": "m1", "repos": {"project": {"head": "head1", "patch": "p1", "dirty": True}}}


class Splits(unittest.TestCase):
    def test_first_split_puts_the_newest_sessions_in_test(self):
        started = {f"s{number}": f"2026-11-{number + 1:02d}" for number in range(10)}
        splits = replay.assign_splits(started, {}, 0.3)
        self.assertEqual(sorted(session for session, split in splits.items() if split == "test"), ["s7", "s8", "s9"])

    def test_assigned_sessions_never_move_and_new_ones_keep_the_test_share(self):
        existing = {"a": "dev", "b": "dev", "c": "test"}
        started = {"a": "1", "b": "2", "c": "3", "d": "4", "e": "5", "f": "6"}
        splits = replay.assign_splits(started, existing, 0.3)
        self.assertEqual({key: splits[key] for key in existing}, existing)
        self.assertEqual(sum(1 for split in splits.values() if split == "test"), 2)


    def test_only_sessions_with_a_label_are_assigned(self):
        rows = [prompt_row("s-1", "s", 1, label=1), prompt_row("t-1", "t", 1, label=None)]
        self.assertEqual(list(replay.session_starts(rows)), ["s"])


class Versions(unittest.TestCase):
    def test_codebox_running_from_the_plugin_cache_is_named_by_its_source_repository(self):
        cache = Path(tempfile.mkdtemp(prefix="plugin-cache-"))
        (cache / ".claude-plugin").mkdir()
        (cache / ".claude-plugin" / "plugin.json").write_text('{"version": "9.9.9"}')
        source = Path(tempfile.mkdtemp(prefix="plugin-source-"))
        (source / ".git").mkdir()
        marketplaces = cache / "known_marketplaces.json"
        marketplaces.write_text(json.dumps({"codebox": {"source": {"path": str(source)}}}))
        with mock.patch.object(versions, "CODEBOX_ROOT", cache), mock.patch.object(versions, "MARKETPLACES", marketplaces):
            self.assertEqual(versions.codebox_repo(), source)
            self.assertEqual(versions.installed_plugin_version(), "9.9.9")
        with mock.patch.object(versions, "CODEBOX_ROOT", source):
            self.assertEqual(versions.codebox_repo(), source)


class Suite(unittest.TestCase):
    def testActiveGradeSupersedesCachedLabelAndNoiseIsExcluded(self):
        tasks = [prompt_row("s-1", "s", 1, label=0, turn=1), prompt_row("s-2", "s", 2, turn=2), prompt_row("s-3", "s", 3, label=0, turn=3)]
        grade = {"id": "a", "kind": "turn", "subject": labelturn.SUBJECT, "unit": "turn-s-1", "label": "1"}
        ledger = [grade, dict(grade, unit="turn-s-2", label="0"), dict(grade, unit="turn-s-3", cause="noise")]
        with mock.patch.object(labelturn, "prompt_rows", return_value=tasks), mock.patch.object(replay.ledger, "load", return_value=ledger):
            updated = replay.gradedPrompts(Path.cwd())
        self.assertEqual([r["label"] and r["label"]["value"] for r in updated], ["1", "0", None])

    def testDirtyToolAndRuntimeMustMatchRecordedPins(self):
        task = {"fidelity": "exact", "runtime": {"bundle": "v1"}, "repos": {"treejev": {"head": "h", "dirty": True, "patch": "b"}}}
        key = {"arm": "recorded", "tools": {"treejev": {"head": "h", "patch": "b"}}, "runtime": {"bundle": "v1"}}
        self.assertEqual(replay.mismatchedPin(task, key), "")
        task["repos"]["treejev"]["patch"] = "changed"
        self.assertIn("treejev", replay.mismatchedPin(task, key))
        task["runtime"] = {}
        self.assertIn("runtime", replay.mismatchedPin(task, key))

    def testReplayUsesOnlyFrozenVerifiedDraft(self):
        digest = hashlib.sha256(b"original").hexdigest()
        run = {"treeId": "answer_check", "state": {"answer": {"file": "/tmp/rewritten"}}, "draftSha256": digest}
        with tempfile.TemporaryDirectory() as folder, mock.patch.dict(os.environ, {"TREEJEV_REPLAY_DRAFTS": folder}):
            self.assertIsNone(replay.replayState(run))
            path = Path(folder) / (digest + ".md")
            path.write_text("original\n")
            path.chmod(0o600)
            self.assertEqual(replay.replayState(run)["answer"], "original\n")
            path.write_text("replacement")
            self.assertIsNone(replay.replayState(run))

    def test_fidelity_follows_what_was_saved(self):
        self.assertEqual(replay.fidelity_of(prompt_row("x", "s", 1, snapshot_pointer=EXACT)), "exact")
        self.assertEqual(replay.fidelity_of(prompt_row("x", "s", 1, dirty=False)), "commit")
        self.assertEqual(replay.fidelity_of(prompt_row("x", "s", 1, dirty=True)), "approximate")

    def test_tasks_are_labelled_owner_prompts_with_the_next_message_and_the_saved_state(self):
        rows = [prompt_row("s-1", "s", 1, label=0, snapshot_pointer=EXACT), prompt_row("s-2", "s", 2, prompt="no, the other bar", label=1, dirty=False),
                prompt_row("s-3", "s", 3, prompt="<task-notification>done", label=1, dirty=False), prompt_row("s-4", "s", 4, label=None, dirty=False),
                prompt_row("t-1", "t", 1, label=1, dirty=True)]
        tasks = replay.suite_tasks(rows, {"s": "dev", "t": "test"}, ("exact", "commit"))
        self.assertEqual([task["id"] for task in tasks], ["s-1", "s-2"])
        self.assertEqual((tasks[0]["head"], tasks[0]["patch"], tasks[0]["manifest"], tasks[0]["reaction"]), ("head1", "p1", "m1", "no, the other bar"))
        self.assertEqual((tasks[1]["head"], tasks[1]["patch"], tasks[1]["label"]), ("abc123", None, "1"))

    def test_a_task_carries_the_turn_unit_its_failure_row_names(self):
        rows = [prompt_row("s-4", "s", 4, label=0, dirty=False, turn=2), prompt_row("s-5", "s", 5, label=1, dirty=False)]
        tasks = replay.suite_tasks(rows, {"s": "dev"}, ("commit",))
        self.assertEqual([task["unit"] for task in tasks], ["turn-s-2", "prompt-s-5"])


class Transcript(unittest.TestCase):
    RECORDS = [{"type": "user", "uuid": "u1", "message": {"content": "first"}, "cwd": "/repo", "sessionId": "old"},
               {"type": "assistant", "uuid": "a1", "message": {"content": [{"type": "text", "text": "ok"}]}, "cwd": "/repo/Source", "sessionId": "old"},
               {"type": "user", "uuid": "u2", "message": {"content": "second"}, "cwd": "/repo", "sessionId": "old"}]

    def test_prefix_stops_before_the_replayed_prompt(self):
        self.assertEqual([record["uuid"] for record in replay.prefix_records(self.RECORDS, 2)], ["u1", "a1"])
        self.assertEqual(replay.prefix_records(self.RECORDS, 1), [])
        self.assertIsNone(replay.prefix_records(self.RECORDS, 5))

    def test_forked_transcript_moves_the_session_and_working_folders(self):
        text = replay.forked_transcript(self.RECORDS[:2], Path("/repo"), Path("/tmp/w/repo"), "new")
        self.assertIn('"sessionId": "new"', text)
        self.assertIn('"cwd": "/tmp/w/repo/Source"', text)
        self.assertNotIn('"old"', text)


class SetupFiles(unittest.TestCase):
    def test_memory_goes_to_the_worktrees_memory_folder_and_user_files_stay_untouched(self):
        worktree = Path(tempfile.mkdtemp(prefix="replay-worktree-"))
        memory = Path(tempfile.mkdtemp(prefix="replay-memory-"))
        files = {".claude/settings.json": b"{}", f"{snapshot.MEMORY_KEY}/MEMORY.md": b"- m", f"{snapshot.USER_KEY}/CLAUDE.md": b"user"}
        with mock.patch.object(snapshot, "memory_dir", return_value=memory):
            replay.write_setup(files, worktree)
        self.assertEqual((worktree / ".claude" / "settings.json").read_bytes(), b"{}")
        self.assertEqual((memory / "MEMORY.md").read_bytes(), b"- m")
        self.assertFalse((worktree / snapshot.USER_KEY).exists())


class Plugins(unittest.TestCase):
    def test_the_worktree_gets_the_projects_own_plugin_installs_and_nothing_else_changes(self):
        project = {"scope": "project", "projectPath": "/repo", "installPath": "/cache/0.17.83", "version": "0.17.83"}
        user = {"scope": "user", "installPath": "/cache/0.17.32", "version": "0.17.32"}
        other = {"scope": "project", "projectPath": "/other", "installPath": "/cache/0.17.0"}
        registry = {"version": 2, "plugins": {"codebox@codebox": [user, project, other]}}
        copied = replay.worktree_registry(registry, Path("/repo"), Path("/tmp/w/repo"))
        self.assertEqual(copied["plugins"]["codebox@codebox"][-1], project | {"projectPath": "/tmp/w/repo"})
        self.assertEqual(copied["plugins"]["codebox@codebox"][:3], [user, project, other])
        self.assertEqual(len(registry["plugins"]["codebox@codebox"]), 3)


class Submodules(unittest.TestCase):
    def test_a_worktree_gets_each_submodule_at_the_commit_it_records(self):
        def git(repo, *args):
            subprocess.run(["git", "-C", str(repo), "-c", "protocol.file.allow=always", "-c", "user.email=t@e", "-c", "user.name=t", *args],
                           check=True, capture_output=True)
        base = Path(tempfile.mkdtemp(prefix="replay-submodule-")).resolve()
        library, project, worktree = base / "library", base / "project", base / "worktree"
        for repo in (library, project):
            repo.mkdir()
            git(repo, "init", "-q")
        (library / "lib.txt").write_text("old\n")
        git(library, "add", "-A")
        git(library, "commit", "-q", "-m", "old")
        git(project, "submodule", "add", "-q", str(library), "Library")
        git(project, "commit", "-q", "-m", "add library")
        (library / "lib.txt").write_text("new\n")
        git(library, "commit", "-q", "-am", "new")
        git(project / "Library", "pull", "-q", "origin", "HEAD")
        git(project, "worktree", "add", "-q", "--detach", str(worktree), "HEAD")
        self.assertEqual(replay.checked_out_submodules(project, worktree), "")
        self.assertEqual((worktree / "Library" / "lib.txt").read_text(), "old\n")


class Scoring(unittest.TestCase):
    def testGradeIncludesWholeArtifactsAndJudgeFailuresStaySeparate(self):
        longText = "opening" + "x" * 20000 + "ending"
        task = {"label": "0", "prompt": longText, "response": longText, "reaction": longText}
        result = {"ok": True, "response": "delivered", "messages": longText, "checks": [], "changed": ["A"]}
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(replay.headless, "judge") as judge:
            patch = Path(folder) / "diff"
            patch.write_text(longText)
            result["diff_file"] = str(patch)
            judge.return_value = {"answer": None, "error": "unavailable", "cost_usd": 0}
            self.assertEqual(replay.judged(task, result, "model")["error"], "unavailable")
            prompt = judge.call_args.args[0]
            self.assertEqual(prompt.count(longText), 5)
            self.assertIn("delivered", prompt)
            self.assertFalse(replay.judged(task, dict(result, response=""), "model")["pass"])
            self.assertEqual(judge.call_count, 1)

    def test_a_failed_check_fails_the_run_without_asking_the_judge(self):
        task = {"id": "s-1", "label": "0", "prompt": "p", "response": "r", "reaction": "no"}
        result = {"ok": True, "error": None, "checks": [{"cmd": "make", "passed": False}], "response": "new", "changed": []}
        with mock.patch.object(replay.headless, "judge") as judge:
            scored = replay.judged(task, result, "sonnet")
        judge.assert_not_called()
        self.assertFalse(scored["pass"])

    def test_the_judge_is_asked_to_check_the_owners_correction_on_a_failed_turn(self):
        task = {"id": "s-1", "label": "0", "prompt": "p", "response": "r", "reaction": "you moved the wrong bar"}
        result = {"ok": True, "error": None, "checks": [], "response": "new", "changed": ["Source/A.cpp"]}
        with mock.patch.object(replay.headless, "judge", return_value={"answer": {"pass": "yes", "reason": "fixed"}, "error": None, "cost_usd": 0.1}) as judge:
            scored = replay.judged(task, result, "sonnet")
        prompt = judge.call_args.args[0]
        self.assertIn("you moved the wrong bar", prompt)
        self.assertIn(replay.JUDGE_GOAL["0"], prompt)
        self.assertTrue(scored["pass"])

    def test_the_judge_reads_every_message_of_the_turn_and_the_diff_not_only_the_last_message(self):
        task = {"id": "s-1", "label": "0", "prompt": "p", "response": "r", "reaction": "why two flags?"}
        with tempfile.TemporaryDirectory() as folder:
            diff_file = Path(folder) / "diff.patch"
            diff_file.write_text("+    bool previewToolWasActive = false;\n", encoding="utf-8")
            result = {"ok": True, "error": None, "checks": [], "response": "Since the reply above: nothing has changed.",
                      "messages": "I added one mode enum.\n\n---\n\nSince the reply above: nothing has changed.",
                      "diff_file": str(diff_file), "changed": ["Source/A.h"]}
            with mock.patch.object(replay.headless, "judge", return_value={"answer": {"pass": "no", "reason": "two flags"}, "error": None, "cost_usd": 0.1}) as judge:
                replay.judged(task, result, "sonnet")
        prompt = judge.call_args.args[0]
        self.assertIn("I added one mode enum.", prompt)
        self.assertIn("previewToolWasActive", prompt)

    def test_turn_messages_are_the_assistant_texts_after_the_replayed_prompt(self):
        records = [{"type": "user", "message": {"content": "p"}}, {"type": "assistant", "message": {"content": [{"type": "text", "text": "old answer"}]}},
                   {"type": "user", "message": {"content": "p"}}, {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Edit"}]}},
                   {"type": "assistant", "message": {"content": [{"type": "text", "text": "first"}]}},
                   {"type": "user", "message": {"content": [{"type": "tool_result", "content": "ok"}]}},
                   {"type": "assistant", "message": {"content": [{"type": "text", "text": "last"}]}}]
        with tempfile.TemporaryDirectory() as folder:
            transcript = Path(folder) / "s.jsonl"
            transcript.write_text("\n".join(json.dumps(record) for record in records), encoding="utf-8")
            self.assertEqual(replay.turn_messages(transcript, "p"), "first\n\n---\n\nlast")

    def test_summary_separates_originally_failed_from_originally_passed(self):
        tasks = [{"id": "a", "label": "0"}, {"id": "b", "label": "1"}]
        results = [{"task": "a", "pass": True, "cost_usd": 1.0, "error": None}, {"task": "a", "pass": False, "cost_usd": 1.0, "error": None},
                   {"task": "b", "pass": True, "cost_usd": 1.0, "error": None, "judge_cost_usd": 0.5}]
        summary = replay.summary_of(tasks, results)
        self.assertEqual(summary["groups"], {"fixed": {"passed": 1, "runs": 2}, "held": {"passed": 1, "runs": 1}})
        self.assertEqual(summary["cost_usd"], 3.5)

    def test_a_run_that_could_not_replay_is_an_error_and_left_out_of_the_rates(self):
        tasks = [{"id": "a", "label": "0"}, {"id": "b", "label": "1"}]
        results = [{"task": "a", "pass": False, "cost_usd": 0.0, "error": "You've hit your 5-hour limit"},
                   {"task": "b", "pass": True, "cost_usd": 1.0, "error": None}]
        summary = replay.summary_of(tasks, results)
        self.assertEqual(summary["groups"], {"fixed": {"passed": 0, "runs": 0}, "held": {"passed": 1, "runs": 1}})
        self.assertEqual(summary["errors"], 1)

    def test_a_session_that_ends_in_an_error_reply_is_recorded_as_an_error(self):
        task = {"id": "s-1", "session": "s", "index": 1, "prompt": "p"}
        args = mock.Mock(arm="current", model="opus", timeout=10, check=[], submodules=False)
        folder = Path(tempfile.mkdtemp(prefix="replay-error-"))
        reply = json.dumps({"is_error": True, "result": "You've hit your 5-hour limit", "total_cost_usd": 0})
        done = subprocess.CompletedProcess([], 1, stdout=reply, stderr="")
        with mock.patch.object(replay, "setup_of", return_value={}), \
             mock.patch.object(replay, "prepared_worktree", return_value=(folder, None)), \
             mock.patch.object(replay, "write_setup"), \
             mock.patch.object(replay.snapshot, "working_tree", return_value={"tree": "t"}), \
             mock.patch.object(replay, "prefix_records", return_value=[]), \
             mock.patch.object(replay, "PLUGINS_FILE", mock.Mock(read_text=mock.Mock(return_value="{}"))), \
             mock.patch.object(replay, "worktree_registry", return_value={}), \
             mock.patch.object(replay, "replay_settings", return_value="{}"), \
             mock.patch.object(replay.subprocess, "run", return_value=done):
            result = replay.replay_once({}, folder, task, args, [], folder)
        self.assertEqual(result["error"], "You've hit your 5-hour limit")
        self.assertFalse(result["ok"])

    def test_the_test_split_refuses_the_same_suite_on_the_same_system(self):
        key = {"arm": "current", "codebox": "c", "treejev": "t", "setup": "s"}
        with mock.patch.object(replay, "read_jsonl", return_value=[{"suite": "x", "system": key}]):
            self.assertTrue(replay.refused_retest({}, "x", key))
            self.assertFalse(replay.refused_retest({}, "x", key | {"codebox": "newer"}))


class RowJoins(unittest.TestCase):
    def test_a_snapshot_joins_the_row_whose_prompt_it_was_taken_for(self):
        pointers = [{"captured_at": "2026-11-01T00:00:00.500Z"}, {"captured_at": "2026-11-01T00:10:00.000Z"}]
        started = promptrows.seconds("2026-11-01T00:00:00.000Z")
        self.assertIs(promptrows.matching_snapshot(started, pointers), pointers[0])
        self.assertIsNone(promptrows.matching_snapshot(promptrows.seconds("2026-11-01T05:00:00Z"), pointers))

    def test_a_backfilled_label_is_found_under_the_row_when_there_is_no_turn(self):
        labels = {"prompt-s-3": {"label": "1", "id": "r1"}}
        self.assertEqual(promptrows.label_part("s", None, "s-3", labels)["value"], 1)
        self.assertEqual(labelturn.label_unit(prompt_row("s-3", "s", 3)), "prompt-s-3")
        self.assertEqual(labelturn.label_unit(prompt_row("s-3", "s", 3, turn=7)), "turn-s-7")

    def test_each_owner_prompt_is_paired_with_the_next_owner_prompt(self):
        rows = [prompt_row("s-2", "s", 2, prompt="b"), prompt_row("s-1", "s", 1, prompt="a"), prompt_row("s-3", "s", 3, prompt="[SYSTEM NOTIFICATION x"),
                prompt_row("s-4", "s", 4, prompt="c")]
        self.assertEqual([(row["id"], reaction["id"]) for row, reaction in labelturn.with_reactions(rows)], [("s-1", "s-2"), ("s-2", "s-4")])


class TreeReplays(unittest.TestCase):
    def replay(self, recorded, replayed):
        args = mock.Mock(tree=None, limit=None, workers=1)
        out = io.StringIO()
        with mock.patch.object(replay.ledger, "project_root", return_value=Path("/p")), mock.patch.object(replay, "hub", return_value={}), \
                mock.patch.object(replay, "recorded_runs", return_value=recorded), mock.patch.object(replay.runner, "run_rows", return_value=replayed), redirect_stdout(out):
            replay.cmd_trees(args)
        return out.getvalue()

    def test_an_action_that_now_sets_other_values_counts_as_changed(self):
        recorded = [{"id": "u1", "tree": "turn", "label": "deep", "state": {}, "effects": {"set": {"mode": "deep"}}}]
        replayed = [{"id": "u1", "label": "deep", "predicted": "deep", "effects": {"set": {"mode": "deep", "report": "owed"}}}]
        text = self.replay(recorded, replayed)
        self.assertIn("0 of 1 decisions unchanged, 0 changed action, 1 changed effects", text)
        self.assertIn('"report": "owed"', text)

    def test_a_run_recorded_without_effects_is_judged_by_its_action_alone(self):
        recorded = [{"id": "u1", "tree": "turn", "label": "deep", "state": {}, "effects": None}]
        replayed = [{"id": "u1", "label": "deep", "predicted": "deep", "effects": {"set": {"mode": "deep"}}}]
        self.assertIn("1 of 1 decisions unchanged", self.replay(recorded, replayed))


class ReplaySettings(unittest.TestCase):
    def test_the_project_mcp_servers_are_allowed_so_the_flow_can_call_its_trees(self):
        folder = Path(tempfile.mkdtemp(prefix="replay-settings-"))
        (folder / "settings.json").write_text(json.dumps({"hooks": {}}), encoding="utf-8")
        mcp_file = folder / ".mcp.json"
        mcp_file.write_text(json.dumps({"mcpServers": {"treejev": {}, "other": {}}}), encoding="utf-8")
        with mock.patch.object(replay.snapshot, "CLAUDE_HOME", folder):
            settings = json.loads(replay.replay_settings(mcp_file))
            missing = json.loads(replay.replay_settings(folder / "absent.json"))
        self.assertEqual(settings["permissions"]["allow"], ["mcp__other", "mcp__treejev"])
        self.assertEqual(missing["permissions"]["allow"], [])


if __name__ == "__main__":
    unittest.main()
