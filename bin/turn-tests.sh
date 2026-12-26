#!/usr/bin/env bash
set -uo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
gates_optional=1
. "$here/../lib/gates.sh"

session="${1:-${TREEJEV_SESSION:-unknown}}"
targets="$test_targets"
output=""
code=0

if [ -z "$("$here/turn-scope.sh" --files "$session" 2>/dev/null)" ]; then
    exit 0
fi

if [ ! -f "$build_dir/CTestTestfile.cmake" ]; then
    echo "tests: ${root##*/} has no CTest tests in $build_dir, so none were run"
    exit 0
fi

if [ -z "$targets" ]; then
    targets=$(cd "$build_dir" && ctest --show-only=json-v1 2>/dev/null | jq -r '[.tests[].command[0] // empty | sub(".*/"; "")] | unique | join(" ")')
fi

if [ -z "$targets" ]; then
    echo "tests: ${root##*/} lists no test executables in $build_dir, so none were run"
    exit 0
fi

output=$( { cmake --build "$build_dir" --target $targets && (cd "$build_dir" && ctest -j --output-on-failure); } 2>&1 )
code=$?

if [ "$code" -ne 0 ]; then
    printf '%s\n' "$output" | tail -40
    exit "$code"
fi

echo "tests: ${root##*/} built $targets and every test passed"
