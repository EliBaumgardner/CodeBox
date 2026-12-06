#!/usr/bin/env bash
set -uo pipefail

[ -n "${CODEBOX_DELEGATE:-}" ] || exit 0

payload=$(cat)
file=$(printf '%s' "$payload" | jq -r '.tool_input.file_path // ""' 2>/dev/null)
command=$(printf '%s' "$payload" | jq -r '.tool_input.command // ""' 2>/dev/null)
root=$(pwd -P)
writers='refactor\.(edit|rewrite|encap|decap|replace|constexpr|const_exper|order|tidy|undo)\b'

deny() {
    jq -nc --arg r "This is a delegated implementation run: the tests in $1/ are fixed and written by the reviewer. Change the code so they pass and never edit a test. If a test looks wrong, say so in your final report and stop." \
        '{hookSpecificOutput: {hookEventName: "PreToolUse", permissionDecision: "deny", permissionDecisionReason: $r}}'
    exit 0
}

[ $# -gt 0 ] || set -- Tests

for folder in "$@"; do
    case "$file" in
        "$folder"/*|"$root/$folder"/*) deny "$folder" ;;
    esac
    if printf '%s' "$command" | grep -qE "$writers" \
       && printf '%s' "$command" | grep -qE "(^|[[:space:]\"'=@/])$folder(/|[[:space:]\"']|$)"; then
        deny "$folder"
    fi
done
exit 0
