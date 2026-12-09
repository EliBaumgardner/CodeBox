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
    run       replays each task of one split `--repeats` times. A task is a git worktree at the commit with the patch
              applied and the agent setup written in (`--arm recorded`: the setup saved with the prompt; `--arm
              current`: the setup as it is now), the conversation up to the prompt as a forked transcript, and a
              headless Claude session in a sandbox (writes outside the worktree and network from Bash are refused)
              with only the TreeJev hook and CODEBOX_REPLAY set, so nothing reaches the hub, the ledger or the owner's
              machine. TreeJev's hooks are given a copy of the plugin registry that names the worktree beside the project's
              own project-scope installs, since TreeJev would otherwise fall back to the user-scope installs for the
              worktree's path; Claude Code already loads the plugin from its marketplace source. `--submodules` checks
              out each submodule at the commit the worktree records, cloned with `--shared` from the project's own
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

CodeBox and TreeJev are installed once for the whole machine, so a replay always runs them as they are now; only the
project, its uncommitted work and its agent setup are put back as they were. A task's result records both.
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import os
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
JUDGE_TEXT_CHARACTERS = 6000
JUDGE_DIFF_CHARACTERS = 16000
TREEJEV_HOOK_MARK = "treejev-hook"
TREEJEV_SESSIONS = Path.home() / ".treejev" / "sessions"
PLUGINS_FILE = snapshot.CLAUDE_HOME / "plugins" / "installed_plugins.json"
PLUGINS_ENV = "TREEJEV_CLAUDE_PLUGINS_FILE"
GITLINK_MODE = "160000"
SANDBOX = {"enabled": True, "autoAllowBashIfSandboxed": True, "allowUnsandboxedCommands": False}
OUTCOME_PREFIX = "Final Action: "
JUDGE_GOAL = {
    "0": "The owner's next message shows the ORIGINAL response failed. Pass the NEW response only if it avoids the failure that message "
         "names and does what the owner asked.",
    "1": "The ORIGINAL response succeeded: the owner accepted it. Pass the NEW response only if it also does what the owner asked, at least as well.",
}
JUDGE_PROMPT = """You are scoring a replay for a regression evaluation of an AI coding agent. The same request was answered twice:
once originally and once now, by a newer version of the agent system, from the same code and conversation.

REQUEST (the owner's words):
{request}

ORIGINAL RESPONSE:
{original}

THE OWNER'S NEXT MESSAGE AFTER THE ORIGINAL RESPONSE:
{reaction}

NEW RESPONSE (every message the new run wrote during the turn, in order; the owner's correction may concern any of them):
{new}

FILES THE NEW RUN CHANGED: {changed}

THE NEW RUN'S DIFF (the code it wrote; judge a correction about the code by this, not by what the messages say about it):
{diff}

{goal}

Reply with one JSON object and nothing else: {{"pass": "yes|no", "reason": "<one line naming the evidence>"}}"""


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
    if pointer.get("manifest") and (pointer.get("repos") or {}).get("project"):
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
            "manifest": pointer.get("manifest"), "versions": row.get("versions"), "response": row.get("response") or "",
            "reaction": (reaction or {}).get("prompt") or ""}


def suite_tasks(rows: list[dict], splits: dict[str, str], fidelities: tuple[str, ...]) -> list[dict]:
    reactions = {row["id"]: reaction for row, reaction in labelturn.with_reactions(rows)}
    tasks = [task_of(row, reactions.get(row["id"]), splits.get(row["session"], "dev")) for row in rows
             if row.get("label") and labelturn.from_owner(row.get("prompt") or "")]
    return [task for task in tasks if task["fidelity"] in fidelities and task["head"]]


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
    if manifest is None:
        return None
    found = {}
    for key, sha in manifest.items():
        data = githubsink.read_file(settings, f"{snapshot.BLOBS_FOLDER}/{sha[:2]}/{sha}")
        if data is not None:
            found[key] = data
    return found


def write_setup(files: dict[str, bytes], worktree: Path) -> None:
    memory = snapshot.memory_dir(worktree)
    for key, data in files.items():
        if key.startswith(snapshot.USER_KEY + "/"):
            continue
        target = memory / key[len(snapshot.MEMORY_KEY) + 1:] if key.startswith(snapshot.MEMORY_KEY + "/") else worktree / key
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
    worktree, problem = prepared_worktree(settings, root, task, folder, args.submodules)
    try:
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
        if not mcp_file.is_file():
            mcp_file = root / ".mcp.json"
        command = ["claude", "-p", "--output-format", "json", "--model", args.model, "--setting-sources", "project,local", "--settings", replay_settings(mcp_file),
                   "--permission-mode", "acceptEdits"]
        if prefix:
            sessions_dir = snapshot.CLAUDE_HOME / "projects" / mangled(worktree)
            sessions_dir.mkdir(parents=True, exist_ok=True)
            (sessions_dir / f"{session}.jsonl").write_text(forked_transcript(prefix, root, worktree, session), encoding="utf-8")
            command += ["--resume", session, "--fork-session"]
        env = {**os.environ, ledger.REPLAY_ENV: "1", ledger.REPLAY_LEDGER_ENV: str(run_dir / f"ledger-{task['id']}.jsonl"), PLUGINS_ENV: str(registry_copy)}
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
        subprocess.run(["git", "-C", str(root), "worktree", "remove", "--force", str(worktree)], capture_output=True)
        shutil.rmtree(snapshot.CLAUDE_HOME / "projects" / mangled(worktree), ignore_errors=True)
        shutil.rmtree(folder, ignore_errors=True)


def judged(task: dict, result: dict, model: str) -> dict:
    if not result["ok"]:
        return result | {"pass": False, "reason": result["error"] or "the replayed session did not finish cleanly"}
    if not all(check["passed"] for check in result["checks"]):
        return result | {"pass": False, "reason": "a check failed"}
    diff = "(none)"
    if result.get("diff_file") and Path(result["diff_file"]).is_file():
        diff = Path(result["diff_file"]).read_text(encoding="utf-8")[:JUDGE_DIFF_CHARACTERS]
    new = result.get("messages") or result["response"]
    prompt = JUDGE_PROMPT.format(request=task["prompt"][:JUDGE_TEXT_CHARACTERS], original=task["response"][-JUDGE_TEXT_CHARACTERS:],
                                 reaction=task["reaction"][:JUDGE_TEXT_CHARACTERS] or "(none)", new=new[-JUDGE_TEXT_CHARACTERS:],
                                 changed=", ".join(result["changed"]) or "none", diff=diff, goal=JUDGE_GOAL[task["label"]])
    verdict = headless.judge(prompt, model)
    answer = verdict["answer"] or {}
    return result | {"pass": str(answer.get("pass", "")).lower() == "yes", "reason": answer.get("reason") or verdict["error"],
                     "judge_cost_usd": verdict["cost_usd"]}


def system_key(root: Path, arm: str) -> dict:
    captured = versions.capture(root)
    setup = snapshot.manifest_id({key: githubsink.blob_sha(path.read_bytes()) for key, path in snapshot.setup_files(root).items()})
    return {"arm": arm, "codebox": captured["codebox"], "treejev": captured["treejev"], "setup": setup if arm == "current" else "recorded"}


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
    rows = labelturn.prompt_rows(root)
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
    tasks = suite_tasks(labelturn.prompt_rows(root), splits, tuple(args.fidelity))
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
    key = system_key(root, args.arm)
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
            result = judged(task, replay_once(settings, root, task, args, transcript, run_dir), args.judge_model) | {"repeat": repeat}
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
                runs.append({"id": unit, "tree": run["treeId"], "label": run["outcome"][len(OUTCOME_PREFIX):], "state": run["state"], "effects": run.get("effects")})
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
    rows = [row for row in labelturn.prompt_rows(root) if row.get("label")]
    groups: dict[str, list[dict]] = {}
    for row in rows:
        groups.setdefault(str((row.get("versions") or {}).get(args.by) or "none"), []).append(row)
    print(f"label 1 rate by {args.by}, {len(rows)} labelled prompts; prompts differ between versions, so a gap is a lead and not a measured effect")
    for version, members in sorted(groups.items(), key=lambda item: min(row.get("started_at") or "" for row in item[1])):
        ones = sum(1 for row in members if row["label"]["value"] == 1)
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
