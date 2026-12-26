#!/usr/bin/env bash
set -uo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
. "$here/../lib/gates.sh"

mode=""
case "${1:-}" in
    --state) mode="state" ;;
esac

scoped_diff() {
    local full
    full=$("$here/turn-scope.sh" --diff "${gitsession:-unknown}" 2>/dev/null)
    printf '%s\n' "$full" | head -1200
    if [ "$(printf '%s\n' "$full" | wc -l)" -gt 1200 ]; then
        printf '%s\n' "[diff truncated at 1200 lines]"
    fi
}

changed_ranges() {
    awk '
        /^\+\+\+ b\// { file = substr($0, 7); next }
        /^(\+\+\+|---)/ { next }
        /^@@ / {
            split($3, plus, ",")
            newline = substr(plus[1], 2) + 0
            next
        }
        /^\+/ { printf "%s\t%d\t%d\n", file, newline, newline; newline++; next }
        /^-/  { printf "%s\t%d\t%d\n", file, newline, newline; next }
        /^ /  { newline++ }
    '
}

declared_names() {
    awk -v src="$sources" -v PRESENT="$(cxx_find "$sources")" -v DECLARING="$(cxx_find "$sources" | declaring_files)" -v SUFFIXES="$declaring_suffix_alternatives" '
        BEGIN {
            n = split(DECLARING, listed, "\n"); for (i = 1; i <= n; i++) { declaring[listed[i]] = 1 }
            n = split(PRESENT, listed, "\n"); for (i = 1; i <= n; i++) { present[listed[i]] = 1 }
        }
        function declares(path) {
            if (path in present) { return (path in declaring) }
            return path ~ ("^" src "/.*(" SUFFIXES ")$")
        }
        /^\+\+\+ b\// { file = substr($0, 7); next }
        /^(\+\+\+|---)/ { next }
        /^[-+]/ && declares(file) {
            line = substr($0, 2)
            if (line ~ /^[ \t]*(\/\/|\/?\*)/ || line !~ /[;,{)(=][ \t]*$/) {
                next
            }
            owner = file
            sub(/^.*\//, "", owner)
            sub(/\.[^.]*$/, "", owner)
            while (gsub(/<[^<>]*>/, "", line)) { }
            while (match(line, /[A-Za-z_][A-Za-z0-9_]*[ \t]*\(/)) {
                name = substr(line, RSTART, RLENGTH)
                sub(/[ \t]*\($/, "", name)
                if (name !~ /^(if|for|while|switch|return|sizeof|static_cast|const_cast|reinterpret_cast|dynamic_cast|decltype|noexcept|alignas|operator)$/) {
                    printf "%s\t%s::%s\t%s\n", file, owner, name, name
                }
                line = substr(line, RSTART + RLENGTH)
            }
        }
    '
}

changed_functions() {
    local ranges files rangefile
    printf '%s\n' "$1" | declared_names
    ranges=$(printf '%s\n' "$1" | changed_ranges)
    files=$(printf '%s\n' "$ranges" | cut -f1 | sort -u | grep -E "^${sources}/.*${cxx_suffix_pattern}" | while IFS= read -r f; do
        if [ -f "$f" ]; then
            echo "$f"
        fi
    done)
    if [ -z "$files" ]; then
        return
    fi
    rangefile=$(mktemp) || return
    printf '%s\n' "$ranges" > "$rangefile"
    printf '%s\n' "$files" \
      | xargs awk -v MINBLOCK=999999 -f "$scanner" 2>/dev/null \
      | awk -F'\t' '
            FNR == NR { n++; file[n] = $1; lo[n] = $2; hi[n] = $3; next }
            $1 == "F" {
                for (i = 1; i <= n; i++) {
                    if (file[i] == $2 && lo[i] <= $4 && hi[i] >= $3) {
                        owner = $9
                        if (owner != "") { owner = owner "::" }
                        printf "%s\t%s%s\t%s\n", $2, owner, $8, $8
                        break
                    }
                }
            }' "$rangefile" - \
      | sort -u
    rm -f "$rangefile"
}

callers_of() {
    local functions="$1"
    printf '%s\n' "$functions" | while IFS=$'\t' read -r file qualified name; do
        if [ -z "$name" ] || [ "${#name}" -lt 4 ]; then
            continue
        fi
        stem="${file%.*}"
        header="$file"
        if file_implements "$file"; then
            header=$(declaring_file_of "$file")
        fi
        if [ -n "$header" ] && grep -qE "\b${name}[[:space:]]*\(.*\boverride\b" "$header" 2>/dev/null; then
            continue
        fi
        grep -rnE "${cxx_grep_includes[@]}" -e "\b${name}[[:space:]]*>?[[:space:]]*\(" "$sources" 2>/dev/null \
          | grep -vE -e "^${stem}\.[A-Za-z+]+:" \
          | grep -vE -e '^[^:]+:[0-9]+:[[:space:]]*(#include|//|/?\*)' -e "^[^:]+:[0-9]+:[A-Za-z_].*::${name}[[:space:]]*\(" -e '[[:space:]]override([[:space:];{]|$)' \
            -e "^[^:]+(${declaring_suffix_alternatives}):[0-9]+:[[:space:]]*[A-Za-z_][A-Za-z0-9_:<>, ]*[[:space:]&*]${name}[[:space:]]*\(" \
          | head -3 \
          | sed "s|^|${qualified} <- |"
    done | awk '!seen[$0]++' | head -10
}

change_state() {
    local diff functions callers
    diff=$(scoped_diff)
    if [ -z "$(printf '%s' "$diff" | tr -d '[:space:]')" ]; then
        return 1
    fi
    functions=$(changed_functions "$diff" | sort -u)
    callers=$(callers_of "$(printf '%s\n' "$diff" | declared_names | sort -u)")
    jq -n --arg diff "$diff" --arg functions "$(printf '%s\n' "$functions" | cut -f2 | awk '!seen[$0]++' | head -15)" --arg callers "$callers" \
      '{diff: $diff, changedFunctions: $functions, callers: (if $callers == "" then "none outside the changed files" else $callers end)}'
}

if [ "$mode" != "state" ]; then
    echo "usage: systematic-check.sh --state <session>" >&2
    exit 1
fi

gitsession="${2:-unknown}"
repos=$("$here/turn-scope.sh" --repos "$gitsession")

emptyState='{"diff":"","changedFunctions":"","callers":"none outside the changed files"}'

if [ -n "${CODEBOX_SESSION_ROOT:-}" ]; then
    change_state
    exit
fi

if [ "$(printf '%s\n' "$repos" | grep -c .)" -le 1 ]; then
    change_state || printf '%s\n' "$emptyState"
    exit 0
fi

merged=$(printf '%s\n' "$repos" | while IFS= read -r repo; do
    (cd "$repo" && CLAUDE_PROJECT_DIR="$repo" CODEBOX_SESSION_ROOT="$root" "$here/systematic-check.sh" --state "$gitsession") \
      | jq -c --arg repo "${repo##*/}" '{
            diff: ("[" + $repo + "]\n" + .diff),
            changedFunctions: (.changedFunctions | split("\n") | map(select(. != "") | "[" + $repo + "] " + .) | join("\n")),
            callers: ("[" + $repo + "] " + .callers)
        }'
done | jq -s 'select(length > 0) | {diff: (map(.diff) | join("\n")), changedFunctions: (map(.changedFunctions | select(. != "")) | join("\n")), callers: (map(.callers) | join("\n"))}')

if [ -z "$merged" ]; then
    printf '%s\n' "$emptyState"
    exit 0
fi

printf '%s\n' "$merged"
