from collections import Counter


def score(results: list[dict]) -> dict:
    n = len(results)
    correct = sum(1 for r in results if r["predicted"] == r["label"])
    accuracy = (correct / n) if n > 0 else 0.0

    label_counts = Counter(r["label"] for r in results)
    if label_counts:
        # Most common label; on a tie, the alphabetically first
        baseline_label = min(label_counts.keys(), key=lambda l: (-label_counts[l], l))
        baseline_accuracy = label_counts[baseline_label] / n
    else:
        baseline_label = None
        baseline_accuracy = 0.0

    errors = sum(1 for r in results if r["predicted"] == "error")

    # Distinct labels excluding "error"
    labels = set()
    for r in results:
        if r["label"] != "error":
            labels.add(r["label"])
        if r["predicted"] != "error":
            labels.add(r["predicted"])

    per_label = {}
    for lbl in sorted(labels):
        support = sum(1 for r in results if r["label"] == lbl)
        tp = sum(1 for r in results if r["label"] == lbl and r["predicted"] == lbl)
        fp = sum(1 for r in results if r["predicted"] == lbl and r["label"] != lbl)
        fn = sum(1 for r in results if r["label"] == lbl and r["predicted"] != lbl)
        recall = (tp / support) if support > 0 else None
        precision = (tp / (tp + fp)) if (tp + fp) > 0 else None
        per_label[lbl] = {
            "support": support,
            "tp": tp,
            "fp": fp,
            "fn": fn,
            "recall": recall,
            "precision": precision,
        }

    confusion: dict[str, dict[str, int]] = {}
    for r in results:
        actual = r["label"]
        pred = r["predicted"]
        if actual not in confusion:
            confusion[actual] = {}
        confusion[actual][pred] = confusion[actual].get(pred, 0) + 1

    misses = [
        {
            "id": r["id"],
            "label": r["label"],
            "predicted": r["predicted"],
            "confidence": r.get("confidence"),
        }
        for r in results
        if r["predicted"] != r["label"]
    ]

    return {
        "n": n,
        "correct": correct,
        "accuracy": accuracy,
        "baseline_label": baseline_label,
        "baseline_accuracy": baseline_accuracy,
        "errors": errors,
        "per_label": per_label,
        "confusion": confusion,
        "misses": misses,
    }


def compare(a: list[dict], b: list[dict]) -> dict:
    ids_a = [r["id"] for r in a]
    ids_b = [r["id"] for r in b]
    set_a = set(ids_a)
    set_b = set(ids_b)
    if set_a != set_b or len(ids_a) != len(set_a) or len(ids_b) != len(set_b):
        raise ValueError("Results lists must hold the same set of ids")

    b_by_id = {r["id"]: r for r in b}
    fixed = []
    broken = []
    both_wrong = []

    for ra in a:
        row_id = ra["id"]
        rb = b_by_id[row_id]
        a_correct = ra["predicted"] == ra["label"]
        b_correct = rb["predicted"] == rb["label"]

        if not a_correct and b_correct:
            fixed.append(row_id)
        elif a_correct and not b_correct:
            broken.append(row_id)
        elif not a_correct and not b_correct:
            both_wrong.append(row_id)

    return {
        "fixed": fixed,
        "broken": broken,
        "both_wrong": both_wrong,
        "net": len(fixed) - len(broken),
    }


def render_markdown(s: dict, title: str, show_misses: bool = True) -> str:
    lines = [
        f"# {title}",
        "",
        f"Accuracy: {s['correct']}/{s['n']} ({s['accuracy']:.1%})",
        f"Baseline ({s['baseline_label']}): {s['baseline_accuracy']:.1%}",
        f"Errors: {s['errors']}",
        "",
        "| label | support | recall | precision |",
        "| --- | --- | --- | --- |",
    ]
    for lbl in sorted(s["per_label"].keys()):
        info = s["per_label"][lbl]
        rec_str = f"{info['recall']:.1%}" if info["recall"] is not None else "-"
        prec_str = f"{info['precision']:.1%}" if info["precision"] is not None else "-"
        lines.append(f"| {lbl} | {info['support']} | {rec_str} | {prec_str} |")

    if show_misses:
        lines.append("")
        lines.append("## Misses")
        for m in s["misses"]:
            lines.append(
                f"- {m['id']}: expected {m['label']}, got {m['predicted']} (confidence {m['confidence']})"
            )

    return "\n".join(lines) + "\n"
