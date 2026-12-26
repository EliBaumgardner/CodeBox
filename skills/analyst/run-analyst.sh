#!/usr/bin/env bash
{
set -uo pipefail

usage="usage: run-analyst.sh --out <scratch folder outside the repository> [--tier <name>] [--brief analysis|inquiry] [--position <file>, required for analysis] <question>"
out_dir=""
brief="analysis"
position=""
while [ "${1:-}" = "--out" ] || [ "${1:-}" = "--tier" ] || [ "${1:-}" = "--brief" ] || [ "${1:-}" = "--position" ]; do
    if [ -z "${2:-}" ]; then
        echo "$usage" >&2
        exit 2
    fi
    case "$1" in
        --out) out_dir="$2" ;;
        --tier) export CODEBOX_TIER="$2" ;;
        --brief) brief="$2" ;;
        --position) position="$2" ;;
    esac
    shift 2
done
case "$brief" in
    analysis) brief_file="scratch.toml" ;;
    inquiry) brief_file="inquiry.toml" ;;
    *)
        echo "unknown brief \"$brief\": use analysis or inquiry" >&2
        exit 2
        ;;
esac
subject="$*"
if [ -z "$out_dir" ] || [ -z "$subject" ]; then
    echo "$usage" >&2
    exit 2
fi

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
. "$here/../../lib/project.sh"
. "$here/../../lib/analyst.sh"
. "$here/../../lib/keep-awake.sh"

project_root="$(pwd -P)"
case "$out_dir" in
    /*) ;;
    *) out_dir="$PWD/$out_dir" ;;
esac
case "$out_dir/" in
    "$PWD/"* | "$project_root/"*)
        echo "the scratch folder $out_dir is inside the repository; give a folder in the session scratchpad" >&2
        exit 2
        ;;
esac
mkdir -p "$out_dir" || { echo "cannot create $out_dir" >&2; exit 2; }
out_dir="$(cd "$out_dir" && pwd -P)"
case "$out_dir/" in
    "$project_root/"*)
        echo "the scratch folder $out_dir resolves inside the repository; give a folder in the session scratchpad" >&2
        exit 2
        ;;
esac
findings="$out_dir/findings.md"
if [ -e "$findings" ]; then
    echo "$findings already exists; give each question a folder of its own" >&2
    exit 2
fi

find_position_problems() {
    if [ ! -s "$position" ]; then
        echo "- No position file at $position."
        return
    fi
    for section in "Position" "Claims" "Would change it"; do
        if ! awk -v heading="## $section" '$0 == heading { inside = 1; next } /^## / { inside = 0 } inside && NF { found = 1 } END { exit !found }' "$position"; then
            echo "- $position has no '## $section' section with text under it."
        fi
    done
    if ! awk '/^## Claims/ { inside = 1; next } /^## / { inside = 0 } inside' "$position" | grep -qE '^- .*([A-Za-z0-9_./-]+\.[A-Za-z0-9]+:[0-9]+|https?://)'; then
        echo "- The Claims section of $position has no claim line starting with '- ' that names a path:line."
    fi
    "$suite_root/bin/tree-eval" claims "$position" --root "$project_root" --root "$suite_root"
}

if [ "$brief" = "analysis" ]; then
    if [ -z "$position" ]; then
        echo "an analysis run needs --position <file>: your own answer to this part, written from your own reading before the run, in three sections: '## Position' (your answer, or Undecided between named options), '## Claims' (the path:line facts it rests on, one per line starting with '- ', each with quote: \"...\") and '## Would change it' (the finding that would change it). The agent never sees it." >&2
        exit 2
    fi
    position_problems="$(find_position_problems)"
    if [ -n "$position_problems" ]; then
        echo "the position file is not ready; fix it and run again:" >&2
        echo "$position_problems" >&2
        exit 2
    fi
fi

run_dir="$out_dir/run"
mkdir -p "$run_dir"
summary="$run_dir/summary.txt"
touch "$run_dir/running"
trap 'rm -f "$run_dir/running"' EXIT

log() {
    printf '%s  %s\n' "$(date '+%H:%M:%S')" "$*" | tee -a "$summary"
}

fail() {
    log "FAILED at stage: $1"
    log "logs: $run_dir"
    exit 1
}

find_findings_problems() {
    if [ ! -s "$findings" ]; then
        echo "- No findings file was written at $findings."
        return
    fi
    if ! grep -q '^## Claims' "$findings"; then
        echo "- $findings has no '## Claims' section."
    fi
    if ! grep -q '^## Open' "$findings"; then
        echo "- $findings has no '## Open' section."
    fi
    if [ "$brief" = "inquiry" ] && ! grep -q '^## Coverage' "$findings"; then
        echo "- $findings has no '## Coverage' section saying how the items were gathered."
    fi
    if [ "$brief" = "analysis" ] && ! grep -q '^## Judgement' "$findings"; then
        echo "- $findings has no '## Judgement' section giving your verdict argued from the claims by number."
    fi
    if [ "$brief" = "analysis" ] && ! grep -q '^## Alternatives' "$findings"; then
        echo "- $findings has no '## Alternatives' section listing the other answers you weighed."
    fi
    awk '/^## Claims/ { inside = 1; next } /^## / { inside = 0 } inside && NF' "$findings" > "$run_dir/claim-lines.txt"
    if ! grep -q '^- ' "$run_dir/claim-lines.txt"; then
        echo "- The Claims section of $findings has no claim lines starting with '- '."
    fi
    grep -vE '^- .*([A-Za-z0-9_./-]+\.[A-Za-z0-9]+:[0-9]+|https?://)' "$run_dir/claim-lines.txt" | sed 's/^/- Claim line without a path:line or link: /'
    "$suite_root/bin/tree-eval" claims "$findings" --root "$project_root" --root "$suite_root" "$@"
}

if [ ! -f "$analyst_profile" ]; then
    log "no project profile at $analyst_profile - run /codebox:init, or set analyst_profile in $config"
    fail "configuration"
fi

set_analyst_command

# Apply the same protection to the original run, its fallback and the correction.
protected=no
if [ -x /usr/bin/sandbox-exec ]; then
    profile='(version 1)(allow default)(deny file-write* (subpath (param "PROJECT")))'
    parameters=(-D "PROJECT=$project_root")
    build_paths=$(PYTHONPATH="$suite_root${PYTHONPATH:+:$PYTHONPATH}" python3 - <<'PY'
from pathlib import Path
from codebox_core.config import load_layered_toml

root = Path.cwd()
settings = load_layered_toml(".claude/research.toml")
builds = [*settings.get("build_trees", []), settings.get("build_dir")]
for name in dict.fromkeys(builds):
    if not name:
        continue
    path = (root / name).resolve()
    if path != root and path.is_relative_to(root) and path == (root / name).absolute():
        print(path)
PY
    ) || fail "build paths"
    index=0
    while IFS= read -r directory; do
        [ -n "$directory" ] || continue
        parameters+=(-D "BUILD$index=$directory")
        profile+="(allow file-write* (subpath (param \"BUILD$index\")))"
        index=$((index + 1))
    done <<< "$build_paths"
    analyst_command=(env GIT_OPTIONAL_LOCKS=0 /usr/bin/sandbox-exec "${parameters[@]}" -p "$profile" "${analyst_command[@]}")
    protected=yes
fi

log "question: $subject"
log "brief: $brief"
log "tier: ${tier:-none (the [pipeline] settings)}"
log "commit: $(git rev-parse --short HEAD)"
log "findings: $findings"
if [ -n "$position" ]; then
    cp "$position" "$run_dir/position.md"
    log "position: $position, copied to $run_dir/position.md before the agent started; the agent is not shown it"
fi

git status --porcelain --untracked-files=all > "$run_dir/git-before.txt"
touch "$run_dir/analysis.marker"

build_prompt "$suite_root/analyst/$brief_file" "$run_dir/prompt.md"

keep_awake
log "$brief agent $analyst on ${analyst_model:-its default model}"
log "running: this takes minutes and analyze.log stays nearly empty until the agent exits; the run is still going while $run_dir/running exists"
"${analyst_command[@]}" -p "$(cat "$run_dir/prompt.md")" > "$run_dir/analyze.log" 2>&1 \
    || fail "analyze ($analyst exited $?, see analyze.log)"

if [ "$brief" = analysis ]; then
    find_findings_problems --review-effects > "$run_dir/problems.txt"
else
    find_findings_problems > "$run_dir/problems.txt"
fi
if [ -s "$run_dir/problems.txt" ]; then
    log "correction 1/1: asking $analyst to fix:"
    cat "$run_dir/problems.txt" | tee -a "$summary"
    build_prompt "$suite_root/analyst/scratch-correct.toml" "$run_dir/correct-prompt.md"
    "${analyst_command[@]}" "${analyst_continue[@]}" -p "$(cat "$run_dir/correct-prompt.md")" > "$run_dir/analyze-correction.log" 2>&1 \
        || fail "analyze correction ($analyst exited $?, see analyze-correction.log)"
    find_findings_problems > "$run_dir/problems.txt"
fi

models="$(models_run "$run_dir"/analyze*.log)"
if [ -n "$models" ] && [ "$models" != "$analyst_model" ]; then
    log "models run: $models ($analyst_model ran out of quota)"
fi
git status --porcelain --untracked-files=all > "$run_dir/git-after.txt"
find .claude "$(dirname "$analyst_profile")" -type f -newer "$run_dir/analysis.marker" ! -path '*/evals/*' ! -path '*/session-data/*' ! -path '*/delegation.tsv' 2>/dev/null > "$run_dir/outside-writes.txt"
if ! cmp -s "$run_dir/git-before.txt" "$run_dir/git-after.txt" || [ -s "$run_dir/outside-writes.txt" ]; then
    log "Project files changed during the run. Check affected findings against the current files."
    diff "$run_dir/git-before.txt" "$run_dir/git-after.txt" >> "$summary"
    cat "$run_dir/outside-writes.txt" >> "$summary"
    if [ "$protected" != yes ]; then
        log "Write attribution unavailable on this platform. No files were reverted."
        fail "write guard"
    fi
fi

if [ -s "$run_dir/problems.txt" ]; then
    log "findings still have problems after the correction:"
    cat "$run_dir/problems.txt" | tee -a "$summary"
    fail "findings shape"
fi

log "claims: $(grep -c '^- ' "$run_dir/claim-lines.txt")"
log "done: $findings"
exit
}
