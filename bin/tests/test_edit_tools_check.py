import importlib.util
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
SPEC = importlib.util.spec_from_file_location("edit_tools_check", os.path.join(HERE, "..", "edit-tools-check.py"))
guard = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(guard)


def repository(*folders):
    root = os.path.realpath(tempfile.mkdtemp(prefix="guard-"))
    os.mkdir(os.path.join(root, ".git"))
    for folder in folders:
        os.mkdir(os.path.join(root, folder))
    return root


def deny_reason(command, project):
    payload = json.dumps({"tool_input": {"command": command}, "cwd": project})
    out = io.StringIO()
    with mock.patch.object(sys, "stdin", io.StringIO(payload)), mock.patch.object(sys, "argv", ["edit-tools-check.py", "Source", "Tests"]), \
            mock.patch.dict(os.environ, {"CLAUDE_PROJECT_DIR": project}), redirect_stdout(out):
        guard.main()
    text = out.getvalue()
    return json.loads(text)["hookSpecificOutput"]["permissionDecisionReason"] if text else None


class DenyMessage(unittest.TestCase):
    def test_a_write_into_another_repository_names_that_repositorys_guarded_folders(self):
        project = repository("Source", "Tests")
        other = repository("src")
        with mock.patch.object(guard, "guarded_folders", return_value=["src", "tests"]):
            reason = deny_reason(f"cp /tmp/a.ts {other}/src/a.ts", project)
        self.assertIn(f"{other}/src/, {other}/tests/", reason)
        self.assertNotIn("Source/", reason)

    def test_a_write_into_the_project_names_the_projects_folders(self):
        project = repository("Source", "Tests")
        reason = deny_reason(f"cp /tmp/a.cpp {project}/Source/a.cpp", project)
        self.assertIn("writes into Source/, Tests/ with cp", reason)

    def test_a_write_outside_every_guarded_folder_passes(self):
        project = repository("Source", "Tests")
        self.assertIsNone(deny_reason(f"cp /tmp/a.md {project}/notes.md", project))


if __name__ == "__main__":
    unittest.main()
