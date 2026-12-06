#!/usr/bin/env bash
set -uo pipefail

usage="usage: run-second-opinion.sh <report path from the project root>"
report="${1:-}"
if [ -z "$report" ]; then
    echo "$usage" >&2
    exit 2
fi

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
. "$here/../../lib/project.sh"
. "$here/../../lib/analyst.sh"
. "$here/../../lib/agy-stage.sh"
. "$here/../../lib/keep-awake.sh"

if [ ! -f "$report" ]; then
    echo "no report at $report" >&2
    exit 2
fi

log() {
    printf '%s  %s\n' "$(date '+%H:%M:%S')" "$*"
}
fail() {
    log "FAILED at stage: $1"
    exit 1
}

set_analyst_command
subfolder="$(basename "$(dirname "$report")")"
reviewed=".claude/context/Analysis/Reviewed/$subfolder/$(basename "$report")"
log_file="$(mktemp "${TMPDIR:-/tmp}/second-opinion.XXXXXX")"

keep_awake
log "second opinion on $report, a fresh agy run on ${review_model:-$analyst_model}; log $log_file"
run_skill_on_agy review "$report
In the reviewed file's header, after \"by\", write \"in a fresh context (second opinion)\". Verify every claim yourself at HEAD: do not give a claim the benefit of the doubt because the report sounds confident, and do not refute one without opening the code it cites. Do not edit anything outside .claude/context/Analysis/. When you finish, reply with the review skill's section 6 report back." "$review_model" "$log_file" \
    || fail "review (agy exited $?, see $log_file)"
if [ ! -f "$reviewed" ]; then
    log "the review did not write $reviewed"
    fail "review"
fi
log "reviewed: $reviewed"
log "$(grep -m1 '^> Verdict:' "$reviewed")"
log "done"
