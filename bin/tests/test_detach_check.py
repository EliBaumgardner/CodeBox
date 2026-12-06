import json
import os
import subprocess
import sys
import unittest

TOOL = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "detach-check.py")


def run_check(command, tool="Bash"):
    payload = {"tool_name": tool, "tool_input": {"command": command, "run_in_background": True}}
    result = subprocess.run([sys.executable, TOOL], input=json.dumps(payload), capture_output=True, text=True)
    return result.stdout.strip()


def denied(command, tool="Bash"):
    output = run_check(command, tool)
    if not output:
        return False
    return json.loads(output)["hookSpecificOutput"]["permissionDecision"] == "deny"


class DetachCheck(unittest.TestCase):
    def test_detached_runner_is_denied(self):
        command = '/x/skills/analyst/run-analyst.sh --brief inquiry --out /tmp/a "every caller" > /tmp/a/launch.log 2>&1 &\necho started $!'
        self.assertTrue(denied(command))

    def test_detached_agy_run_is_denied(self):
        self.assertTrue(denied('agy-run model fallback -p "question" &'))

    def test_detached_delegate_step_is_denied(self):
        self.assertTrue(denied('"$root/bin/delegate-step.sh" plan.md & wait'))

    def test_runner_as_the_background_command_is_allowed(self):
        self.assertFalse(denied('/x/skills/analyst/run-analyst.sh --out /tmp/a "every caller"'))

    def test_redirects_and_and_chains_are_allowed(self):
        self.assertFalse(denied('mkdir -p /tmp/a && /x/run-analyst.sh --out /tmp/a "q" > /tmp/a/log 2>&1'))
        self.assertFalse(denied('/x/run-analyst.sh --out /tmp/a "q" &> /tmp/a/log'))

    def test_ampersand_inside_the_question_is_allowed(self):
        self.assertFalse(denied('/x/run-analyst.sh --out /tmp/a "callers of A & B, and C &"'))
        self.assertFalse(denied("/x/run-analyst.sh --out /tmp/a 'list X & Y &'"))

    def test_other_detached_commands_are_allowed(self):
        self.assertFalse(denied('python3 -m http.server 8000 &'))
        self.assertFalse(denied('sleep 1 & echo run-analyst.sh'))

    def test_runner_detached_later_in_the_command_is_denied(self):
        self.assertTrue(denied('cd /p; S=/tmp/s; mkdir -p $S; run-analyst.sh --out $S "q" > $S/log 2>&1 & echo ok'))

    def test_other_tools_are_ignored(self):
        self.assertFalse(denied('run-analyst.sh --out /tmp/a "q" &', tool="Write"))


if __name__ == "__main__":
    unittest.main()
