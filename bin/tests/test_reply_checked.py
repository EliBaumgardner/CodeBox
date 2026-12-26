import hashlib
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


DIGEST = hashlib.sha256(DRAFT.rstrip("\n").encode()).hexdigest()


def verdict(tree):
    header = f"[TreeJev: {tree} | Final Action: send]"
    content = header + "\nDraft-SHA256: " + DIGEST
    return {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "check", "content": content}]}}


def prompt(text):
    return {"type": "user", "message": {"role": "user", "content": text}}


def check_call(tree, state):
    return {"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "check", "name": "mcp__treejev__treejev_evaluate", "input": {"tree_id": tree, "state": state}}]}}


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
        payload = json.dumps({"session_id": "test", "transcript_path": transcript, "last_assistant_message": last})
        env = dict(os.environ, TREEJEV_TURN_FILE=os.path.join(self.folder, "turn.json"), TREEJEV_SESSION="test")
        result = subprocess.run([sys.executable, "-I", TOOL, tree], input=payload, capture_output=True, text=True, env=env)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.strip()

    def testRecordedCheckMatchesOnlyTheDeliveredDraft(self):
        events = [{"type": "response_item", "payload": {"type": "custom_tool_call", "name": "exec"}}]
        state = {"position": {"file": "notes.md"}, "answer": {"file": self.draft}}
        check = {"via": "tool", "treeId": "answer_check", "state": state, "draftSha256": DIGEST, "outcome": "Final Action: send"}
        report = dict(check, treeId="report_check", state={"draft": {"file": self.draft}})
        with open(os.path.join(self.folder, "turn.json"), "w") as handle:
            json.dump({"sessionId": "test", "treeRuns": [check, report]}, handle)

        self.assertEqual(self.run_tool(events, DRAFT), "yes")
        self.assertEqual(self.run_tool(events, DRAFT, "report_check"), "yes")
        self.assertEqual(self.run_tool(events, "An unrelated answer."), "no")
        revised = DRAFT.replace("No calculation", "A calculation")
        with open(self.draft, "w") as handle:
            handle.write(revised)
        self.assertEqual(self.run_tool(events, revised), "no")
        self.assertEqual(self.run_tool(events, DRAFT), "yes")
        check["outcome"] = "Final Action: fixAnswer"
        with open(os.path.join(self.folder, "turn.json"), "w") as handle:
            json.dump({"sessionId": "test", "treeRuns": [check]}, handle)
        self.assertEqual(self.run_tool(events, DRAFT), "no")

    def testUnrelatedOrSupersededCheckCannotApproveReply(self):
        check = {"via": "tool", "treeId": "answer_check", "state": {"answer": {"file": self.draft}}}
        other = dict(check, treeId="report_check")
        incomplete = dict(check, state={"position": {"file": self.draft}})
        for session, runs in [("other", [check]), ("test", [other]), ("test", [dict(check, via="hook")]), ("test", [check, incomplete])]:
            with self.subTest(session=session, runs=runs):
                with open(os.path.join(self.folder, "turn.json"), "w") as handle:
                    json.dump({"sessionId": session, "treeRuns": runs}, handle)
                self.assertEqual(self.run_tool([], DRAFT), "no")

    def test_reply_sent_as_the_checked_file_is_checked(self):
        events = [prompt("why 4096?"), check_call("answer_check", {"request": "why 4096?", "answer": {"file": self.draft}}), verdict("answer_check"), reply(DRAFT)]
        self.assertEqual(self.run_tool(events, DRAFT), "yes")

    def testAddedTextIsNotCoveredByTheDigest(self):
        sent = "Here is the answer.\n\n" + DRAFT
        events = [prompt("why 4096?"), check_call("answer_check", {"request": "why 4096?", "answer": {"file": self.draft}}), verdict("answer_check"), reply(sent)]
        self.assertEqual(self.run_tool(events, sent), "no")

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
        bash = {"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "check", "name": "Bash", "input": {"command": f"node ~/TreeJev/dist/cli.js run answer_check --state-file {state} --live"}}]}}
        events = [prompt("why 4096?"), bash, verdict("answer_check"), reply(DRAFT)]
        self.assertEqual(self.run_tool(events, DRAFT), "yes")

    def test_the_report_check_reads_its_draft_field(self):
        events = [prompt("add the tests"), check_call("report_check", {"request": "add the tests", "draft": {"file": self.draft}}), verdict("report_check"), reply(DRAFT)]
        self.assertEqual(self.run_tool(events, DRAFT, tree="report_check"), "yes")


if __name__ == "__main__":
    unittest.main()
