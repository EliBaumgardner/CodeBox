import itertools
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from treeval import promptrows


COUNTER = itertools.count()
FIXED_VERSIONS = {"project": "p1", "codebox": "c1", "codebox_plugin": "0.1", "treejev": "t1", "treejev_package": "0.1.0", "flow_and_trees": None, "dirty": None}


def user(text, stamp="2026-01-01T00:00:00.000Z", **extra):
    return {"type": "user", "uuid": f"u-{text[:8]}-{stamp}", "timestamp": stamp, "version": "2.0.0", "message": {"role": "user", "content": text}, **extra}


def usage(output=10, thinking=None, read=100, write=50, one_hour=50):
    details = {"thinking_tokens": thinking} if thinking is not None else {}
    return {"input_tokens": 2, "output_tokens": output, "cache_read_input_tokens": read, "cache_creation_input_tokens": write,
            "cache_creation": {"ephemeral_5m_input_tokens": write - one_hour, "ephemeral_1h_input_tokens": one_hour}, "output_tokens_details": details}


def assistant(message_id, blocks, stamp="2026-01-01T00:00:05.000Z", model="claude-sonnet-5-5", **fields):
    return {"type": "assistant", "uuid": f"a-{next(COUNTER)}", "timestamp": stamp,
            "message": {"id": message_id, "model": model, "content": blocks, "usage": usage(**fields)}}


def text(value):
    return {"type": "text", "text": value}


def duration(milliseconds, stamp="2026-01-01T00:00:09.000Z"):
    return {"type": "system", "subtype": "turn_duration", "durationMs": milliseconds, "timestamp": stamp}


class OwnerPrompt(unittest.TestCase):
    def test_typed_string_is_a_prompt(self):
        self.assertTrue(promptrows.is_owner_prompt(user("fix the bar", promptSource="typed", turnOrigin="human")))

    def test_old_record_without_prompt_source_is_a_prompt(self):
        self.assertTrue(promptrows.is_owner_prompt(user("fix the bar")))

    def test_tool_result_is_not(self):
        record = {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "x", "content": "ok"}]}}
        self.assertFalse(promptrows.is_owner_prompt(record))

    def test_text_and_image_array_is_a_prompt(self):
        record = {"type": "user", "message": {"content": [{"type": "text", "text": "see this"}, {"type": "image", "source": {}}]}}
        self.assertTrue(promptrows.is_owner_prompt(record))
        self.assertEqual(promptrows.prompt_text(record), "see this\n[image]")

    def test_machine_made_user_records_are_not(self):
        for record in (user("x", isMeta=True), user("This session is being continued", isCompactSummary=True),
                       user("<task-notification>\n<task-id>b</task-id>", promptSource="system", turnOrigin="task_notification"),
                       user("<command-name>/clear</command-name>"), user("Stop hook feedback:\nreport_hold"),
                       user("[Request interrupted by user]"), user("[SYSTEM NOTIFICATION - NOT USER INPUT]")):
            self.assertFalse(promptrows.is_owner_prompt(record), record["message"]["content"][:30])


class Rows(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp(prefix="promptrows-"))
        self.path = self.folder / "s1.jsonl"
        patcher = mock.patch.object(promptrows.versions, "capture", return_value=dict(FIXED_VERSIONS))
        self.capture = patcher.start()
        self.addCleanup(patcher.stop)

    def write(self, records):
        self.path.write_text("".join(json.dumps(record) + "\n" for record in records), encoding="utf-8")

    def rows(self, **kwargs):
        return promptrows.rows_of_session(self.path, self.folder, kwargs.pop("labels", {}), **kwargs)

    def test_streamed_response_counts_once_with_its_last_usage(self):
        self.write([user("one"), assistant("m1", [{"type": "thinking", "thinking": "..."}], output=5, thinking=3),
                    assistant("m1", [text("answer")], output=40, thinking=30), assistant("m2", [text("more")], output=7, thinking=0)])
        rows, _ = self.rows()
        self.assertEqual(len(rows), 1)
        tokens = rows[0]["tokens"]
        self.assertEqual((tokens["output"], tokens["thinking"], tokens["calls"]), (47, 30, 2))
        self.assertEqual(rows[0]["response"], "answer\n\nmore")

    def test_synthetic_model_is_not_counted(self):
        self.write([user("one"), assistant("m1", [text("x")], model="<synthetic>")])
        rows, _ = self.rows()
        self.assertEqual(rows[0]["tokens"]["calls"], 0)
        self.assertEqual(rows[0]["models"], {})

    def test_each_prompt_gets_its_own_window_and_notifications_stay_in_the_current_one(self):
        self.write([user("one", "2026-01-01T00:00:00.000Z"), assistant("m1", [text("a")], "2026-01-01T00:00:04.000Z"), duration(4000),
                    user("<task-notification>x", "2026-01-01T00:00:10.000Z", promptSource="system"),
                    assistant("m2", [text("b")], "2026-01-01T00:00:12.000Z"),
                    user("two", "2026-01-01T00:01:00.000Z", promptSource="typed"), assistant("m3", [text("c")], "2026-01-01T00:01:03.000Z")])
        rows, _ = self.rows()
        self.assertEqual([row["prompt"] for row in rows], ["one", "two"])
        self.assertEqual(rows[0]["response"], "a\n\nb")
        self.assertEqual(rows[0]["response_ms"], 4000)
        self.assertEqual(rows[0]["wall_ms"], 12000)
        self.assertIsNone(rows[1]["response_ms"])
        self.assertIn("response_ms", rows[1]["missing"])
        self.assertEqual(rows[1]["id"], "s1-2")

    def test_missing_thinking_field_is_named_not_zeroed(self):
        self.write([user("one"), assistant("m1", [text("a")])])
        rows, _ = self.rows()
        self.assertIsNone(rows[0]["tokens"]["thinking"])
        self.assertIn("thinking_tokens", rows[0]["missing"])

    def test_subagent_links_by_tool_use_id_and_unlinked_is_returned(self):
        call = {"type": "tool_use", "id": "toolu_1", "name": "Agent", "input": {"description": "locate", "subagent_type": "Explore", "model": "haiku"}}
        self.write([user("one"), assistant("m1", [call])])
        agents = self.folder / "s1" / "subagents"
        agents.mkdir(parents=True)
        (agents / "agent-aaa.meta.json").write_text(json.dumps({"agentType": "Explore", "description": "locate", "toolUseId": "toolu_1"}))
        (agents / "agent-aaa.jsonl").write_text("\n".join(json.dumps(record) for record in (
            assistant("s1", [text("x")], "2026-01-01T00:00:06.000Z", model="claude-haiku-5-5", output=9),
            assistant("s2", [text("y")], "2026-01-01T00:00:08.000Z", model="claude-haiku-5-5", output=11))))
        (agents / "agent-bbb.meta.json").write_text(json.dumps({"agentType": "general-purpose", "toolUseId": "toolu_other"}))
        (agents / "agent-bbb.jsonl").write_text(json.dumps(assistant("s3", [text("z")], model="claude-haiku-5-5")))
        rows, unlinked = self.rows()
        self.assertEqual(len(rows[0]["subagents"]), 1)
        agent = rows[0]["subagents"][0]
        self.assertEqual((agent["type"], agent["tokens"]["output"], agent["models"], agent["wall_ms"]), ("Explore", 20, {"claude-haiku-5-5": 2}, 2000))
        self.assertEqual([item["agent_id"] for item in unlinked], ["bbb"])

    def test_treejev_turn_and_label_join_by_prompt_text(self):
        self.write([user("same words", "2026-01-01T00:00:00.000Z"), assistant("m1", [text("a")])])
        turns = self.folder / "treejev" / "s1"
        (turns / "history").mkdir(parents=True)
        (turns / "history" / "000004.json").write_text(json.dumps({"turn": 4, "prompt": "same words", "startedAt": "2026-01-01T00:00:01.000Z",
                                                                     "steps": {"gate": {"status": "failed"}, "ok": {"status": "passed"}}}))
        (turns / "turn.json").write_text(json.dumps({"turn": 5, "prompt": "something else", "startedAt": "2026-01-01T00:05:00.000Z", "steps": {}}))
        labels = {"turn-s1-4": {"id": "r1", "label": "0", "note": "n", "source": "self"}}
        rows, _ = self.rows(labels=labels, treejev_dir=turns)
        self.assertEqual(rows[0]["treejev"], {"turn": 4, "steps_failed": ["gate"], "steps_blocked": []})
        self.assertEqual(rows[0]["label"], {"value": 0, "note": "n", "source": "self", "row_id": "r1"})
        self.assertNotIn("label", rows[0]["missing"])
        self.assertNotIn("treejev_turn", rows[0]["missing"])

    def test_unmatched_turn_and_label_are_named_missing(self):
        self.write([user("one"), assistant("m1", [text("a")])])
        rows, _ = self.rows()
        self.assertTrue({"treejev_turn", "label"} <= set(rows[0]["missing"]))

    def test_backfill_reads_versions_at_the_prompt_time_and_live_reads_now(self):
        self.write([user("one", "2026-01-01T00:00:00.000Z"), assistant("m1", [text("a")]), user("two", "2026-01-01T01:00:00.000Z"), assistant("m2", [text("b")])])
        rows, _ = self.rows(live=True)
        self.assertEqual([row["origin"] for row in rows], ["backfill", "live"])
        self.assertEqual(self.capture.call_args_list[0].kwargs, {"at": "2026-01-01T00:00:00.000Z"})
        self.assertEqual(self.capture.call_args_list[1].kwargs, {})

    def test_a_collected_row_keeps_its_versions_and_origin(self):
        self.write([user("one"), assistant("m1", [text("a")])])
        earlier = {"s1-1": {"origin": "live", "versions": {"project": "kept"}}}
        rows, _ = self.rows(previous=earlier)
        self.assertEqual((rows[0]["origin"], rows[0]["versions"]), ("live", {"project": "kept"}))
        self.capture.assert_not_called()


class Summary(unittest.TestCase):
    def test_totals_models_labels_and_subagents(self):
        row = lambda index, output, label: {"index": index, "started_at": "a", "ended_at": "b", "response_ms": 10, "models": {"m": 1},
                                            "tokens": {key: (output if key == "output" else 1) for key in promptrows.TOKEN_KEYS},
                                            "subagents": [], "label": {"value": label} if label is not None else None,
                                            "versions": {"codebox_plugin": "0.1", "treejev": "t"}, "origin": "backfill"}
        agent = {"type": "Explore", "models": {"h": 2}, "tokens": {key: 3 for key in promptrows.TOKEN_KEYS}}
        rows = [row(1, 5, 1), row(2, 7, None)]
        rows[0]["subagents"] = [agent]
        summary = promptrows.summary_of("s1", rows, [agent])
        self.assertEqual(summary["tokens"]["output"], 12)
        self.assertEqual(summary["labels"], {"1": 1, "none": 1})
        self.assertEqual((summary["subagent_count"], summary["subagent_unlinked"], summary["subagent_tokens"]["output"]), (2, 1, 6))
        self.assertEqual(summary["subagent_models"], {"h": 4})


if __name__ == "__main__":
    unittest.main()


class CommandEchoes(unittest.TestCase):
    def rows_from(self, records):
        folder = Path(tempfile.mkdtemp(prefix="promptrows-"))
        path = folder / "s1.jsonl"
        path.write_text("".join(json.dumps(record) + "\n" for record in records), encoding="utf-8")
        with mock.patch.object(promptrows.versions, "capture", return_value=dict(FIXED_VERSIONS)):
            return promptrows.rows_of_session(path, folder, {})[0]

    def test_skill_command_with_its_expansion_is_a_prompt_with_its_arguments(self):
        echo = user("<command-message>codebox:review</command-message>\n<command-name>/codebox:review</command-name>\n<command-args>the audit</command-args>")
        expansion = {"type": "user", "isMeta": True, "message": {"content": [{"type": "text", "text": "Base directory for this skill: /x"}]}}
        rows = self.rows_from([echo, expansion, assistant("m1", [text("done")])])
        self.assertEqual([row["prompt"] for row in rows], ["/codebox:review the audit"])
        self.assertEqual(rows[0]["response"], "done")

    def test_builtin_command_echo_is_not_a_prompt(self):
        echo = user("<command-name>/clear</command-name>\n<command-message>clear</command-message>\n<command-args></command-args>")
        output = user("<local-command-stdout></local-command-stdout>", isMeta=True)
        self.assertEqual(self.rows_from([echo, output, user("hello"), assistant("m1", [text("hi")])])[0]["prompt"], "hello")
