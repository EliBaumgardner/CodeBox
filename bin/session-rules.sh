#!/usr/bin/env bash
set -uo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
. "$here/../lib/gates.sh"

mode="${1:-}"
markerDir="${TMPDIR:-/tmp}"
marker=""
guide="Documentation/HeaderOverviews.md"

if [ "$mode" = "--hook" ]; then
    sessionId=""
    if [ ! -t 0 ]; then
        sessionId=$(jq -r '.session_id // ""' 2>/dev/null)
    fi
    if [ -n "$sessionId" ]; then
        sessionKey="${sessionId//[^A-Za-z0-9_-]/_}"
        rm -f "$markerDir/claude-md-hook-${sessionKey}" "$markerDir/codebox-protocol-${sessionKey}" \
              "$markerDir/codebox-rules-${sessionKey}" "$markerDir/codebox-rules-${sessionKey}"-* \
              "$markerDir/codebox-analysis-${sessionKey}"
    fi
    if [ "$rules_delivery" = "turn" ]; then
        exit 0
    fi
fi

if [ "$mode" = "--turn" ]; then
    if [ "$rules_delivery" != "turn" ]; then
        exit 0
    fi
    turnKey="${2:-}"
    if [ -n "$turnKey" ]; then
        marker="$markerDir/codebox-rules-${turnKey//[^A-Za-z0-9_-]/_}"
        if [ -f "$marker" ] && [ ! "$guide" -nt "$marker" ]; then
            exit 0
        fi
    fi
fi

if [ "$mode" = "--hook" ] || [ "$mode" = "--turn" ]; then
    case "$rules_file" in
        CLAUDE.md|.claude/CLAUDE.md)
            rules_file=""
            ;;
    esac
fi

rules="$(cat "$plugin_root/rules/style.md")"
procedure="$(cat "$plugin_root/rules/systematic.md")"

if [ -n "$rules_file" ] && [ -f "$rules_file" ]; then
    project=$(HEADING="$project_rules" awk '
        BEGIN {
            heading = ENVIRON["HEADING"]
            level = heading
            sub(/[^#].*$/, "", level)
            level = length(level)
        }
        inside == 1 && /^#+[[:space:]]/ {
            mark = $0
            sub(/[^#].*$/, "", mark)
            if (length(mark) <= level) { exit }
        }
        inside == 0 && index($0, heading) == 1 { inside = 1 }
        inside == 1 { print }
    ' "$rules_file")
    if [ -n "$project" ]; then
        rules="${rules}"$'\n\n'"${project}"
    fi
fi

if [ -n "$procedure_file" ] && [ -f "$procedure_file" ]; then
    procedure="${procedure}"$'\n\n'"$(cat "$procedure_file")"
fi

if [ -f "$guide" ]; then
    procedure="$procedure"$'\n\n'"$(cat "$guide")"
fi

rules="## Rules"$'\n\n'"${rules}"$'\n\n'"## Procedure"$'\n\n'"${procedure}"

case "$mode" in
    --hook)
        jq -n --arg ctx "$rules" \
          '{hookSpecificOutput: {hookEventName: "SessionStart", additionalContext: $ctx}}'
        ;;
    --turn)
        if [ -n "$marker" ]; then
            printf '%s\n' "$rules" > "$marker"
            echo "Design rules: read $marker in full now, before any other tool call. It holds the Key Design Rules and this project's own design rules, then the procedure for working with them (How to Systematically Solve Problems and the project's procedure), which every line of code and every recommendation in this session is held to. They are given as a file because the text is too long for a hook's output to carry whole."
        else
            printf '%s\n' "$rules"
        fi
        ;;
    *)
        printf '%s\n' "$rules"
        ;;
esac
