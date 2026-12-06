from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import os
import random
import sys

from treeval import claims, ledger, paths, replay, runner, score


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="treeval",
        epilog="Additional subcommands: ledger, align, realign, claims, paths, replay (pass <subcommand> --help for details).",
    )
    subparsers = parser.add_subparsers(dest="subcommand", required=True)

    # split
    split_p = subparsers.add_parser("split")
    split_p.add_argument("--dataset", required=True)
    split_p.add_argument("--out", required=True)
    split_p.add_argument("--seed", required=True, type=int)
    split_p.add_argument("--test-fraction", required=True, type=float)

    # run
    run_p = subparsers.add_parser("run")
    run_p.add_argument("--dataset", required=True)
    run_p.add_argument("--tree", required=True)
    run_p.add_argument("--root", required=True)
    run_p.add_argument("--split", required=True, choices=["dev", "test"])
    run_p.add_argument("--out", required=True)
    run_p.add_argument("--final", action="store_true", default=False)
    run_p.add_argument("--allow-retest", action="store_true", default=False)
    run_p.add_argument("--workers", type=int, default=8)
    run_p.add_argument("--note", type=str, default="")
    run_p.add_argument("--treejev-bin", type=str, default="treejev")
    run_p.add_argument("--cache", type=str, default=None)

    # compare
    compare_p = subparsers.add_parser("compare")
    compare_p.add_argument("--a", required=True)
    compare_p.add_argument("--b", required=True)

    return parser


def _handle_split(args: argparse.Namespace) -> int:
    rows = []
    with open(args.dataset, "r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if line:
                rows.append(json.loads(line))

    by_label: dict[str, list[str]] = {}
    for r in rows:
        by_label.setdefault(r["label"], []).append(r["id"])

    test_ids_by_label: dict[str, set[str]] = {}
    for label, ids in by_label.items():
        sorted_ids = sorted(ids)
        rng = random.Random(f"{args.seed}:{label}")
        rng.shuffle(sorted_ids)
        n_test = round(len(sorted_ids) * args.test_fraction)
        test_ids_by_label[label] = set(sorted_ids[:n_test])

    out_dir = os.path.dirname(args.out)
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)

    with open(args.out, "w", encoding="utf-8") as handle:
        for r in rows:
            lbl = r["label"]
            r["split"] = "test" if r["id"] in test_ids_by_label.get(lbl, set()) else "dev"
            handle.write(json.dumps(r) + "\n")

    return 0


def _handle_run(args: argparse.Namespace) -> int:
    if args.split == "test" and not args.final:
        sys.stderr.write("Error: --final is required for test split\n")
        return 2

    ledger_path = os.path.join(args.out, "test-ledger.tsv")
    dataset_sha256 = ""
    is_retest = False
    if args.split == "test":
        with open(args.dataset, "rb") as handle:
            dataset_sha256 = hashlib.sha256(handle.read()).hexdigest().lower()

        if os.path.exists(ledger_path):
            with open(ledger_path, "r", encoding="utf-8") as handle:
                for line in handle:
                    parts = line.strip().split("\t")
                    if len(parts) > 1 and parts[1] == dataset_sha256:
                        is_retest = True
                        break

        if is_retest and not args.allow_retest:
            sys.stderr.write("Error: dataset already tested. Pass --allow-retest to re-run.\n")
            return 3

    rows = []
    with open(args.dataset, "r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if line:
                item = json.loads(line)
                if item.get("split") == args.split:
                    rows.append(item)

    results = runner.run_rows(
        rows,
        args.tree,
        args.root,
        workers=args.workers,
        cache_dir=args.cache,
        treejev_bin=args.treejev_bin,
    )
    s = score.score(results)

    now = datetime.datetime.now()
    date_str = now.strftime("%Y-%m-%d %H:%M:%S")
    time_prefix = now.strftime("%Y%m%d-%H%M%S")
    base_folder_name = f"{time_prefix}-{args.split}"
    runs_dir = os.path.join(args.out, "runs")
    os.makedirs(runs_dir, exist_ok=True)

    run_folder = os.path.join(runs_dir, base_folder_name)
    if os.path.exists(run_folder):
        i = 2
        while os.path.exists(f"{run_folder}-{i}"):
            i += 1
        run_folder = f"{run_folder}-{i}"
    os.makedirs(run_folder)

    with open(os.path.join(run_folder, "results.jsonl"), "w", encoding="utf-8") as handle:
        for r in results:
            handle.write(json.dumps(r) + "\n")

    with open(os.path.join(run_folder, "score.json"), "w", encoding="utf-8") as handle:
        json.dump(s, handle, indent=2)

    report_text = score.render_markdown(
        s,
        f"{args.tree} {args.split} run",
        show_misses=(args.split == "dev"),
    )
    with open(os.path.join(run_folder, "report.md"), "w", encoding="utf-8") as handle:
        handle.write(report_text)

    clean_note = args.note.replace("\t", " ").replace("\r", " ").replace("\n", " ")
    th = runner.tree_hash(args.root)
    runs_tsv = os.path.join(args.out, "runs.tsv")
    is_new = not os.path.exists(runs_tsv) or os.path.getsize(runs_tsv) == 0
    with open(runs_tsv, "a", encoding="utf-8") as handle:
        if is_new:
            handle.write("date\tsplit\ttree_hash\tn\tcorrect\taccuracy\tnote\trun_dir\n")
        handle.write(
            f"{date_str}\t{args.split}\t{th}\t{s['n']}\t{s['correct']}\t{s['accuracy']:.4f}\t{clean_note}\t{run_folder}\n"
        )

    if args.split == "test":
        status = "retest" if is_retest else "first"
        with open(ledger_path, "a", encoding="utf-8") as handle:
            handle.write(
                f"{date_str}\t{dataset_sha256}\t{th}\t{s['correct']}\t{s['n']}\t{clean_note}\t{status}\n"
            )

    sys.stdout.write(report_text)
    return 0


def _handle_compare(args: argparse.Namespace) -> int:
    a_path = os.path.join(args.a, "results.jsonl")
    b_path = os.path.join(args.b, "results.jsonl")

    a_results = []
    with open(a_path, "r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if line:
                a_results.append(json.loads(line))

    b_results = []
    with open(b_path, "r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if line:
                b_results.append(json.loads(line))

    try:
        c = score.compare(a_results, b_results)
    except ValueError as exc:
        sys.stderr.write(f"{exc}\n")
        return 2

    for key, label in [("fixed", "Fixed"), ("broken", "Broken"), ("both_wrong", "Both wrong")]:
        ids = c[key]
        line = f"{label}: {len(ids)}"
        if ids:
            line += f": {', '.join(ids)}"
        print(line)
    print(f"Net: {c['net']}")

    return 0


def main(argv: list[str] | None = None) -> int:
    if argv is None:
        argv = sys.argv[1:]

    if argv and argv[0] in ("ledger", "align", "realign", "--root"):
        return ledger.main(argv)

    if argv and argv[0] == "claims":
        return claims.main(argv[1:])

    if argv and argv[0] == "paths":
        return paths.main(argv[1:])

    if argv and argv[0] == "replay":
        return replay.main(argv[1:])

    parser = _build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else 2

    if args.subcommand == "split":
        return _handle_split(args)
    elif args.subcommand == "run":
        return _handle_run(args)
    elif args.subcommand == "compare":
        return _handle_compare(args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
