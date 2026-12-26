"""Claude run with no person present: the judge that labels past turns and scores replays.

`judge` runs `claude -p` in an empty scratch folder in restricted mode, so no hook, settings file, MCP server or
command-running tool is loaded: the judge reads the prompt it is given and answers it, and nothing it does can reach the
project, the session-data hub or the ledger. CODEBOX_REPLAY is set as well, so even a hook that did run would skip its
writes. The answer is the first JSON object in the reply; the run's cost and tokens come back beside it.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile

from treeval import ledger


JUDGE_SECONDS = 600
JSON_OBJECT = re.compile(r"\{.*\}", re.S)


def answer_of(text: str) -> dict | None:
    found = JSON_OBJECT.search(text or "")
    if found is None:
        return None
    try:
        parsed = json.loads(found.group(0))
    except ValueError:
        return None
    return parsed if isinstance(parsed, dict) else None


def judge(prompt: str, model: str) -> dict:
    command = ["claude", "-p", "--model", model, "--output-format", "json", "--no-session-persistence", "--restricted", "--strict-mcp-config"]
    env = {**os.environ, ledger.REPLAY_ENV: "1"}
    with tempfile.TemporaryDirectory(prefix="codebox-judge-") as folder:
        try:
            done = subprocess.run(command, cwd=folder, env=env, input=prompt, capture_output=True, text=True, timeout=JUDGE_SECONDS)
        except (OSError, subprocess.TimeoutExpired) as error:
            return {"answer": None, "error": str(error)[:300], "cost_usd": 0.0}
    try:
        reply = json.loads(done.stdout)
    except ValueError:
        return {"answer": None, "error": (done.stderr or done.stdout or "no output")[:300], "cost_usd": 0.0}
    if done.returncode or reply.get("is_error"):
        return {"answer": None, "error": "judge process failed", "cost_usd": reply.get("total_cost_usd") or 0.0}
    answer = answer_of(reply.get("result", ""))
    error = None if answer is not None else f"no JSON answer in: {str(reply.get('result', ''))[:200]}"
    return {"answer": answer, "error": error, "cost_usd": reply.get("total_cost_usd") or 0.0, "usage": reply.get("usage") or {}}
