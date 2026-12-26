#!/usr/bin/env bash
set -uo pipefail

writers='refactor\.(edit|rewrite|encap|decap|replace|constexpr|const_exper|order|tidy|undo)\b'

[ $# -gt 0 ] || set -- Tests

if [ -z "${CODEBOX_DELEGATE:-}" ]; then
    project="${CLAUDE_PROJECT_DIR:-$(git rev-parse --show-toplevel 2>/dev/null || pwd)}"
    owner="${TMPDIR:-/tmp}/codebox-delegate/locks/$(printf '%s' "$project" | shasum | cut -c1-16)/owner"
    [ -f "$owner" ] || exit 0
    read -r holder_pid holder_run < "$owner" || exit 0
    [ -n "$holder_pid" ] && kill -0 "$holder_pid" 2>/dev/null || exit 0

    payload=$(cat)
    file=$(printf '%s' "$payload" | jq -r '.tool_input.file_path // ""' 2>/dev/null)
    command=$(printf '%s' "$payload" | jq -r '.tool_input.command // ""' 2>/dev/null)
    real=$(cd "$project" 2>/dev/null && pwd -P)
    sources="${CODEBOX_EDIT_SOURCES:-$(PYTHONPATH="$(dirname "$0")/.." python3 -c 'from refactor.workspace import DEFAULT_WORKSPACE; print(DEFAULT_WORKSPACE.sources)' 2>/dev/null || echo Source)}"

    wait_for_run() {
        jq -nc --arg r "Delegated run $holder_run is still writing into this working tree. It compares $sources/, $* and CMakeLists.txt before and after and takes every difference as its writer's: a change of yours there is put back, and one in a test folder rejects the whole run. Make this edit after the run ends (its background task notifies you). Files outside those folders, the scratchpad and other repositories are free meanwhile." \
            '{hookSpecificOutput: {hookEventName: "PreToolUse", permissionDecision: "deny", permissionDecisionReason: $r}}'
        exit 0
    }

    for folder in "$sources" "$@" CMakeLists.txt; do
        case "$file" in
            "$folder"|"$folder"/*|"$project/$folder"|"$project/$folder"/*|"$real/$folder"|"$real/$folder"/*) wait_for_run "$@" ;;
        esac
    done
    if printf '%s' "$command" | grep -qE "(^|[;&|(])[[:space:]]*$writers" \
       && ! printf '%s' "$command" | grep -qE -- '--(dry-run|check)([[:space:]]|$)'; then
        wait_for_run "$@"
    fi
    exit 0
fi

payload=$(cat)
file=$(printf '%s' "$payload" | jq -r '.tool_input.file_path // ""' 2>/dev/null)
command=$(printf '%s' "$payload" | jq -r '.tool_input.command // ""' 2>/dev/null)
root=$(pwd -P)

deny() {
    jq -nc --arg r "This is a delegated implementation run: the tests in $1/ are fixed and written by the reviewer. Change the code so they pass and never edit a test. If a test looks wrong, say so in your final report and stop." \
        '{hookSpecificOutput: {hookEventName: "PreToolUse", permissionDecision: "deny", permissionDecisionReason: $r}}'
    exit 0
}

for folder in "$@"; do
    case "$file" in
        "$folder"/*|"$root/$folder"/*) deny "$folder" ;;
    esac
    if printf '%s' "$command" | grep -qE "$writers" \
       && printf '%s' "$command" | grep -qE "(^|[[:space:]\"'=@/])$folder(/|[[:space:]\"']|$)"; then
        deny "$folder"
    fi
done
if [ -n "${CODEBOX_EDIT_SCOPE:-}" ] && [ -n "$file" ]; then
    sources="${CODEBOX_EDIT_SOURCES:-$(PYTHONPATH="$(dirname "$0")/.." python3 -c 'from refactor.workspace import DEFAULT_WORKSPACE; print(DEFAULT_WORKSPACE.sources)' 2>/dev/null || echo Source)}"
    if ! reason=$(python3 "$(dirname "$0")/delegate_scope.py" "$CODEBOX_EDIT_SCOPE" "$sources" --file "$file" 2>&1); then
        jq -nc --arg r "$reason. Stay within the approved file list. Report any unrelated failure to the reviewer." \
            '{hookSpecificOutput: {hookEventName: "PreToolUse", permissionDecision: "deny", permissionDecisionReason: $r}}'
    fi
fi
exit 0
