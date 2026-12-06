#!/usr/bin/env bash
set -uo pipefail

transcript=$(jq -r '.transcript_path // ""')
if [ ! -f "$transcript" ]; then
    exit 0
fi

jq -s -c '
    def short: if . >= 1000000 then "\((. / 100000 | floor) / 10)M"
               elif . >= 1000 then "\((. / 100 | floor) / 10)k"
               else tostring end;

    [.[] | select(.type == "user" or .type == "assistant")] as $entries
    | ([$entries | to_entries[]
        | select(.value.type == "user" and (.value.isMeta | not)
                 and ([.value.message.content | arrays | .[] | select(.type == "tool_result")] | length) == 0)
        | .key] | last // 0) as $prompt
    | reduce ($entries[$prompt:][] | select(.type == "assistant" and .message.usage != null)) as $m
        ({}; .[$m.message.id] = $m.message.usage)
    | [.[]] as $calls
    | if ($calls | length) == 0 then empty else
        ($calls | map(.output_tokens // 0) | add) as $output
        | ($calls | map(.output_tokens_details.thinking_tokens // 0) | add) as $thinking
        | ($calls | map((.input_tokens // 0) + (.cache_creation_input_tokens // 0)) | add) as $fresh
        | ($calls | map(.cache_read_input_tokens // 0) | add) as $cached
        | ($calls | last | (.input_tokens // 0) + (.cache_creation_input_tokens // 0) + (.cache_read_input_tokens // 0)) as $context
        | {systemMessage: "Tokens this turn: \($output | short) output (\($thinking | short) thinking) · \($fresh | short) new input · \($cached | short) cache reads over \($calls | length) calls · context now \($context | short)"}
      end
' "$transcript"
