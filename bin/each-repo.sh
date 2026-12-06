#!/usr/bin/env bash
set -uo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
usage="usage: each-repo.sh --turn|--file <gate script in bin/> [arguments...]"
scope="${1:?$usage}"
script="${2:?$usage}"
shift 2

session_root="${CODEBOX_SESSION_ROOT:-${CLAUDE_PROJECT_DIR:-$(git rev-parse --show-toplevel 2>/dev/null || pwd)}}"
session_root="$(cd "$session_root" && pwd -P)"
payload=""
session="${TREEJEV_SESSION:-${CLAUDE_CODE_SESSION_ID:-unknown}}"
repos=""
status=0

if [ ! -t 0 ]; then
    payload=$(cat)
fi

if [ -n "$payload" ]; then
    session=$(printf '%s' "$payload" | jq -r --arg fallback "$session" '.session_id // $fallback' 2>/dev/null || echo "$session")
fi

case "$scope" in
    --turn)
        repos=$(CLAUDE_PROJECT_DIR="$session_root" "$here/turn-scope.sh" --repos "$session")
        ;;
    --file)
        file=$(printf '%s' "$payload" | jq -r '.tool_input.file_path // .tool_input.notebook_path // ""' 2>/dev/null)
        [ -n "$file" ] || exit 0
        repos=$(CLAUDE_PROJECT_DIR="$session_root" "$here/turn-scope.sh" --repo-of "$file" "$session")
        ;;
    *)
        echo "$usage" >&2
        exit 2
        ;;
esac

[ -n "$repos" ] || exit 0

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

index=0
while IFS= read -r repo; do
    [ -n "$repo" ] || continue
    index=$((index + 1))
    printf '%s\n' "$repo" > "$work/$index.repo"
    (cd "$repo" && printf '%s' "$payload" | CLAUDE_PROJECT_DIR="$repo" CODEBOX_SESSION_ROOT="$session_root" "$here/$script" "$@") > "$work/$index.out" 2> "$work/$index.err"
    code=$?
    if [ "$code" -gt "$status" ]; then
        status=$code
    fi
done <<< "$repos"

if [ "$index" -eq 1 ]; then
    cat "$work/1.err" >&2
    cat "$work/1.out"
    exit "$status"
fi

for err in "$work"/*.err; do
    [ -s "$err" ] || continue
    repo=$(cat "${err%.err}.repo")
    printf '[%s]\n%s\n' "${repo##*/}" "$(cat "$err")" >&2
done

blocks=""
messages=""
text=""
for out in "$work"/*.out; do
    [ -s "$out" ] || continue
    repo=$(cat "${out%.out}.repo")
    label="[${repo##*/}]"
    if jq -e 'type == "object"' "$out" >/dev/null 2>&1; then
        reason=$(jq -r 'select(.decision == "block") | .reason' "$out")
        message=$(jq -r '.systemMessage // empty' "$out")
        if [ -n "$reason" ]; then
            blocks="${blocks}${label}"$'\n'"${reason}"$'\n\n'
        fi
        if [ -n "$message" ]; then
            messages="${messages}${label} ${message}"$'\n'
        fi
    else
        text="${text}${label}"$'\n'"$(cat "$out")"$'\n'
    fi
done

if [ -n "$blocks" ]; then
    jq -n --arg r "$blocks" '{decision: "block", reason: $r}'
elif [ -n "$messages" ]; then
    jq -n --arg m "$messages" '{systemMessage: $m}'
elif [ -n "$text" ]; then
    printf '%s' "$text"
fi

exit "$status"
