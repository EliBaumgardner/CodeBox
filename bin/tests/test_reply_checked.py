import json
import os
import subprocess
import sys
import tempfile
import unittest

TOOL = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "reply-checked")

DRAFT = """## Why the cap is 4096

No calculation produced 4096. It is a round power of two, chosen as a ceiling.

- The loop stops after 4096 passes.
- A note still due then plays at sample 0 of the next block.
"""


def prompt(text):
    return {"type": "user", "message": {"role": "user", "content": text}}


def check_call(tree, state):
    return {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "mcp__treejev__treejev_evaluate", "input": {"tree_id": tree, "state": state}}]}}


def reply(text):
    return {"type": "assistant", "message": {"content": [{"type": "text", "text": text}]}}


class ReplyChecked(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp(prefix="reply-checked-")
        self.draft = os.path.join(self.folder, "reply.md")
        with open(self.draft, "w", encoding="utf-8") as handle:
            handle.write(DRAFT)

    def run_tool(self, events, last, tree="answer_check"):
        transcript = os.path.join(self.folder, "transcript.jsonl")
        with open(transcript, "w", encoding="utf-8") as handle:
            handle.write("\n".join(json.dumps(event) for event in events) + "\n")
        payload = json.dumps({"transcript_path": transcript, "last_assistant_message": last})
        result = subprocess.run([sys.executable, "-I", TOOL, tree], input=payload, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.strip()

    def test_reply_sent_as_the_checked_file_is_checked(self):
        events = [prompt("why 4096?"), check_call("answer_check", {"request": "why 4096?", "answer": {"file": self.draft}}), reply(DRAFT)]
        self.assertEqual(self.run_tool(events, DRAFT), "yes")

    def test_a_lead_in_line_before_the_checked_text_still_counts(self):
        sent = "Here is the answer.\n\n" + DRAFT
        events = [prompt("why 4096?"), check_call("answer_check", {"request": "why 4096?", "answer": {"file": self.draft}}), reply(sent)]
        self.assertEqual(self.run_tool(events, sent), "yes")

    def test_a_check_on_retyped_text_is_not_a_check_of_the_reply(self):
        retyped = "No calculation produced 4096; it is a power of two (loop stops after 4096 passes; leftover at sample 0)."
        events = [prompt("why 4096?"), check_call("answer_check", {"request": "why 4096?", "answer": retyped}), reply(DRAFT)]
        self.assertEqual(self.run_tool(events, DRAFT), "no")

    def test_a_reply_rewritten_after_the_check_is_not_checked(self):
        rewritten = "The cap exists because the block has to end. Anything left goes to the next block, and the editor warns."
        events = [prompt("why 4096?"), check_call("answer_check", {"request": "why 4096?", "answer": {"file": self.draft}}), reply(rewritten)]
        self.assertEqual(self.run_tool(events, rewritten), "no")

    def test_a_check_before_the_latest_prompt_does_not_count(self):
        events = [prompt("why 4096?"), check_call("answer_check", {"request": "why 4096?", "answer": {"file": self.draft}}), reply(DRAFT), prompt("and 128?"), reply(DRAFT)]
        self.assertEqual(self.run_tool(events, DRAFT), "no")

    def test_a_treejev_run_from_bash_with_a_state_file_counts(self):
        state = os.path.join(self.folder, "state.json")
        with open(state, "w", encoding="utf-8") as handle:
            json.dump({"request": "why 4096?", "answer": {"file": self.draft}}, handle)
        bash = {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Bash", "input": {"command": f"node ~/TreeJev/dist/cli.js run answer_check --state-file {state} --live"}}]}}
        events = [prompt("why 4096?"), bash, reply(DRAFT)]
        self.assertEqual(self.run_tool(events, DRAFT), "yes")

    def test_the_report_check_reads_its_draft_field(self):
        events = [prompt("add the tests"), check_call("report_check", {"request": "add the tests", "draft": {"file": self.draft}}), reply(DRAFT)]
        self.assertEqual(self.run_tool(events, DRAFT, tree="report_check"), "yes")


if __name__ == "__main__":
    unittest.main()
