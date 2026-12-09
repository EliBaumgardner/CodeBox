#!/usr/bin/env bash
set -uo pipefail

usage="usage: unit-check.sh <tree> <pattern | --grouping | --decompose | --tests | --homes> [paths... | file:first-last...] [--whole]"
tree="${1:?$usage}"
producer="${2:?$usage}"
shift 2
session="${TREEJEV_SESSION:-${CLAUDE_CODE_SESSION_ID:-none}}"

whole=no
paths=()
for word in "$@"; do
    if [ "$word" = "--whole" ]; then
        whole=yes
    else
        paths+=("$word")
    fi
done

scope=(--diff --session "$session")
if [ "$whole" = yes ]; then
    scope=()
fi

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

if [ "$producer" = "--grouping" ]; then
    command=(refactor.grouping ${paths[@]+"${paths[@]}"} ${scope[@]+"${scope[@]}"})
elif [ "$producer" = "--decompose" ]; then
    command=(refactor.decompose ${paths[@]+"${paths[@]}"} ${scope[@]+"${scope[@]}"})
elif [ "$producer" = "--tests" ]; then
    command=("$(dirname "${BASH_SOURCE[0]}")/test-units.py" ${paths[@]+"${paths[@]}"} ${scope[@]+"${scope[@]}"})
elif [ "$producer" = "--homes" ]; then
    command=("$(dirname "${BASH_SOURCE[0]}")/home-units.py" ${paths[@]+"${paths[@]}"} ${scope[@]+"${scope[@]}"})
else
    command=(refactor.units "$producer" ${paths[@]+"${paths[@]}"} ${scope[@]+"${scope[@]}"})
fi

if ! "${command[@]}" >"$work/units.json" 2>"$work/units.err"; then
    echo "unit-check $tree: ${command[0]} failed: $(tail -3 "$work/units.err")" >&2
    exit 1
fi

if [ "$(jq 'length' "$work/units.json")" = "0" ]; then
    if [ "$whole" = yes ]; then
        echo "unit-check $tree: nothing to judge in ${paths[*]:-the source tree}"
    fi
    exit 0
fi

if ! (cd "${CODEBOX_SESSION_ROOT:-.}" && treejev run "$tree" --units-file "$work/units.json") >"$work/report.txt" 2>"$work/run.err"; then
    echo "unit-check $tree: treejev run failed: $(tail -3 "$work/run.err")" >&2
    exit 1
fi

summary=$(head -1 "$work/report.txt")
sed 1d "$work/report.txt" >"$work/report.json"
flagged=$(jq -r '.flagged[] | "- \(.directive)"' "$work/report.json")
uncertain=$(jq -r '.uncertain[] | "- \(.id): the tree leaned to \(.action) at confidence \(.confidence); read the code and judge it yourself"' "$work/report.json")
rejected=$(jq -r '.rejected[] | "- \(.id): \(.reason)"' "$work/report.json")

if [ "$whole" = yes ]; then
    echo "$summary"
    if [ -n "$flagged" ]; then
        echo "Flagged:"
        echo "$flagged"
    fi
    if [ -n "$uncertain" ]; then
        echo "Uncertain:"
        echo "$uncertain"
    fi
    if [ -n "$rejected" ]; then
        echo "Rejected units:"
        echo "$rejected"
    fi
    exit 0
fi

if [ -z "$flagged" ] && [ -z "$uncertain" ]; then
    message="$summary"
    if [ -n "$rejected" ]; then
        message="$summary"$'\n'"Rejected units:"$'\n'"$rejected"
    fi
    jq -n --arg message "$message" '{systemMessage: $message}'
    exit 0
fi

{
    echo "$summary"
    if [ -n "$flagged" ]; then
        echo "Flagged:"
        echo "$flagged"
    fi
    if [ -n "$uncertain" ]; then
        echo "Uncertain:"
        echo "$uncertain"
    fi
    echo "Do what this asks, or say in one line where this turn already did it."
} >&2
exit 2
