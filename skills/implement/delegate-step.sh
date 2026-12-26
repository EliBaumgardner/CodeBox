#!/usr/bin/env bash
set -uo pipefail

usage() {
    echo "usage: delegate-step.sh [--tier <name>] <brief.md>" >&2
    echo "       delegate-step.sh --verdict <run-id> <accepted|revised|rejected> [note] [cause]" >&2
    echo "       delegate-step.sh --restore <run-id>" >&2
    echo "       delegate-step.sh --decline <plan>#<step> <reason>" >&2
    echo "       delegate-step.sh --leads <run-id>" >&2
    exit 2
}

if [ "${1:-}" = "--tier" ]; then
    if [ -z "${2:-}" ]; then
        usage
    fi
    export CODEBOX_TIER="$2"
    shift 2
fi

[ $# -ge 1 ] || usage

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
. "$here/../../lib/project.sh"
gates_optional=1
. "$here/../../lib/gates.sh"
. "$here/../../lib/keep-awake.sh"

tests_dir="Tests"
guarded=("$sources" "$tests_dir" "CMakeLists.txt")
runs_root="${TMPDIR:-/tmp}/codebox-delegate"
correction_limit=2

log_row() {
    mkdir -p "$(dirname "$delegation_log")"
    if [ ! -f "$delegation_log" ]; then
        printf 'date\tkind\trun\tsession\tstarted\tstep\twriter\tmodel\tbrief\trounds\tresult\tfiles\tadded\tremoved\tnote\n' > "$delegation_log"
    fi
    printf '%s\n' "$1" >> "$delegation_log"
}

review_leads() {
    local run_dir="$1" diff ranges files rangefile constants functions
    diff=$(git diff --no-index -U0 -- "$run_dir/before/$sources" "$sources" 2>/dev/null)
    if [ -z "$diff" ]; then
        return 0
    fi
    constants=$(printf '%s\n' "$diff" | awk '
        /^\+\+\+ / { file = $2; sub(/^b\//, "", file); next }
        /^@@/      { match($0, /\+[0-9]+/); line = substr($0, RSTART + 1, RLENGTH - 1) + 0; next }
        /^\+/      { text = substr($0, 2); if (text ~ /(constexpr|static[ \t]+const|#define)/) { sub(/^[ \t]+/, "", text); print "  constant: " file ":" line "  " text } line++ }')
    ranges=$(printf '%s\n' "$diff" | awk '
        /^\+\+\+ / { file = $2; sub(/^b\//, "", file); next }
        /^@@/      {
            if (file == "/dev/null") { next }
            match($0, /\+[0-9]+(,[0-9]+)?/)
            split(substr($0, RSTART + 1, RLENGTH - 1), part, ",")
            first = part[1] + 0
            count = 1
            if (part[2] != "") { count = part[2] + 0 }
            last = first + count - 1
            if (count == 0) { last = first }
            print file "\t" first "\t" last
        }')
    files=$(printf '%s\n' "$ranges" | cut -f1 | sort -u | grep -E "$cxx_suffix_pattern")
    functions=""
    if [ -n "$files" ]; then
        rangefile=$(mktemp)
        printf '%s\n' "$ranges" > "$rangefile"
        functions=$(printf '%s\n' "$files" \
          | xargs awk -v MINBLOCK=999999 -f "$scanner" 2>/dev/null \
          | awk -F'\t' '
                FNR == NR { n++; file[n] = $1; lo[n] = $2; hi[n] = $3; next }
                $1 == "F" {
                    for (i = 1; i <= n; i++) {
                        if (file[i] == $2 && lo[i] <= $4 && hi[i] >= $3) {
                            owner = $9
                            if (owner != "") { owner = owner "::" }
                            printf "%s\t%s\t%s%s\t%s\n", $2, $3, owner, $8, $8
                            break
                        }
                    }
                }' "$rangefile" - \
          | sort -u \
          | while IFS=$'\t' read -r file start qualified name; do
                if ! grep -qw -- "$name" "$run_dir/prompt.md"; then
                    echo "  function the brief does not name: $file:$start  $qualified"
                fi
            done)
        rm -f "$rangefile"
    fi
    if [ -z "$constants$functions" ]; then
        echo "review leads: none"
        return 0
    fi
    echo "review leads - read these first:"
    if [ -n "$constants" ]; then
        printf '%s\n' "$constants"
    fi
    if [ -n "$functions" ]; then
        printf '%s\n' "$functions"
    fi
}

restore() {
    local from="$1/before"
    for folder in "$sources" "$tests_dir"; do
        if [ -d "$from/$folder" ]; then
            rm -rf "$folder"
            cp -R "$from/$folder" "$folder"
        fi
    done
    if [ -f "$from/CMakeLists.txt" ]; then
        cp "$from/CMakeLists.txt" CMakeLists.txt
    fi
}

case "$1" in
    --verdict)
        [ $# -ge 3 ] || usage
        case "$3" in
            accepted|revised|rejected) ;;
            *) usage ;;
        esac
        log_row "$(printf '%s\tverdict\t%s\t%s\t\t\t\t\t\t\t%s\t\t\t\t%s' "$(date '+%Y-%m-%d %H:%M:%S')" "$2" "${CLAUDE_CODE_SESSION_ID:-}" "$3" "${4:-}")"
        echo "delegate: recorded $3 for $2 in $delegation_log"
        run_model=$(awk -F'\t' -v run="$2" '$2 == "run" && $3 == run { model = $8 } END { print model }' "$delegation_log")
        subject="builder:${run_model:-unknown}"
        ledger_args=(ledger add --kind step --subject "$subject" --label "$3" --unit "$2" --source verdict --note "${4:-}")
        if [ -n "${5:-}" ]; then
            ledger_args+=(--cause "$5")
        fi
        "$plugin_root/bin/tree-eval" "${ledger_args[@]}" >/dev/null || echo "delegate: the eval ledger did not take the verdict" >&2
        if [ "$3" != rejected ] && [ -d "$runs_root/$2/before/$sources" ]; then
            "$plugin_root/bin/tree-eval" ledger fingerprint --key "run-$2" --subject "$subject" --before "$runs_root/$2/before" --sources "$sources"
        fi
        exit 0
        ;;
    --decline)
        if [ $# -lt 3 ] || [ -z "$3" ]; then
            usage
        fi
        log_row "$(printf '%s\tdeclined\t\t%s\t\t%s\t\t\t\t\t\t\t\t\t%s' "$(date '+%Y-%m-%d %H:%M:%S')" "${CLAUDE_CODE_SESSION_ID:-}" "$2" "$3")"
        echo "delegate: recorded that $2 is built by you, not delegated, in $delegation_log"
        exit 0
        ;;
    --leads)
        [ $# -ge 2 ] || usage
        run_dir="$runs_root/$2"
        if [ ! -d "$run_dir/before" ]; then
            echo "delegate: no snapshot for run $2 under $runs_root" >&2
            exit 1
        fi
        review_leads "$run_dir"
        exit 0
        ;;
    --restore)
        [ $# -ge 2 ] || usage
        run_dir="$runs_root/$2"
        if [ ! -d "$run_dir/before" ]; then
            echo "delegate: no snapshot for run $2 under $runs_root" >&2
            exit 1
        fi
        restore "$run_dir"
        echo "delegate: restored ${guarded[*]} to their state before run $2"
        exit 0
        ;;
esac

brief="$1"
if [ ! -f "$brief" ]; then
    echo "delegate: no brief at $brief" >&2
    exit 2
fi

lock_dir="$runs_root/locks/$(printf '%s' "$root" | shasum | cut -c1-16)"
mkdir -p "$runs_root/locks"
if ! mkdir "$lock_dir" 2>/dev/null; then
    holder=$(cat "$lock_dir/owner" 2>/dev/null)
    holder_pid="${holder%% *}"
    if [ -n "$holder_pid" ] && kill -0 "$holder_pid" 2>/dev/null; then
        echo "delegate: run ${holder#* } (pid $holder_pid) is already writing into $root; a run snapshots, guards and restores all of ${guarded[*]}, so a second one would be blamed for its changes and wiped by its restore - start this one after it ends" >&2
        exit 4
    fi
    rm -rf "$lock_dir"
    mkdir "$lock_dir"
fi
printf '%s %s\n' "$$" "pending" > "$lock_dir/owner"
trap 'rm -rf "$lock_dir"' EXIT

step=$(sed -n 's/^Step:[[:space:]]*//p' "$brief" | head -1 | tr -d '\r')

case "$implement_writer" in
    agy)
        writer_model="${implement_writer_model:-gemini-4-hydrogen-high}"
        writer_command=("$plugin_root/bin/agy-run" "$writer_model" "$agy_fallback_model" --dangerously-skip-permissions --disable-slash-commands --print-timeout 0)
        if [ -n "$agy_effort" ]; then
            writer_command+=(--effort "$agy_effort")
        fi
        writer_continue=(--continue)
        ;;
    gemini)
        writer_model="$implement_writer_model"
        writer_command=(gemini --approval-mode yolo)
        writer_continue=(--resume latest)
        if [ -n "$writer_model" ]; then
            writer_command+=(-m "$writer_model")
        fi
        ;;
    claude)
        writer_model="$implement_writer_model"
        writer_command=(env -u CLAUDECODE claude --permission-mode auto)
        writer_continue=(--continue)
        if [ -n "$writer_model" ]; then
            writer_command+=(--model "$writer_model")
        fi
        ;;
    "")
        echo "delegate: delegation is off - set implement_writer under [pipeline] in $config" >&2
        exit 2
        ;;
    *)
        echo "delegate: unknown writer \"$implement_writer\" under [pipeline] in $config - use agy, gemini or claude" >&2
        exit 2
        ;;
esac

keep_awake
run_id="$(date '+%Y%m%d-%H%M%S')-$$"
printf '%s %s\n' "$$" "$run_id" > "$lock_dir/owner"
started="$(date '+%Y-%m-%d %H:%M:%S')"
run_dir="$runs_root/$run_id"
session="delegate-$run_id"
mkdir -p "$run_dir/before"
summary="$run_dir/summary.txt"

say() {
    printf '%s  %s\n' "$(date '+%H:%M:%S')" "$*" | tee -a "$summary"
}

for path in "${guarded[@]}"; do
    if [ -e "$path" ]; then
        cp -R "$path" "$run_dir/before/$path"
    fi
done

tests_hash() {
    if [ -d "$1" ]; then
        (cd "$1" && find . -type f -print0 | sort -z | xargs -0 shasum)
    fi
}

outside_status() {
    git status --porcelain -- . ":(exclude)$sources" ":(exclude)$tests_dir" ":(exclude)CMakeLists.txt" 2>/dev/null
}

tests_hash "$tests_dir" > "$run_dir/tests-before.txt"
outside_status > "$run_dir/outside-before.txt"
"$plugin_root/bin/turn-scope.sh" --snapshot "$session"

if [ -n "$test_targets" ]; then
    test_line="cmake --build $build_dir --target $test_targets && (cd $build_dir && ctest -j --output-on-failure)"
else
    test_line="(cd $build_dir && ctest -j --output-on-failure)"
fi

{
    printf '%s\n' "You are implementing one step of an approved plan in this repository. The brief below is the whole task."
    printf '%s\n' ""
    printf '%s\n' "Rules for this run:"
    printf '%s\n' "- Change only what the brief names. Never edit, add or delete anything under $tests_dir/: the tests are fixed, written by the reviewer, and a change there rejects the whole run and puts every file back."
    printf '%s\n' "- If a test looks wrong to you, do not work around it. Say so in your final report and stop."
    printf '%s\n' "- Edit C++ the way this repository's hooks tell you to (the refactor.* commands, refactor.edit --build for text edits). Build into $build_dir only, never a new build tree."
    printf '%s\n' "- Done means: cmake --build $build_dir --target $build_target succeeds, and $test_line passes."
    printf '%s\n' "- Do not commit, stash, reset or check anything out."
    printf '%s\n' "- End with a short report: each file changed, what the change does, and anything in the brief you did not do and why."
    printf '%s\n' ""
    if [ -f Documentation/HeaderOverviews.md ]; then
        cat Documentation/HeaderOverviews.md
        printf '\n'
    fi
    printf '%s\n' "## Brief"
    printf '%s\n' ""
    cat "$brief"
} > "$run_dir/prompt.md"

changed_files() {
    "$plugin_root/bin/turn-scope.sh" --files "$session" 2>/dev/null
    if ! cmp -s "$run_dir/before/CMakeLists.txt" CMakeLists.txt; then
        echo "CMakeLists.txt"
    fi
}

line_counts() {
    git diff --no-index --numstat "$run_dir/before/$sources" "$sources" 2>/dev/null \
        | awk '{ added += $1; removed += $2 } END { printf "%d\t%d", added, removed }'
}

run_gates() {
    local payload code=0 output
    unset TREEJEV_TURN_FILE
    payload=$(jq -nc --arg s "$session" '{session_id: $s, stop_hook_active: false}')
    : > "$run_dir/gates.txt"
    if ! output=$(cmake --build "$build_dir" --target "$build_target" 2>&1); then
        { echo "### Build failed"; printf '%s\n' "$output" | tail -40; } >> "$run_dir/gates.txt"
        return 1
    fi
    if ! output=$("$plugin_root/bin/turn-tests.sh" "$session" 2>&1); then
        { echo "### Tests failed"; printf '%s\n' "$output"; } >> "$run_dir/gates.txt"
        code=1
    fi
    for gate in design-rules readability; do
        output=$(printf '%s' "$payload" | "$plugin_root/bin/$gate.sh" --hook stop 2>/dev/null | jq -r '.reason // empty' 2>/dev/null)
        if [ -n "$output" ]; then
            { echo "### $gate"; printf '%s\n' "$output"; } >> "$run_dir/gates.txt"
            code=1
        fi
    done
    return "$code"
}

finish() {
    local result="$1" files counts models
    files=$(changed_files | grep -c .)
    models=$(models_run "$run_dir"/writer-*.log)
    counts=$(line_counts)
    log_row "$(printf '%s\trun\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t' "$(date '+%Y-%m-%d %H:%M:%S')" "$run_id" "${CLAUDE_CODE_SESSION_ID:-}" "$started" "$step" "$implement_writer" "${models:-$writer_model}" "$(basename "$brief")" "$round" "$result" "$files" "$counts")"
    say "result: $result"
    if [ -n "$models" ] && [ "$models" != "$writer_model" ]; then
        say "models run: $models ($writer_model ran out of quota; see the codebox-agy lines in the writer logs)"
    fi
    say "files changed: $files (added/removed lines: ${counts/$'\t'//})"
    changed_files | while IFS= read -r f; do "$plugin_root/bin/turn-scope.sh" --record "$f" "$session"; done
    changed_files | sed 's/^/  /' | tee -a "$summary"
    review_leads "$run_dir" | tee -a "$summary"
    say "writer report: $run_dir/writer-$round.log"
    say "run: $run_id (logs in $run_dir)"
    exit "$2"
}

say "brief: $brief"
say "writer: $implement_writer on $writer_model (tier: ${tier:-none, the [pipeline] settings})"
say "run: $run_id"

export CODEBOX_DELEGATE="$run_id"
export CODEBOX_EDIT_SCOPE="$run_dir/prompt.md"
export CODEBOX_EDIT_SOURCES="$sources"
export TURN_SCOPE_ALL=1
round=0
"${writer_command[@]}" -p "$(cat "$run_dir/prompt.md")" > "$run_dir/writer-0.log" 2>&1 \
    || say "writer exited $? (see writer-0.log)"

while :; do
    tests_hash "$tests_dir" > "$run_dir/tests-after.txt"
    if ! cmp -s "$run_dir/tests-before.txt" "$run_dir/tests-after.txt"; then
        diff "$run_dir/tests-before.txt" "$run_dir/tests-after.txt" > "$run_dir/tests-touched.txt"
        restore "$run_dir"
        say "the writer changed $tests_dir/; every guarded file was put back (see tests-touched.txt)"
        finish "rejected-tests" 3
    fi

    outside_status > "$run_dir/outside-after.txt"
    if ! cmp -s "$run_dir/outside-before.txt" "$run_dir/outside-after.txt"; then
        diff "$run_dir/outside-before.txt" "$run_dir/outside-after.txt" | tee -a "$summary"
        say "the writer changed files outside ${guarded[*]}; nothing outside them was reverted"
        finish "outside-writes" 4
    fi

    if ! scope=$(python3 "$plugin_root/bin/delegate_scope.py" "$CODEBOX_EDIT_SCOPE" "$sources" --before "$run_dir/before" 2>&1); then
        say "$scope"
        say "Scope check failed. Review the diff against $run_dir/before. No files were reverted."
        finish "scope-failed" 6
    fi

    exhausted=$(grep -m1 '^codebox-agy: agy is out of quota on every model' "$run_dir/writer-$round.log")
    if [ -n "$exhausted" ]; then
        say "${exhausted#codebox-agy: }"
        say "build this step yourself now from the brief and review what the writer left, if anything; do not wait for the reset or ask"
        if [ -s "$run_dir/gates.txt" ]; then
            cat "$run_dir/gates.txt" | tee -a "$summary"
        fi
        finish "quota" 7
    fi

    if [ -z "$(changed_files)" ]; then
        finish "no-change" 5
    fi

    if run_gates; then
        finish "passed" 0
    fi

    if [ "$round" -ge "$correction_limit" ]; then
        cat "$run_dir/gates.txt" | tee -a "$summary"
        finish "gates-failed" 1
    fi

    round=$((round + 1))
    say "correction $round/$correction_limit: sending the gate output back to $implement_writer"
    {
        printf '%s\n' "The gates failed on your change. Fix the code you wrote so they pass, under the same rules as before: never touch $tests_dir/, change only what the brief names, and end with the same short report."
        printf '%s\n' ""
        cat "$run_dir/gates.txt"
    } > "$run_dir/correct-$round.md"
    "${writer_command[@]}" "${writer_continue[@]}" -p "$(cat "$run_dir/correct-$round.md")" > "$run_dir/writer-$round.log" 2>&1 \
        || say "writer exited $? (see writer-$round.log)"
done
