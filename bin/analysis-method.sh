#!/usr/bin/env bash
set -uo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
method="$(cd "$here/.." && pwd)/rules/analysis.md"

mode="${1:-}"
markerDir="${TMPDIR:-/tmp}"

if [ ! -f "$method" ]; then
    echo "analysis-method.sh: $method is missing" >&2
    exit 1
fi

if [ "$mode" = "--turn" ]; then
    turnKey="${2:-}"
    if [ -n "$turnKey" ]; then
        marker="$markerDir/codebox-analysis-${turnKey//[^A-Za-z0-9_-]/_}"
        if [ -f "$marker" ]; then
            echo "Analysis method as before (How to Analyse): verify every claim against the code as it is now, establish how it works before judging it, measure before a verdict on a design idea, one verdict per idea, the work of the change is never a reason, a list of a system's parts comes from one search that lists them all, each verdict, figure and list an earlier answer in this conversation gave is kept or the new answer says what changed it, and the reply's form follows the question."
            exit 0
        fi
        : > "$marker"
        echo "Analysis method (How to Analyse): read $method in full now, before any other tool call, and answer by it. It is given as a file because the text is too long for a hook's output to carry whole."
        exit 0
    fi
fi

cat "$method"
