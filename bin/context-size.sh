#!/usr/bin/env bash
set -uo pipefail

limit="${CODEBOX_CONTEXT_LIMIT:-150000}"
minimumPromptChars="${CODEBOX_CONTEXT_MIN_PROMPT:-60}"

payload=$(cat)
transcript=$(printf '%s' "$payload" | jq -r '.transcript_path // ""')
prompt=$(printf '%s' "$payload" | jq -r '.prompt // ""')

if [ ! -f "$transcript" ] || [ "${#prompt}" -lt "$minimumPromptChars" ]; then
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

jq -n -c --argjson context "$context" '{systemMessage: "Context is \(($context / 1000) | floor)k tokens and this prompt starts new work: /clear or /compact first makes every call after it cheaper."}'
