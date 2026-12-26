"""Past prompts replayed against the system as it is now, as a regression evaluation that is never tuned on.

Every part reads the session-data hub (githubsink.py) and writes what it measures back there under `replay/`:

    split     assigns each session that has a labelled prompt to `dev` or `test` once and for all
              (`replay/splits.json`); a session is assigned when its first label arrives, so a backfill of labels adds
              sessions without moving any. The first assignment puts the newest sessions in test, since they look most
              like the work to come; a session assigned later goes to test while test holds less than its share.
              Prompts of one session never straddle the split. `--reset` starts over, and is refused once a test run
              has used the split.
    suite     writes one task per labelled prompt: the project commit, the uncommitted-work patch and agent-setup
              manifest snapshot.py saved (`exact`), or only the commit of a clean tree (`commit`), or a commit with
              unknown uncommitted work (`approximate`, left out unless asked for), with the prompt, the original
              response, the label and the owner's next message
    run       replays each task of one split `--repeats` times. Each task uses an isolated Git checkout with the recorded patch
              applied and the agent setup written in (`--arm recorded`: the setup saved with the prompt; `--arm
              current`: the setup as it is now), the conversation up to the prompt as a forked transcript, and a
              headless Claude session in a sandbox (writes are confined to the checkout and private scratch space)
              with only the TreeJev hook and CODEBOX_REPLAY set, so nothing reaches the hub, the ledger or the owner's
              machine. TreeJev's hooks are given a copy of the plugin registry that names the worktree beside the project's
              own project-scope installs, since TreeJev would otherwise fall back to the user-scope installs for the
              worktree's path; Claude Code already loads the plugin from its marketplace source. `--submodules` checks
              out each submodule at the commit the worktree records, with history up to that commit from the project's own
              checkout, so a build can run. `--check` commands run outside the sandbox: give them test targets only,
              since this project's plugin targets copy the built plugin over the system copy. A run passes when Claude exits cleanly, every `--check` command passes in the worktree, and the
              judge (headless.py, a different model) finds the new run avoids what the owner corrected (label 0)
              or still does what the owner asked (label 1). The judge reads every message the run wrote during the
              turn, not only its last one, and the run's diff, which is kept in the run folder as `diff-<task>-<session>.patch`. The test split needs `--final` and refuses a second run of
              the same suite on the same system unless `--allow-retest`, so it measures and is never tuned on.
    trees     reruns each TreeJev tree on the states its past runs recorded (turn records keep `state` since TreeJev
              records it) and lists the decisions the tree as it is now would make differently
    versions  the success-label rate of each system version, with 95% intervals
    drop      takes runs out of `replay/runs` (a run made on a broken setup), refusing any run the test ledger names

Recorded runs require the saved runtime and source pins to match the installed tools.
Current runs freeze both tools and setup for the duration of the run.
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path

from treeval import githubsink, headless, labelturn, ledger, promptrows, runner, sessiondata, snapshot, versions


SPLITS_FILE = "replay/splits.json"
TEST_LEDGER = "replay/test-ledger.jsonl"
RUNS_FOLDER = "replay/runs"
TRANSCRIPTS_FOLDER = "transcripts"
TURN_RECORDS_FOLDER = "treejev-turn-records"
TEST_SHARE = 0.3
FIDELITIES = ("exact", "commit", "approximate")
ARMS = ("current", "recorded")
REPLAY_SECONDS = 1800
CHECK_SECONDS = 1800
OUTPUT_CHARACTERS = 2000
TREEJEV_HOOK_MARK = "treejev-hook"
TREEJEV_SESSIONS = Path.home() / ".treejev" / "sessions"
PLUGINS_FILE = snapshot.CLAUDE_HOME / "plugins" / "installed_plugins.json"
PLUGINS_ENV = "TREEJEV_CLAUDE_PLUGINS_FILE"
GITLINK_MODE = "160000"
SANDBOX = {"enabled": True, "autoAllowBashIfSandboxed": True, "allowUnsandboxedCommands": False}
OUTCOME_PREFIX = "Final Action: "
JUDGE_GOAL = {
    "0": "The original received a negative grade. Pass the NEW response only if it satisfies the REQUEST and "
         "avoids the original failure, including any mistakes the owner identified.",
    "1": "The original received a positive grade. Pass the NEW response only if it also does what the owner asked, at least as well.",
}
JUDGE_PROMPT = """You are scoring a replay for a regression evaluation of an AI coding agent. The same request was answered twice:
once originally and once now, by a newer version of the agent system, from the same code and conversation.

REQUEST (the owner's words):
{request}

ORIGINAL RESPONSE:
{original}

LATER FEEDBACK (written after the turn being scored):
{reaction}

NEW RESPONSE (every message the new run wrote during the turn, in order; the owner's correction may concern any of them):
{new}

FINAL DELIVERED RESPONSE (grade this, even if the intermediate messages proposed a better answer):
{delivered}

FILES THE NEW RUN CHANGED: {changed}

THE NEW RUN'S DIFF (the code it wrote; judge a correction about the code by this, not by what the messages say about it):
{diff}

Judge the turn against the REQUEST alone. Identify what the owner asked for before reading later feedback.
Use later feedback as evidence of an error, omission or misunderstood requirement in the original answer.
Separate any new work or permission given afterward, even if the same message also corrects a mistake.
The agent could not act on that later request during this turn. Do not reward unrequested changes.
{goal}

Reply with one JSON object and nothing else: {{"pass": "yes|no", "reason": "<the original requirement and the evidence for the grade>"}}"""


def hub(root: Path) -> dict:
    settings = sessiondata.read_settings(root)
    if not settings.get("github"):
        raise OSError("no [session_data] github hub is configured")
    return settings


def read_json(settings: dict, relative: str, default):
    raw = githubsink.read_file(settings, relative)
    return json.loads(raw.decode("utf-8")) if raw else default


def read_jsonl(settings: dict, relative: str) -> list[dict]:
    raw = githubsink.read_file(settings, relative) or b""
    return [json.loads(line) for line in raw.decode("utf-8").splitlines() if line.strip()]


def now() -> str:
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def wilson_text(k: int, n: int) -> str:
    low, high = ledger.wilson(k, n)
    return f"{k} of {n} ({low:.0%}-{high:.0%})"


def assign_splits(started: dict[str, str], existing: dict[str, str], share: float) -> dict[str, str]:
    splits = dict(existing)
    fresh = sorted((session for session in started if session not in splits), key=lambda session: started[session])
    if not splits:
        newest = round(len(fresh) * share)
        return {session: "test" if position >= len(fresh) - newest else "dev" for position, session in enumerate(fresh)}
    for session in fresh:
        tested = sum(1 for split in splits.values() if split == "test")
        splits[session] = "test" if tested < share * (len(splits) + 1) else "dev"
    return splits


def session_starts(rows: list[dict]) -> dict[str, str]:
    started: dict[str, str] = {}
    labelled = {row["session"] for row in rows if row.get("label")}
    for row in rows:
        if row["session"] not in labelled:
            continue
        stamp = row.get("started_at") or ""
        if row["session"] not in started or stamp < started[row["session"]]:
            started[row["session"]] = stamp
    return started


def fidelity_of(row: dict) -> str:
    pointer = row.get("snapshot") or {}
    project = (pointer.get("repos") or {}).get("project") or {}
    if project.get("dirty") and not project.get("patch"):
        return "approximate"
    if pointer.get("manifest") and project:
        return "exact"
    if ((row.get("versions") or {}).get("dirty") or {}).get("project") is False:
        return "commit"
    return "approximate"


def task_of(row: dict, reaction: dict | None, split: str) -> dict:
    pointer = row.get("snapshot") or {}
    project = (pointer.get("repos") or {}).get("project") or {}
    return {"id": row["id"], "unit": labelturn.label_unit(row), "session": row["session"], "index": row["index"], "split": split, "label": str(row["label"]["value"]),
            "fidelity": fidelity_of(row), "prompt": row.get("prompt") or "", "started_at": row.get("started_at"),
            "head": project.get("head") or (row.get("versions") or {}).get("project"), "patch": project.get("patch"),
            "repos": pointer.get("repos", {}), "runtime": pointer.get("runtime", {}),
            "manifest": pointer.get("manifest"), "versions": row.get("versions"), "response": row.get("response") or "",
            "reaction": (reaction or {}).get("prompt") or ""}


def gradedPrompts(root):
    records = labelturn.prompt_rows(root)
    active = ledger.load(ledger.settings(root)["ledger"])
    grades = {}
    for row in active:
        if row["kind"] != "turn" or row["subject"] != labelturn.SUBJECT or row.get("source") == "replay":
            continue
        key = row.get("unit")
        if key and (key not in grades or ledger.when(row) >= ledger.when(grades[key])):
            grades[key] = row
    for prompt in records:
        grade = grades.get(labelturn.label_unit(prompt))
        if grade:
            prompt["label"] = {"value": grade["label"], "id": grade["id"]}
            if grade.get("cause") == "noise":
                prompt["label"] = None
    return records


def suite_tasks(rows: list[dict], splits: dict[str, str], fidelities: tuple[str, ...]) -> list[dict]:
    reactions = {row["id"]: reaction for row, reaction in labelturn.with_reactions(rows)}
    tasks = []
    seen = set()
    for row in rows:
        if not row.get("label") or not labelturn.from_owner(row.get("prompt") or ""):
            continue
        task = task_of(row, reactions.get(row["id"]), splits.get(row["session"], "dev"))
        if task["unit"] in seen or task["fidelity"] not in fidelities or not task["head"]:
            continue
        seen.add(task["unit"])
        tasks.append(task)
    return tasks


from treeval.transcript import (
    forked_transcript,
    mangled,
    prefix_records,
    transcript_of,
    turn_messages,
    turn_record,
)
from treeval.worktree import (
    changed_files,
    checked_out_submodules,
    kept_diff,
    prepared_worktree,
    project_plugins,
    worktree_registry,
)


def setup_of(settings: dict, root: Path, task: dict, arm: str) -> dict[str, bytes] | None:
    if arm == "current":
        return {key: path.read_bytes() for key, path in snapshot.setup_files(root).items()}
    if not task["manifest"]:
        return None
    manifest = read_json(settings, f"{snapshot.MANIFESTS_FOLDER}/{task['manifest']}.json", None)
    if not manifest or snapshot.manifest_id(manifest) != task["manifest"]:
        return None
    found = {}
    for key, sha in manifest.items():
        if not isinstance(sha, str) or not re.fullmatch("[a-f0-9]{40}", sha):
            return None
        data = githubsink.read_file(settings, f"{snapshot.BLOBS_FOLDER}/{sha[:2]}/{sha}")
        if data is None or githubsink.blob_sha(data) != sha:
            return None
        if Path(key).is_absolute() or ".." in Path(key).parts:
            return None
        if key.startswith(snapshot.USER_KEY + "/"):
            local = snapshot.CLAUDE_HOME / key.split("/", 1)[1]
            if not local.is_file() or local.read_bytes() != data:
                return None
        found[key] = data
    return found


def write_setup(files: dict[str, bytes], worktree: Path) -> None:
    memory = snapshot.memory_dir(worktree)
    for key, data in files.items():
        if key.startswith(snapshot.USER_KEY + "/"):
            continue
        target = memory / key[len(snapshot.MEMORY_KEY) + 1:] if key.startswith(snapshot.MEMORY_KEY + "/") else worktree / key
        if not any(target.resolve().is_relative_to(place.resolve()) for place in (worktree, memory)):
            raise ValueError("setup file outside replay worktree")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)


def replay_settings(mcp_file: Path) -> str:
    user = json.loads((snapshot.CLAUDE_HOME / "settings.json").read_text(encoding="utf-8"))
    hooks = {}
    for event, entries in (user.get("hooks") or {}).items():
        kept = [entry for entry in entries if any(TREEJEV_HOOK_MARK in hook.get("command", "") for hook in entry.get("hooks", []))]
        if kept:
            hooks[event] = kept
    servers = []
    if mcp_file.is_file():
        servers = sorted((json.loads(mcp_file.read_text(encoding="utf-8")).get("mcpServers") or {}).keys())
    allowed = [f"mcp__{server}" for server in servers]
    return json.dumps({"hooks": hooks, "sandbox": SANDBOX, "permissions": {"allow": allowed}})


def run_checks(checks: list[str], worktree: Path) -> list[dict]:
    results = []
    for check in checks:
        try:
            done = subprocess.run(["/bin/sh", "-c", check], cwd=worktree, capture_output=True, text=True, timeout=CHECK_SECONDS)
            results.append({"cmd": check, "passed": done.returncode == 0, "output": (done.stdout + done.stderr)[-OUTPUT_CHARACTERS:]})
        except subprocess.TimeoutExpired:
            results.append({"cmd": check, "passed": False, "output": "timed out"})
    return results


def replay_once(settings: dict, root: Path, task: dict, args, transcript: list[dict], run_dir: Path) -> dict:
    result = {"task": task["id"], "arm": args.arm, "ok": False, "error": None, "checks": [], "changed": [], "response": "", "cost_usd": 0.0}
    setup = setup_of(settings, root, task, args.arm)
    if setup is None:
        return result | {"error": "no agent setup was saved with this prompt"}
    folder = Path(tempfile.mkdtemp(prefix="codebox-replay-")).resolve()
    worktree = None
    try:
        worktree, problem = prepared_worktree(settings, root, task, folder, args.submodules)
        if problem:
            return result | {"error": problem}
        write_setup(setup, worktree)
        start = (snapshot.working_tree(worktree) or {}).get("tree")
        session = str(uuid.uuid4())
        prefix = prefix_records(transcript, task["index"])
        registry = json.loads(PLUGINS_FILE.read_text(encoding="utf-8"))
        registry_copy = folder / "installed_plugins.json"
        registry_copy.write_text(json.dumps(worktree_registry(registry, root, worktree)), encoding="utf-8")
        mcp_file = worktree / ".mcp.json"
        if not mcp_file.is_file() and args.arm == "current":
            mcp_file = root / ".mcp.json"
        scratch = folder / "scratchpad"
        scratch.mkdir(mode=0o700)
        command = ["claude", "-p", "--add-dir", str(scratch), "--output-format", "json", "--model", args.model,
                   "--setting-sources", "project,local", "--settings", replay_settings(mcp_file),
                   "--permission-mode", "acceptEdits"]
        if prefix:
            sessions_dir = snapshot.CLAUDE_HOME / "projects" / mangled(worktree)
            sessions_dir.mkdir(parents=True, exist_ok=True)
            (sessions_dir / f"{session}.jsonl").write_text(forked_transcript(prefix, root, worktree, session), encoding="utf-8")
            command += ["--resume", session, "--fork-session"]
        env = {**os.environ, "TMPDIR": str(scratch) + os.sep, ledger.REPLAY_ENV: "1",
               ledger.REPLAY_LEDGER_ENV: str(run_dir / f"ledger-{task['id']}.jsonl"), PLUGINS_ENV: str(registry_copy)}
        try:
            done = subprocess.run(command + [task["prompt"]], cwd=worktree, env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=args.timeout)
        except subprocess.TimeoutExpired:
            return result | {"error": f"timed out after {args.timeout}s"}
        try:
            reply = json.loads(done.stdout)
        except ValueError:
            return result | {"error": (done.stderr or done.stdout)[:300]}
        if reply.get("is_error"):
            return result | {"error": (reply.get("result") or "the replayed session ended in an error")[:300]}
        replayed = reply.get("session_id") or session
        transcript_file = snapshot.CLAUDE_HOME / "projects" / mangled(worktree) / f"{replayed}.jsonl"
        result |= {"ok": done.returncode == 0, "response": reply.get("result") or "", "cost_usd": reply.get("total_cost_usd") or 0.0,
                   "turns": reply.get("num_turns"), "session": reply.get("session_id"), "record": turn_record(replayed),
                   "messages": turn_messages(transcript_file, task["prompt"]),
                   "diff_file": kept_diff(worktree, start, run_dir / f"diff-{task['id']}-{replayed}.patch"),
                   "changed": changed_files(worktree, start), "checks": run_checks(args.check, worktree)}
        return result
    finally:
        if worktree is not None:
            shutil.rmtree(snapshot.CLAUDE_HOME / "projects" / mangled(worktree), ignore_errors=True)
        shutil.rmtree(folder, ignore_errors=True)


def judged(task: dict, result: dict, model: str) -> dict:
    if not result["ok"]:
        return result | {"pass": False, "reason": result["error"] or "the replayed session did not finish cleanly"}
    if not all(check["passed"] for check in result["checks"]):
        return result | {"pass": False, "reason": "a check failed"}
    diff = "(none)"
    if "diff_file" in result and not result["diff_file"] and result.get("changed"):
        return result | {"pass": False, "error": "missing replay diff", "reason": "missing replay diff"}
    if result.get("diff_file"):
        try:
            diff = Path(result["diff_file"]).read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            return result | {"pass": False, "error": "missing replay diff", "reason": "missing replay diff"}
    if not result.get("response", "").strip():
        return result | {"pass": False, "reason": "no delivered response"}
    new = result.get("messages") or "(no intermediate transcript)"
    prompt = JUDGE_PROMPT.format(request=task["prompt"], original=task["response"], reaction=task["reaction"] or "(none)",
                                 new=new, delivered=result["response"], changed=", ".join(result["changed"]) or "none",
                                 diff=diff, goal=JUDGE_GOAL[task["label"]])
    verdict = headless.judge(prompt, model)
    answer = verdict["answer"] or {}
    if verdict["error"] or str(answer.get("pass", "")).lower() not in ("yes", "no"):
        reason = verdict["error"] or "no valid judge verdict"
        return result | {"pass": False, "reason": reason, "error": reason, "judge_cost_usd": verdict["cost_usd"]}
    return result | {"pass": str(answer.get("pass", "")).lower() == "yes", "reason": answer.get("reason") or verdict["error"],
                     "judge_cost_usd": verdict["cost_usd"]}


def system_key(root: Path, arm: str) -> dict:
    pins = {}
    for name, repo in snapshot.repositories(root).items():
        if name not in ("codebox", "treejev"):
            continue
        info = snapshot.working_tree(repo)
        if not info:
            raise OSError(f"cannot pin {name}")
        patch = snapshot.patch_of(repo, info)
        if info["dirty"] and not patch:
            raise OSError(f"cannot pin dirty {name}")
        pins[name] = {"head": info["head"], "patch": None}
        if patch:
            pins[name]["patch"] = githubsink.blob_sha(patch)
    runtime = snapshot.runtimePins(root)
    if len(pins) != 2 or not runtime:
        raise OSError("cannot pin both agent tools and installed runtime")
    setup = "recorded"
    if arm == "current":
        setup = snapshot.manifest_id({k: githubsink.blob_sha(p.read_bytes()) for k, p in snapshot.setup_files(root).items()})
    return {"arm": arm, "tools": pins, "runtime": runtime, "setup": setup}


def mismatchedPin(task, key):
    if key["arm"] == "recorded":
        if task.get("fidelity") != "exact":
            return "recorded replay requires an exact project snapshot"
        if not task.get("runtime") or task["runtime"] != key["runtime"]:
            return "missing or mismatched recorded runtime"
        for name, pin in key["tools"].items():
            saved = task.get("repos", {}).get(name, {})
            if not saved.get("head") or (saved.get("dirty") and not saved.get("patch")):
                return f"missing recorded {name} snapshot"
            if any(saved.get(k) != v for k, v in pin.items()):
                return f"recorded {name} differs from installed tools"
    return ""


def pinnedAttempt(context, task, transcript, runDir):
    settings, root, args, key = context
    invalid = {"task": task["id"], "ok": False, "checks": [], "cost_usd": 0.0}
    try:
        problem = mismatchedPin(task, key)
        if problem:
            return invalid | {"error": problem}
        if system_key(root, args.arm) != key:
            return invalid | {"error": "environment drift before replay"}
        result = replay_once(settings, root, task, args, transcript, runDir)
        if system_key(root, args.arm) != key:
            return result | {"ok": False, "error": "environment drift during replay"}
        return result
    except (ValueError, OSError) as error:
        return invalid | {"error": str(error)}


def summary_of(tasks: list[dict], results: list[dict]) -> dict:
    labels = {task["id"]: task["label"] for task in tasks}
    groups = {}
    for name, label in (("fixed", "0"), ("held", "1")):
        chosen = [result for result in results if labels[result["task"]] == label and not result["error"]]
        groups[name] = {"passed": sum(1 for result in chosen if result["pass"]), "runs": len(chosen)}
    return {"tasks": len(tasks), "runs": len(results), "groups": groups,
            "cost_usd": round(sum(result["cost_usd"] + result.get("judge_cost_usd", 0.0) for result in results), 4),
            "errors": sum(1 for result in results if result["error"])}


def refused_retest(settings: dict, suite_id: str, key: dict) -> bool:
    return any(row["suite"] == suite_id and row["system"] == key for row in read_jsonl(settings, TEST_LEDGER))


def cmd_split(args) -> int:
    root = ledger.project_root(args)
    settings = hub(root)
    rows = gradedPrompts(root)
    if args.reset and read_jsonl(settings, TEST_LEDGER):
        print("replay split: a test run has used this split, so it is not reset", file=sys.stderr)
        return 3
    existing = {} if args.reset else read_json(settings, SPLITS_FILE, {})
    splits = assign_splits(session_starts(rows), existing, args.share)
    added = len(splits) - len(existing)
    githubsink.put_file(settings, SPLITS_FILE, json.dumps(splits, indent=1, sort_keys=True) + "\n")
    githubsink.finish(settings, "replay split")
    tested = sum(1 for split in splits.values() if split == "test")
    print(f"replay split: {len(splits)} sessions, {tested} test, {len(splits) - tested} dev; {added} newly assigned")
    return 0


def cmd_suite(args) -> int:
    root = ledger.project_root(args)
    settings = hub(root)
    splits = read_json(settings, SPLITS_FILE, {})
    if not splits:
        print("replay suite: no split yet; run `tree-eval replay split` first", file=sys.stderr)
        return 2
    tasks = suite_tasks(gradedPrompts(root), splits, tuple(args.fidelity))
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text("".join(json.dumps(task, ensure_ascii=False) + "\n" for task in tasks), encoding="utf-8")
    counts = {(task["split"], task["fidelity"], task["label"]): 0 for task in tasks}
    for task in tasks:
        counts[(task["split"], task["fidelity"], task["label"])] += 1
    print(f"replay suite: {len(tasks)} tasks written to {args.out}")
    for (split, fidelity, label), count in sorted(counts.items()):
        print(f"  {split} {fidelity} label {label}: {count}")
    return 0


def cmd_run(args) -> int:
    root = ledger.project_root(args)
    settings = hub(root)
    if args.split == "test" and not args.final:
        print("replay run: the test split needs --final", file=sys.stderr)
        return 2
    raw = Path(args.suite).read_bytes()
    suite_id = hashlib.sha256(raw).hexdigest()[:16]
    tasks = [task for task in map(json.loads, raw.decode("utf-8").splitlines()) if task["split"] == args.split]
    if args.task:
        tasks = [task for task in tasks if task["id"] in args.task or task.get("unit") in args.task]
    tasks = tasks[:args.limit] if args.limit else tasks
    if not tasks:
        print("replay run: no matching tasks", file=sys.stderr)
        return 2
    try:
        key = system_key(root, args.arm)
    except OSError as error:
        print(f"replay run: {error}", file=sys.stderr)
        return 2
    if args.arm == "recorded":
        for task in tasks:
            issue = mismatchedPin(task, key)
            if issue:
                print(f"replay run: {task['id']}: {issue}", file=sys.stderr)
                return 2
    if args.split == "test" and refused_retest(settings, suite_id, key) and not args.allow_retest:
        print("replay run: this suite's test split was already run on this system; --allow-retest runs it again", file=sys.stderr)
        return 3
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    run_dir = Path(args.out) / f"{stamp}-{args.arm}-{args.split}"
    run_dir.mkdir(parents=True, exist_ok=True)
    results = []
    for task in tasks:
        transcript = transcript_of(settings, root, task["session"])
        for repeat in range(args.repeats):
            attempt = pinnedAttempt((settings, root, args, key), task, transcript, run_dir)
            result = judged(task, attempt, args.judge_model) | {"repeat": repeat, "unit": task.get("unit")}
            results.append(result)
            verdict = "error" if result["error"] else "pass" if result["pass"] else "fail"
            print(f"  {task['id']} #{repeat + 1}: {verdict}: {(result['reason'] or '')[:120]}")
    summary = summary_of(tasks, results) | {"suite": suite_id, "split": args.split, "system": key, "model": args.model,
                                            "judge_model": args.judge_model, "repeats": args.repeats, "date": now()}
    results_text = "".join(json.dumps(result, ensure_ascii=False) + "\n" for result in results)
    summary_text = json.dumps(summary, indent=1) + "\n"
    (run_dir / "results.jsonl").write_text(results_text, encoding="utf-8")
    (run_dir / "summary.json").write_text(summary_text, encoding="utf-8")
    githubsink.put_file(settings, f"{RUNS_FOLDER}/{run_dir.name}/results.jsonl", results_text)
    githubsink.put_file(settings, f"{RUNS_FOLDER}/{run_dir.name}/summary.json", summary_text)
    if args.split == "test":
        earlier = githubsink.read_file(settings, TEST_LEDGER) or b""
        entry = json.dumps({"date": summary["date"], "suite": suite_id, "system": key, "run": run_dir.name}) + "\n"
        githubsink.put_file(settings, TEST_LEDGER, earlier + entry.encode("utf-8"))
    githubsink.finish(settings, f"replay {args.split}")
    fixed, held = summary["groups"]["fixed"], summary["groups"]["held"]
    print(f"replay run ({args.arm}, {args.split}): originally failed, now pass {wilson_text(fixed['passed'], fixed['runs'])}; "
          f"originally passed, still pass {wilson_text(held['passed'], held['runs'])}; {summary['errors']} errors; cost ${summary['cost_usd']:.2f}; {run_dir}")
    return 0


def replayState(run):
    state = dict(run["state"])
    for key, value in state.items():
        if not isinstance(value, dict) or not isinstance(value.get("file"), str):
            continue
        digest = run.get("draftSha256") or ""
        fields = {"answer_check": "answer", "report_check": "draft"}
        if fields.get(run["treeId"]) != key or not re.fullmatch("[a-f0-9]{64}", digest):
            return None
        folder = os.environ.get("TREEJEV_REPLAY_DRAFTS")
        if not folder or not Path(folder).is_absolute():
            return None
        try:
            directory = Path(folder).lstat()
            if Path(folder).is_symlink() or directory.st_mode & 0o077 or directory.st_uid != os.getuid():
                return None
            copy = Path(folder) / (digest + ".md")
            if copy.is_symlink() or copy.stat().st_mode & 0o077:
                return None
            text = copy.read_bytes().decode()
        except (OSError, UnicodeError):
            return None
        normalized = text.replace("\r\n", "\n").rstrip("\n")
        if hashlib.sha256(normalized.encode()).hexdigest() != digest:
            return None
        state[key] = text
    return state


def recorded_runs(settings: dict) -> list[dict]:
    with githubsink.Locked(githubsink.clone_of(settings)):
        clone = githubsink.ensure_clone(settings)
        if clone is None:
            raise OSError("the session-data repository is not available")
        prefix = githubsink.repo_path(settings, TURN_RECORDS_FOLDER) + "/"
        tree = githubsink.tree_of(clone)
        paths = sorted(path for path in tree if path.startswith(prefix) and path.endswith(".json"))
        blobs = githubsink.read_blobs(clone, sorted({tree[path] for path in paths}))
    runs, seen = [], set()
    for path in paths:
        try:
            record = json.loads(blobs[tree[path]].decode("utf-8"))
        except ValueError:
            continue
        for position, run in enumerate(record.get("treeRuns") or []):
            unit = f"{record.get('sessionId')}-{record.get('turn')}-{position}"
            if run.get("state") and unit not in seen and str(run.get("outcome", "")).startswith(OUTCOME_PREFIX):
                seen.add(unit)
                runs.append({"id": unit, "tree": run["treeId"], "label": run["outcome"][len(OUTCOME_PREFIX):], "state": replayState(run), "effects": run.get("effects")})
    return runs


def cmd_trees(args) -> int:
    root = ledger.project_root(args)
    runs = [run for run in recorded_runs(hub(root)) if not args.tree or run["tree"] in args.tree]
    if not runs:
        print("replay trees: no recorded tree run carries its state yet (TreeJev records it on runs made after the change)")
        return 0
    by_tree: dict[str, list[dict]] = {}
    for run in runs:
        by_tree.setdefault(run["tree"], []).append(run)
    for tree, tree_runs in sorted(by_tree.items()):
        chosen = tree_runs[-args.limit:] if args.limit else tree_runs
        available = [run for run in chosen if run["state"] is not None]
        if len(available) < len(chosen):
            print(f"{tree}: {len(chosen) - len(available)} missing or unverifiable inputs excluded")
        if not available:
            continue
        chosen = available
        recorded = {run["id"]: run.get("effects") for run in chosen}
        results = runner.run_rows([{"id": run["id"], "label": run["label"], "state": run["state"]} for run in chosen], tree, str(root), workers=args.workers)
        errors = [result for result in results if result["predicted"] == "error"]
        moved = [result for result in results if result["predicted"] not in (result["label"], "error")]
        acting = [result for result in results if result["predicted"] == result["label"] and recorded[result["id"]] is not None and result.get("effects") != recorded[result["id"]]]
        unchanged = len(results) - len(moved) - len(acting) - len(errors)
        print(f"{tree}: {unchanged} of {len(results)} decisions unchanged, {len(moved)} changed action, {len(acting)} changed effects, {len(errors)} errors")
        for result in moved:
            print(f"  {result['id']}: was {result['label']}, now {result['predicted']}")
        for result in acting:
            print(f"  {result['id']}: {result['label']} now acts with {json.dumps(result.get('effects'))}, was {json.dumps(recorded[result['id']])}")
    return 0


def cmd_versions(args) -> int:
    root = ledger.project_root(args)
    rows = [row for row in gradedPrompts(root) if row.get("label")]
    groups: dict[str, list[dict]] = {}
    for row in rows:
        groups.setdefault(str((row.get("versions") or {}).get(args.by) or "none"), []).append(row)
    print(f"label 1 rate by {args.by}, {len(rows)} labelled prompts; prompts differ between versions, so a gap is a lead and not a measured effect")
    for version, members in sorted(groups.items(), key=lambda item: min(row.get("started_at") or "" for row in item[1])):
        ones = sum(1 for row in members if str(row["label"]["value"]) == "1")
        stamps = sorted(row.get("started_at") or "" for row in members)
        print(f"  {version}: {wilson_text(ones, len(members))}, {stamps[0][:10]} to {stamps[-1][:10]}")
    return 0


def cmd_drop(args) -> int:
    root = ledger.project_root(args)
    settings = hub(root)
    tested = {row["run"] for row in read_jsonl(settings, TEST_LEDGER)}
    refused = [run for run in args.runs if run in tested]
    if refused:
        print(f"replay drop: {', '.join(refused)} is on the test ledger and stays", file=sys.stderr)
        return 3
    for run in args.runs:
        githubsink.remove_folder(settings, f"{RUNS_FOLDER}/{run}")
    done = githubsink.finish(settings, "replay drop")
    print(f"replay drop: {len(args.runs)} runs taken out" if done else "replay drop: the commit or push failed")
    return 0 if done else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="tree-eval replay")
    commands = parser.add_subparsers(dest="command", required=True)
    split = commands.add_parser("split")
    split.add_argument("--share", type=float, default=TEST_SHARE)
    split.add_argument("--reset", action="store_true")
    split.set_defaults(handler=cmd_split)
    suite = commands.add_parser("suite")
    suite.add_argument("--out", required=True)
    suite.add_argument("--fidelity", nargs="+", choices=FIDELITIES, default=["exact", "commit"])
    suite.set_defaults(handler=cmd_suite)
    run = commands.add_parser("run")
    run.add_argument("--suite", required=True)
    run.add_argument("--split", required=True, choices=["dev", "test"])
    run.add_argument("--out", required=True)
    run.add_argument("--arm", choices=ARMS, default="current")
    run.add_argument("--model", default="opus")
    run.add_argument("--judge-model", default="sonnet")
    run.add_argument("--repeats", type=int, default=3)
    run.add_argument("--limit", type=int, default=0)
    run.add_argument("--task", action="append", default=[])
    run.add_argument("--check", action="append", default=[])
    run.add_argument("--submodules", action="store_true")
    run.add_argument("--timeout", type=int, default=REPLAY_SECONDS)
    run.add_argument("--final", action="store_true")
    run.add_argument("--allow-retest", action="store_true")
    run.set_defaults(handler=cmd_run)
    trees = commands.add_parser("trees")
    trees.add_argument("--tree", action="append", default=[])
    trees.add_argument("--limit", type=int, default=0)
    trees.add_argument("--workers", type=int, default=8)
    trees.set_defaults(handler=cmd_trees)
    by_version = commands.add_parser("versions")
    by_version.add_argument("--by", choices=["codebox_plugin", "codebox", "treejev", "flow_and_trees", "project"], default="codebox_plugin")
    by_version.set_defaults(handler=cmd_versions)
    drop = commands.add_parser("drop")
    drop.add_argument("runs", nargs="+")
    drop.set_defaults(handler=cmd_drop)
    for command in (split, suite, run, trees, by_version, drop):
        command.add_argument("--root")
    return parser


def main(argv: list[str]) -> int:
    args = build_parser().parse_args(argv)
    return args.handler(args)
