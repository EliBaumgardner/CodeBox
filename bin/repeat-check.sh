#!/usr/bin/env bash
set -uo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
. "$here/../lib/gates.sh"
CLAUDE_PROJECT_DIR="$root" PYTHONPATH="$plugin_root" exec python3 -m refactor.reporting.repeat_check "$@"
