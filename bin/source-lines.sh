#!/usr/bin/env bash
set -uo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
. "$here/../lib/gates.sh"
dir="$root/$sources"

session=$(jq -r '.session_id // "unknown"' 2>/dev/null)
if ! stop_gates_wanted "$session"; then
    exit 0
fi

[ -d "$dir" ] || exit 0

files=$(find "$dir" -type f \( -name '*.cpp' -o -name '*.h' -o -name '*.py' \) | wc -l | tr -d ' ')
lines=$(find "$dir" -type f \( -name '*.cpp' -o -name '*.h' -o -name '*.py' \) -exec cat {} + | wc -l | tr -d ' ')

printf '{"systemMessage":"%s/: %s lines across %s files","suppressOutput":true}\n' "$sources" "$lines" "$files"
