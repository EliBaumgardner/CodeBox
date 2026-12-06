#!/usr/bin/env bash
set -uo pipefail

usage="usage: run-pipeline.sh [--tier <name>] <subject>"
if [ "${1:-}" = "--tier" ]; then
    if [ -z "${2:-}" ]; then
        echo "$usage" >&2
        exit 2
    fi
    export CODEBOX_TIER="$2"
    shift 2
fi
subject="$*"
if [ -z "$subject" ]; then
    echo "$usage" >&2
    exit 2
fi

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
. "$here/../../lib/project.sh"
. "$here/../../lib/analyst.sh"
. "$here/../../lib/agy-stage.sh"
. "$here/../../lib/keep-awake.sh"

analysis=".claude/context/Analysis"
unreviewed="$analysis/Unreviewed"
reviewed="$analysis/Reviewed"
proposals=".claude/context/Proposals"

mkdir -p "$unreviewed/ProgramAudits" "$unreviewed/ResearchReports" \
         "$reviewed/ProgramAudits" "$reviewed/ResearchReports" \
         "$proposals/Unimplemented" "$proposals/Implemented"

run_dir="$(mktemp -d "${TMPDIR:-/tmp}/codebox.XXXXXX")"
summary="$run_dir/summary.txt"

log() {
    printf '%s  %s\n' "$(date '+%H:%M:%S')" "$*" | tee -a "$summary"
}

fail() {
    log "FAILED at stage: $1"
    log "logs: $run_dir"
    exit 1
}

list_unreviewed() {
    find "$unreviewed" -type f -name '*.md' ! -name 'tracker.md' | sort
}

collect_new_reports() {
    list_unreviewed > "$run_dir/unreviewed-after.txt"
    comm -13 "$run_dir/unreviewed-before.txt" "$run_dir/unreviewed-after.txt" > "$run_dir/new-reports.txt"
    comm -23 "$run_dir/unreviewed-before.txt" "$run_dir/unreviewed-after.txt" > "$run_dir/removed-reports.txt"
}

file_misplaced_reports() {
    while read -r written; do
        case "$(dirname "$written")" in
            "$unreviewed/ProgramAudits" | "$unreviewed/ResearchReports")
                continue
                ;;
        esac
        report_type="$(grep -m1 -i '^>[[:space:]]*Type:' "$written")"
        case "$report_type" in
            *[Rr]esearch*) destination="$unreviewed/ResearchReports/$(basename "$written")" ;;
            *[Aa]udit*) destination="$unreviewed/ProgramAudits/$(basename "$written")" ;;
            *) continue ;;
        esac
        if [ ! -e "$destination" ]; then
            mv "$written" "$destination"
            log "moved misplaced report $written to $destination"
        fi
    done < "$run_dir/new-reports.txt"
}

find_report_problems() {
    report_count="$(wc -l < "$run_dir/new-reports.txt" | tr -d ' ')"
    if [ "$report_count" -eq 0 ]; then
        echo "- No new report file was saved under $unreviewed."
        return
    fi
    if [ "$report_count" -gt 1 ]; then
        echo "- $report_count new report files were written, and the pipeline takes exactly one:"
        sed 's/^/  - /' "$run_dir/new-reports.txt"
        return
    fi
    written="$(cat "$run_dir/new-reports.txt")"
    case "$(dirname "$written")" in
        "$unreviewed/ProgramAudits" | "$unreviewed/ResearchReports") ;;
        *) echo "- The report $written is outside ProgramAudits/ and ResearchReports/, and its '> Type:' line does not say which it belongs in." ;;
    esac
    flat_report="$(sed 's/^[[:space:]]*>[[:space:]]*//' "$written" | tr '\n\t' '  ' | tr -s ' ')"
    if ! printf '%s' "$flat_report" | grep -qF -- "$flat_subject"; then
        echo "- The report $written does not quote the owner's subject verbatim in its Subject section."
    fi
    if ! grep -q '^## Subject Ledger' "$written"; then
        echo "- The report $written has no '## Subject Ledger' section."
    fi
    if ! grep -q '^## Claims' "$written"; then
        echo "- The report $written has no '## Claims' section listing each claim on its own line with its file:line."
    fi
    "$suite_root/bin/tree-eval" claims "$written" --root "$(pwd -P)" --root "$suite_root"
}

outside_writes_since() {
    find .claude "$(dirname "$analyst_profile")" -type f -newer "$1" \
        ! -path "$unreviewed/*" ! -path '*/evals/ledger.jsonl' ! -path '*/evals/fingerprints/*' ! -path '*/session-data/*' ! -path '*/delegation.tsv' 2>/dev/null
}

log "subject: $subject"
log "tier: ${tier:-none (the [pipeline] settings)}"
log "commit: $(git rev-parse --short HEAD)"
log "logs: $run_dir"

set_analyst_command

pipeline_folders=(":(exclude)$analysis" ":(exclude)$proposals")

git status --porcelain -- . "${pipeline_folders[@]}" > "$run_dir/git-before.txt"
list_unreviewed > "$run_dir/unreviewed-before.txt"
touch "$run_dir/analysis.marker"

if [ ! -f "$analyst_profile" ]; then
    log "no project profile at $analyst_profile - run /codebox:init, or set analyst_profile in $config"
    fail "analyze"
fi

analyze_prompt="$run_dir/analyze-prompt.md"
flat_subject="$(printf '%s' "$subject" | tr '\n\t' '  ' | tr -s ' ' | sed 's/^ //; s/ $//')"
correction_limit=2
correction_round=0

build_prompt "$suite_root/analyst/analyze.toml" "$analyze_prompt"

keep_awake
log "stage 1/3: analysis agent $analyst on ${analyst_model:-its default model}"
"${analyst_command[@]}" -p "$(cat "$analyze_prompt")" > "$run_dir/analyze.log" 2>&1 \
    || fail "analyze ($analyst exited $?, see analyze.log)"

while :; do
    collect_new_reports
    if [ -s "$run_dir/removed-reports.txt" ]; then
        log "reports that were in $unreviewed before the run are gone; nothing was reverted"
        cat "$run_dir/removed-reports.txt" >> "$summary"
        fail "analyze guard"
    fi
    file_misplaced_reports
    collect_new_reports
    find_report_problems > "$run_dir/problems.txt"
    if [ ! -s "$run_dir/problems.txt" ]; then
        break
    fi
    if [ "$correction_round" -ge "$correction_limit" ]; then
        log "the report still has problems after $correction_limit corrections:"
        cat "$run_dir/problems.txt" | tee -a "$summary"
        fail "analyze"
    fi

    correction_round=$((correction_round + 1))
    correct_prompt="$run_dir/correct-prompt-$correction_round.md"

    log "correction $correction_round/$correction_limit: asking $analyst to fix:"
    cat "$run_dir/problems.txt" | tee -a "$summary"
    build_prompt "$suite_root/analyst/correct.toml" "$correct_prompt"
    "${analyst_command[@]}" "${analyst_continue[@]}" -p "$(cat "$correct_prompt")" > "$run_dir/analyze-correction-$correction_round.log" 2>&1 \
        || fail "analyze correction ($analyst exited $?, see analyze-correction-$correction_round.log)"
done
models="$(models_run "$run_dir"/analyze*.log)"
if [ -n "$models" ] && [ "$models" != "$analyst_model" ]; then
    log "models run: $models ($analyst_model ran out of quota)"
fi
report="$(cat "$run_dir/new-reports.txt")"
log "report: $report"

git status --porcelain -- . "${pipeline_folders[@]}" > "$run_dir/git-after-analyze.txt"
outside_writes_since "$run_dir/analysis.marker" > "$run_dir/outside-writes.txt"
if ! cmp -s "$run_dir/git-before.txt" "$run_dir/git-after-analyze.txt" || [ -s "$run_dir/outside-writes.txt" ]; then
    log "the analysis agent wrote outside $unreviewed; nothing was reverted"
    diff "$run_dir/git-before.txt" "$run_dir/git-after-analyze.txt" >> "$summary"
    cat "$run_dir/outside-writes.txt" >> "$summary"
    fail "analyze guard"
fi

subfolder="$(basename "$(dirname "$report")")"
reviewed_report="$reviewed/$subfolder/$(basename "$report")"

log "stage 2/3: agy review on ${review_model:-$analyst_model}"
run_skill_on_agy review "$report" "$review_model" "$run_dir/review.log" \
    || fail "review (agy exited $?, see review.log)"

if [ ! -f "$reviewed_report" ]; then
    log "review did not write $reviewed_report"
    fail "review"
fi
if [ -f "$report" ]; then
    log "review left the original in place: $report"
fi
log "reviewed: $reviewed_report"
log "$(grep -m1 '^> Verdict:' "$reviewed_report")"

git status --porcelain -- . "${pipeline_folders[@]}" > "$run_dir/git-after-review.txt"
if ! cmp -s "$run_dir/git-before.txt" "$run_dir/git-after-review.txt"; then
    log "review changed tracked or untracked files in the repo; nothing was reverted"
    diff "$run_dir/git-before.txt" "$run_dir/git-after-review.txt" >> "$summary"
    fail "review guard"
fi

touch "$run_dir/proposal.marker"

log "stage 3/3: agy propose on ${propose_model:-$analyst_model}"
run_skill_on_agy proposal "$reviewed_report" "$propose_model" "$run_dir/propose.log" \
    || fail "propose (agy exited $?, see propose.log)"

git status --porcelain -- . "${pipeline_folders[@]}" > "$run_dir/git-after-propose.txt"
if ! cmp -s "$run_dir/git-before.txt" "$run_dir/git-after-propose.txt"; then
    log "propose changed tracked or untracked files in the repo; nothing was reverted"
    diff "$run_dir/git-before.txt" "$run_dir/git-after-propose.txt" >> "$summary"
    fail "propose guard"
fi

find "$proposals/Unimplemented" -type f -name '*.md' -newer "$run_dir/proposal.marker" > "$run_dir/new-proposals.txt"
if [ -s "$run_dir/new-proposals.txt" ]; then
    while read -r written; do
        log "proposal: $written"
    done < "$run_dir/new-proposals.txt"
else
    log "no proposal written; propose.log says why"
fi

log "done"
