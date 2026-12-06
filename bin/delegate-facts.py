#!/usr/bin/env python3
import argparse
import fnmatch
import json
import os
import re
import sys
import tomllib


def parse_args():
    parser = argparse.ArgumentParser()
    parser.add_argument("editlist")
    parser.add_argument("--root", default=os.getcwd())
    return parser.parse_args()


def load_settings(root):
    settings = {
        "riskyPaths": [],
        "riskyTerms": [],
        "agentPaths": [],
        "testRoots": ["Tests", "tests", "test"],
        "writesFewMax": 10,
        "writesManyMin": 100,
        "writesManyFiles": 6,
    }
    for filename in ("research.toml", "research.local.toml"):
        conf_path = os.path.join(root, ".claude", filename)
        if os.path.isfile(conf_path):
            try:
                with open(conf_path, "rb") as f:
                    data = tomllib.load(f)
            except (OSError, tomllib.TOMLDecodeError) as e:
                sys.stderr.write(f"settings file {conf_path}: {e}\n")
                sys.exit(2)
            delegate = data.get("delegate", {})
            if isinstance(delegate, dict):
                settings.update(delegate)
    return settings


def is_under_test_root(entry, test_roots):
    test_roots_set = set(test_roots)
    g_norm = os.path.normpath(entry["glob_path"]).replace("\\", "/")
    if not g_norm.startswith("/"):
        dirs = [comp for comp in g_norm.split("/")[:-1] if comp]
        if any(d in test_roots_set for d in dirs):
            return True
    else:
        p_norm = os.path.normpath(entry["path"]).replace("\\", "/")
        dirs = [comp for comp in p_norm.split("/")[:-1] if comp]
        if any(d in test_roots_set for d in dirs):
            return True
    return False


def test_names_code(content, symbol, part, stem):
    if symbol != part and symbol in content:
        return True
    part_pattern = re.compile(r"\b" + re.escape(part) + r"\b")
    stem_pattern = re.compile(r"\b" + re.escape(stem) + r"\b")
    return bool(part_pattern.search(content) and stem_pattern.search(content))


def entry_reach(e, settings):
    risky_hits = []
    for g in settings["riskyPaths"]:
        if fnmatch.fnmatch(e["glob_path"], g):
            risky_hits.append(f"{e['path']}: {g}")
    for term in settings["riskyTerms"]:
        if term in e["symbol"] or term in e["change"]:
            risky_hits.append(f"{e['path']}: {term}")

    agent_hits = []
    for g in settings["agentPaths"]:
        if fnmatch.fnmatch(e["glob_path"], g):
            agent_hits.append(f"{e['path']}: {g}")

    if risky_hits:
        return "risky", risky_hits, agent_hits
    if agent_hits:
        return "agentSystem", risky_hits, agent_hits
    return "plain", risky_hits, agent_hits


def measure(entries, root, settings, include_paths=False):
    unlocated = []
    for e in entries:
        if e["symbol"] == "-":
            continue
        if not os.path.isfile(e["full_path"]):
            unlocated.append(f"{e['path']} | {e['symbol']}")
            continue
        try:
            with open(e["full_path"], "r", encoding="utf-8") as f:
                content = f.read()
            if e["symbol"] not in content:
                unlocated.append(f"{e['path']} | {e['symbol']}")
        except Exception:
            unlocated.append(f"{e['path']} | {e['symbol']}")

    located = "yes" if not unlocated else "no"

    risky_hits = []
    agent_hits = []
    reach_classes = set()
    for e in entries:
        rc, r_hits, a_hits = entry_reach(e, settings)
        reach_classes.add(rc)
        risky_hits.extend(r_hits)
        agent_hits.extend(a_hits)

    if risky_hits:
        reach = "risky"
        reach_hits = risky_hits
    elif agent_hits:
        reach = "agentSystem"
        reach_hits = agent_hits
    else:
        reach = "plain"
        reach_hits = []

    if all(e["change"].strip().lower().startswith("refactor.") for e in entries):
        how = "command"
    else:
        how = "written"

    num_entries = len(entries)
    total_files = len(set(e["path"] for e in entries))
    total_new_lines = sum(e["newLines"] for e in entries)

    if total_new_lines >= settings["writesManyMin"] or total_files >= settings["writesManyFiles"]:
        writes = "many"
    elif total_new_lines <= settings["writesFewMax"] and total_files <= 1:
        writes = "few"
    else:
        writes = "some"

    entry_has_test_root = any(
        is_under_test_root(e, settings["testRoots"])
        for e in entries
    )

    candidates = []
    for e in entries:
        if e["symbol"] != "-" and not is_under_test_root(e, settings["testRoots"]):
            parts = [p.strip() for p in re.split(r"::|\.", e["symbol"]) if p.strip()]
            stem = os.path.splitext(os.path.basename(e["full_path"]))[0]
            if parts and stem:
                candidates.append((e["symbol"], parts[-1], stem))

    test_file_hits = set()
    real_root = os.path.realpath(root)
    seen_dirs = set()
    if candidates:
        for tr in settings["testRoots"]:
            test_dir = os.path.join(root, tr)
            if not os.path.isdir(test_dir):
                continue
            identity = (os.stat(test_dir).st_dev, os.stat(test_dir).st_ino)
            if identity in seen_dirs:
                continue
            seen_dirs.add(identity)
            for dirpath, dirnames, filenames in os.walk(os.path.realpath(test_dir)):
                for filename in filenames:
                    full_test_file = os.path.join(dirpath, filename)
                    try:
                        with open(full_test_file, "r", encoding="utf-8") as f:
                            content = f.read()
                    except Exception:
                        continue
                    if any(test_names_code(content, symbol, part, stem) for symbol, part, stem in candidates):
                        rel = os.path.relpath(full_test_file, real_root).replace(os.sep, "/")
                        test_file_hits.add(rel)

    if entry_has_test_root or test_file_hits:
        check = "test"
        check_hits = sorted(test_file_hits)
    else:
        check = None
        check_hits = []

    file_word = "file" if total_files == 1 else "files"
    entry_word = "entry" if num_entries == 1 else "entries"
    existing_count = sum(1 for e in entries if e["symbol"] != "-")
    new_count = sum(1 for e in entries if e["symbol"] == "-")
    existing_word = "entry" if existing_count == 1 else "entries"
    new_word = "entry" if new_count == 1 else "entries"

    scale = (
        f"{total_files} {file_word}, "
        f"{num_entries} {entry_word}, "
        f"{total_new_lines} new lines (estimate), "
        f"{existing_count} {existing_word} edit existing code, "
        f"{new_count} {new_word} add new code"
    )

    unfilled = ["settled", "brief", "tuned"]
    if check is None:
        unfilled.append("check")

    facts = {
        "entries": num_entries,
        "files": total_files,
    }
    if include_paths:
        facts["paths"] = list(dict.fromkeys(e["raw_path"] for e in entries))
    facts.update({
        "newLines": total_new_lines,
        "located": located,
        "unlocated": unlocated,
        "reach": reach,
        "reachHits": reach_hits,
        "how": how,
        "writes": writes,
    })
    if check is not None:
        facts["check"] = check
    facts["checkHits"] = check_hits
    facts["scale"] = scale
    facts["unfilled"] = unfilled
    facts["mixed"] = "yes" if len(reach_classes) > 1 else "no"
    return facts


def main():
    args = parse_args()
    root = os.path.abspath(args.root)
    settings = load_settings(root)

    if args.editlist == "-":
        raw_lines = sys.stdin.readlines()
    else:
        if not os.path.isfile(args.editlist):
            sys.stderr.write(f"file not found: {args.editlist}\n")
            sys.exit(2)
        try:
            with open(args.editlist, "r", encoding="utf-8") as f:
                raw_lines = f.readlines()
        except OSError as e:
            sys.stderr.write(f"cannot read edit list: {e}\n")
            sys.exit(2)

    entries = []
    by_part = {}
    for n, raw_line in enumerate(raw_lines, 1):
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        part_name = "main"
        rest = stripped
        if stripped.startswith("["):
            match = re.match(r"^\[([A-Za-z0-9_.-]+)\]\s*(.*)$", stripped)
            if not match:
                sys.stderr.write(f"line {n}: bad part name\n")
                sys.exit(2)
            part_name = match.group(1)
            rest = match.group(2)
        parts = rest.split("|", 3)
        if len(parts) != 4:
            sys.stderr.write(f"line {n}: expected 4 fields\n")
            sys.exit(2)
        raw_path = parts[0].strip()
        symbol = parts[1].strip()
        new_lines_str = parts[2].strip()
        change = parts[3].strip()
        try:
            new_lines = int(new_lines_str)
        except ValueError:
            sys.stderr.write(f"line {n}: newLines must be an integer\n")
            sys.exit(2)

        if raw_path.startswith("~"):
            path = os.path.expanduser(raw_path)
            full_path = os.path.abspath(path)
        elif raw_path.startswith("/"):
            path = raw_path
            full_path = os.path.abspath(path)
        else:
            path = raw_path
            full_path = os.path.abspath(os.path.join(root, path))

        try:
            rel = os.path.relpath(full_path, root)
            if not rel.startswith("..") and rel != ".." and not os.path.isabs(rel):
                glob_path = rel.replace(os.sep, "/")
            else:
                glob_path = full_path.replace(os.sep, "/")
        except ValueError:
            glob_path = full_path.replace(os.sep, "/")

        entry = {
            "path": path,
            "raw_path": raw_path,
            "full_path": full_path,
            "glob_path": glob_path,
            "symbol": symbol,
            "newLines": new_lines,
            "change": change,
        }
        entries.append(entry)
        by_part.setdefault(part_name, []).append(entry)

    if not entries:
        sys.stderr.write("edit list has no entries\n")
        sys.exit(2)

    parts_facts = {
        part_name: measure(part_entries, root, settings, include_paths=True)
        for part_name, part_entries in by_part.items()
    }

    facts = measure(entries, root, settings)
    facts["mixed"] = "yes" if any(p["mixed"] == "yes" for p in parts_facts.values()) else "no"
    facts["parts"] = parts_facts

    print(json.dumps(facts, indent=2))


if __name__ == "__main__":
    main()
