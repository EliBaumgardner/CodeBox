#!/usr/bin/env bash
set -uo pipefail

limit="${CODEBOX_COMPACT_AT:-200000}"
typingDelay="${CODEBOX_COMPACT_DELAY:-3}"

pane="${TMUX_PANE:-}"
if [ -z "$pane" ] || ! command -v tmux >/dev/null 2>&1; then
    exit 0
fi

payload=$(cat)
transcript=$(printf '%s' "$payload" | jq -r '.transcript_path // ""')
continuing=$(printf '%s' "$payload" | jq -r 'if .stop_hook_active == true then "yes" else "no" end')

if [ "${TREEJEV_BLOCKS:-0}" -gt 0 ] && [ "$continuing" != "yes" ]; then
    exit 0
fi

if [ ! -f "$transcript" ]; then
    exit 0
fi

context=$(tail -n 400 "$transcript" \
  | jq -c 'select(.type == "assistant" and .message.usage != null and .message.model != "<synthetic>")
           | .message.usage
           | (.input_tokens // 0) + (.cache_creation_input_tokens // 0) + (.cache_read_input_tokens // 0)' 2>/dev/null \
  | tail -n 1)

if [ -z "$context" ] || [ "$context" -lt "$limit" ]; then
    exit 0
fi

marker="${TMPDIR:-/tmp}/codebox-compact-$(printf '%s' "$transcript" | shasum | cut -c1-16)"
if [ "$(cat "$marker" 2>/dev/null)" = "$context" ]; then
    exit 0
fi
printf '%s' "$context" > "$marker"

nohup bash -c 'sleep "$1"; tmux send-keys -t "$2" -l "/compact"; tmux send-keys -t "$2" Enter' compact "$typingDelay" "$pane" >/dev/null 2>&1 &

jq -n -c --argjson context "$context" --argjson limit "$limit" '{systemMessage: "Context is \(($context / 1000) | floor)k tokens, over \(($limit / 1000) | floor)k at the end of the response: typing /compact into this tmux pane."}'
