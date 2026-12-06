"""Runner for treeval: runs TreeJev classifier trees against dataset rows."""

from __future__ import annotations

import concurrent.futures
import hashlib
import json
import os
import subprocess
import tempfile
import threading
from pathlib import Path

from treeval.projectfolders import treejev_dir

__all__ = ["tree_hash", "run_rows"]


def tree_hash(root: str) -> str:
    hasher = hashlib.sha256()
    trees_dir = str(treejev_dir(Path(root)) / "trees")
    if os.path.isdir(trees_dir):
        for fname in sorted(os.listdir(trees_dir)):
            if fname.endswith(".json"):
                full_path = os.path.join(trees_dir, fname)
                if os.path.isfile(full_path):
                    hasher.update(fname.encode("utf-8"))
                    with open(full_path, "rb") as handle:
                        hasher.update(handle.read())
    return hasher.hexdigest().lower()


def _extract_error(
    data: dict | None,
    stderr: str,
    stdout: str,
    fallback: str = "Execution failed",
) -> str:
    # 1. JSON error field
    if data and isinstance(data, dict):
        err = data.get("error")
        if err is not None:
            err_str = str(err).strip()
            if err_str:
                return err_str[:300]

    # 2. stderr
    if stderr and stderr.strip():
        return stderr.strip()[:300]

    # 3. stdout
    if stdout and stdout.strip():
        return stdout.strip()[:300]

    # Fallback
    return (fallback.strip() or "Execution failed")[:300]


def _process_single_row(
    row: dict,
    tree_id: str,
    root: str,
    treejev_bin: str,
    timeout: float,
    current_tree_hash: str,
    cache_dir: str | None,
) -> dict:
    row_id = row["id"]
    label = row["label"]
    state = row.get("state", {})

    cache_file = None
    if cache_dir is not None:
        try:
            state_json = json.dumps(state, sort_keys=True)
            raw_key = f"{current_tree_hash}\n{tree_id}\n{state_json}"
            cache_key = hashlib.sha256(raw_key.encode("utf-8")).hexdigest()
            cache_file = os.path.join(cache_dir, f"{cache_key}.json")
            if os.path.isfile(cache_file):
                with open(cache_file, "r", encoding="utf-8") as handle:
                    cached = json.load(handle)
                return {
                    "id": row_id,
                    "label": label,
                    "predicted": cached["predicted"],
                    "confidence": cached["confidence"],
                    "decisionPath": cached["decisionPath"],
                    "effects": cached.get("effects"),
                    "error": cached["error"],
                }
        except Exception:
            pass

    # Temporary file holding json.dumps(row["state"])
    try:
        fd, tmp_path = tempfile.mkstemp(suffix=".json")
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(json.dumps(state))
    except Exception as exc:
        err_msg = (str(exc).strip() or exc.__class__.__name__)[:300]
        return {
            "id": row_id,
            "label": label,
            "predicted": "error",
            "confidence": None,
            "decisionPath": [],
            "error": err_msg or "Failed to write state file",
        }

    try:
        proc = subprocess.run(
            [treejev_bin, "run", tree_id, "--state-file", tmp_path, "--json"],
            cwd=root,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        stdout = proc.stdout or ""
        stderr = proc.stderr or ""
        returncode = proc.returncode

        data = None
        if stdout:
            try:
                data = json.loads(stdout)
            except Exception:
                data = None

        if (
            returncode == 0
            and isinstance(data, dict)
            and data.get("status") == "completed"
            and data.get("error") is None
            and data.get("finalAction") is not None
        ):
            confidence = data.get("confidence")
            if confidence is not None:
                try:
                    confidence = float(confidence)
                except (TypeError, ValueError):
                    confidence = None

            decision_path = data.get("decisionPath")
            if not isinstance(decision_path, list):
                decision_path = []

            result = {
                "id": row_id,
                "label": label,
                "predicted": str(data["finalAction"]),
                "confidence": confidence,
                "decisionPath": decision_path,
                "effects": data.get("effects"),
                "error": None,
            }

            if cache_dir is not None and cache_file is not None and result["predicted"] != "error":
                try:
                    tmp_cache = os.path.join(
                        cache_dir,
                        f".tmp_{os.path.basename(cache_file)}.{os.getpid()}.{threading.get_ident()}",
                    )
                    with open(tmp_cache, "w", encoding="utf-8") as f:
                        json.dump(
                            {
                                "predicted": result["predicted"],
                                "confidence": result["confidence"],
                                "decisionPath": result["decisionPath"],
                                "effects": result["effects"],
                                "error": result["error"],
                            },
                            f,
                        )
                    os.replace(tmp_cache, cache_file)
                except OSError:
                    pass

            return result

        fallback = (
            f"Process exited with code {returncode}"
            if returncode != 0
            else "Execution did not complete"
        )
        err_msg = _extract_error(data, stderr, stdout, fallback=fallback)
        return {
            "id": row_id,
            "label": label,
            "predicted": "error",
            "confidence": None,
            "decisionPath": [],
            "error": err_msg,
        }

    except subprocess.TimeoutExpired as exc:
        out = exc.stdout or ""
        err = exc.stderr or ""
        if isinstance(out, bytes):
            out = out.decode("utf-8", errors="replace")
        if isinstance(err, bytes):
            err = err.decode("utf-8", errors="replace")
        err_msg = _extract_error(
            None,
            err,
            out,
            fallback=f"Command timed out after {timeout} seconds",
        )
        return {
            "id": row_id,
            "label": label,
            "predicted": "error",
            "confidence": None,
            "decisionPath": [],
            "error": err_msg,
        }
    except Exception as exc:
        err_msg = (str(exc).strip() or exc.__class__.__name__)[:300]
        return {
            "id": row_id,
            "label": label,
            "predicted": "error",
            "confidence": None,
            "decisionPath": [],
            "error": err_msg or "Execution failed",
        }
    finally:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass


def run_rows(
    rows: list[dict],
    tree_id: str,
    root: str,
    workers: int = 8,
    cache_dir: str | None = None,
    treejev_bin: str = "treejev",
    timeout: float = 120.0,
) -> list[dict]:
    if cache_dir is not None:
        os.makedirs(cache_dir, exist_ok=True)

    current_tree_hash = tree_hash(root)

    if not rows:
        return []

    max_workers = max(1, workers)
    with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as executor:
        futures = [
            executor.submit(
                _process_single_row,
                row,
                tree_id,
                root,
                treejev_bin,
                timeout,
                current_tree_hash,
                cache_dir,
            )
            for row in rows
        ]
        return [f.result() for f in futures]
