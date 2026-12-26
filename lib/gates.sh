root="${CODEBOX_PROJECT_DIR:-${CLAUDE_PROJECT_DIR:-$(git rev-parse --show-toplevel 2>/dev/null || pwd)}}"
cd "$root" 2>/dev/null || exit 0
root="$(pwd -P)"

plugin_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
scanner="$plugin_root/refactor/cxx-scan.awk"

gates="off"
sources="Source"
gated_roots="Source"
build_target=""
build_dir="cmake-build-debug"
test_targets=""
rules_file=""
procedure_file=""
project_rules="### Project Design Rules"
rules_delivery="session"
core_purpose_api=""
kept_small_classes=""
pointer_level="owning"
disabled_rules=""
project_unchecked=""
layer_check="no"
project_checks=""
deep_trigger="-deep"
context_files="6"
max_function_lines="80"
min_extract_lines="30"
max_helper_parameters="4"
decompose_lines="40"
small_change_files="3"
small_change_lines="40"
header_suffixes=".h"
module_suffixes=".cppm"
source_suffixes=".cpp"

eval "$(PYTHONPATH="$plugin_root" python3 - <<'PY' 2>/dev/null
import os
import shlex
from refactor.workspace import CONFIG, CONFIG_NAMES, DEFAULT_WORKSPACE, ROOT, load_config

gates = CONFIG.get("gates")
gates_root = ROOT
session_root = os.environ.get("CODEBOX_SESSION_ROOT", "")
if not isinstance(gates, dict) and session_root:
    for name in CONFIG_NAMES:
        if os.path.isfile(os.path.join(session_root, name)):
            gates = load_config(os.path.join(session_root, name)).get("gates")
            gates_root = session_root
            break
gates_state = "off"
deep = {}
readability = {}
change_size = {}
if isinstance(gates, dict):
    gates_state = "on"
    deep = gates.get("deep", {})
    readability = gates.get("readability", {})
    change_size = gates.get("change_size", {})
else:
    gates = {}
values = {
    "gates": gates_state,
    "gates_root": gates_root,
    "deep_trigger": deep.get("trigger", "-deep"),
    "context_files": str(deep.get("context_files", 6)),
    "max_function_lines": str(readability.get("max_function_lines", 80)),
    "min_extract_lines": str(readability.get("min_extract_lines", 30)),
    "max_helper_parameters": str(readability.get("max_helper_parameters", 4)),
    "decompose_lines": str(readability.get("decompose_lines", 40)),
    "small_change_files": str(change_size.get("small_files", 3)),
    "small_change_lines": str(change_size.get("small_lines", 40)),
    "header_suffixes": " ".join(DEFAULT_WORKSPACE.suffixes("headers")),
    "module_suffixes": " ".join(DEFAULT_WORKSPACE.suffixes("modules")),
    "source_suffixes": " ".join(DEFAULT_WORKSPACE.suffixes("sources")),
    "sources": CONFIG["sources"],
    "gated_roots": " ".join(gates.get("roots", [CONFIG["sources"]])),
    "build_target": CONFIG["build_target"],
    "build_dir": CONFIG["build_dir"],
    "test_targets": " ".join(target for targets in CONFIG["test_targets"].values() for target in targets),
    "project_rules": gates.get("project_rules", "### Project Design Rules"),
    "procedure_file": gates.get("procedure_file", ""),
    "rules_delivery": gates.get("rules_delivery", "session"),
    "core_purpose_api": "\n".join(gates.get("core_purpose_api", [])),
    "kept_small_classes": "\n".join(gates.get("kept_small_classes", [])),
    "pointer_level": gates.get("pointer_level", "owning"),
    "disabled_rules": "\n".join(gates.get("disabled_rules", [])),
    "project_unchecked": "\n".join(gates.get("unchecked", [])),
    "layer_check": "yes" if gates.get("layer_check") else "no",
    "project_checks": "\n".join(
        "\x1f".join([check["rule"], check.get("label", check["rule"]), check.get("paths", ""),
                   str(int(check.get("in_functions", False))), check.get("skip_functions", ""),
                   check["pattern"]])
        for check in gates.get("checks", [])),
}
if "rules_file" in gates:
    values["rules_file"] = gates["rules_file"]
for name, value in values.items():
    print("%s=%s" % (name, shlex.quote(value)))
PY
)"

if [ "$gates" != "on" ] && [ "${gates_optional:-0}" != "1" ]; then
    echo "codebox: gates are off here - add a [gates] table to .claude/refactor.toml to turn them on" >&2
    exit 0
fi

if [ -z "$rules_file" ]; then
    for candidate in .claude/CLAUDE.md CLAUDE.md; do
        if [ -f "$candidate" ]; then
            rules_file="$candidate"
            break
        fi
    done
fi

turn_mode() {
    if [ -n "${TREEJEV_TURN_FILE:-}" ]; then
        jq -r '.values.mode // ""' "$TREEJEV_TURN_FILE" 2>/dev/null
    fi
}

has_suffix() {
    local candidate
    for candidate in $2; do
        case "$1" in
            *"$candidate") return 0 ;;
        esac
    done
    return 1
}

is_cxx_file() {
    has_suffix "$1" "$header_suffixes $module_suffixes $source_suffixes"
}

module_part() {
    awk '
        /^[ \t]*(export[ \t]+)?module[ \t]+[A-Za-z_][A-Za-z0-9_.]*[ \t]*(:[ \t]*[A-Za-z_][A-Za-z0-9_.]*)?[ \t]*;/ {
            if ($0 ~ /^[ \t]*export[ \t]/ || $0 ~ /:/) { print "interface" } else { print "implementation" }
            exit
        }
    ' "$1" 2>/dev/null
}

file_declares() {
    has_suffix "$1" "$header_suffixes" && return 0
    is_cxx_file "$1" || return 1
    case "$(module_part "$1")" in
        interface) return 0 ;;
        implementation) return 1 ;;
    esac
    has_suffix "$1" "$module_suffixes"
}

file_implements() {
    is_cxx_file "$1" && ! file_declares "$1"
}

declaring_files() {
    local candidate
    while IFS= read -r candidate; do
        [ -n "$candidate" ] && file_declares "$candidate" && printf '%s\n' "$candidate"
    done
    return 0
}

implementing_files() {
    local candidate
    while IFS= read -r candidate; do
        [ -n "$candidate" ] && file_implements "$candidate" && printf '%s\n' "$candidate"
    done
    return 0
}

file_beside() {
    local stem="${1%.*}" other
    for other in "$stem".*; do
        [ -f "$other" ] && [ "$other" != "$1" ] || continue
        if file_declares "$1"; then
            file_implements "$other" && printf '%s\n' "$other"
        else
            file_declares "$other" && printf '%s\n' "$other"
        fi
    done
    return 0
}

declaring_file_of() {
    file_beside "$1" | head -n 1
}

cxx_name_tests=()
for cxx_suffix in $header_suffixes $module_suffixes $source_suffixes; do
    [ "${#cxx_name_tests[@]}" -gt 0 ] && cxx_name_tests+=(-o)
    cxx_name_tests+=(-name "*$cxx_suffix")
done

cxx_find() {
    find "$@" -type f \( "${cxx_name_tests[@]}" \)
}

cxx_grep_includes=()
for cxx_suffix in $header_suffixes $module_suffixes $source_suffixes; do
    cxx_grep_includes+=(--include="*$cxx_suffix")
done

declaring_suffix_alternatives=$(printf '%s\n' $header_suffixes $module_suffixes | sed -e 's/[.+]/\\&/g' | paste -sd'|' -)

cxx_suffix_alternatives=$(printf '%s\n' $header_suffixes $module_suffixes $source_suffixes | sed -e 's/[.+]/\\&/g' | paste -sd'|' -)
cxx_suffix_pattern="($cxx_suffix_alternatives)\$"

in_gated_root() {
    local folder
    is_cxx_file "$1" || return 1
    for folder in $gated_roots; do
        case "$1" in
            "$folder"/*) return 0 ;;
        esac
    done
    return 1
}

gated_specs=()
for gated_folder in $gated_roots; do
    for cxx_suffix in $header_suffixes $module_suffixes $source_suffixes; do
        gated_specs+=("$gated_folder/*$cxx_suffix")
    done
done

stop_gates_wanted() {
    local turnmode
    turnmode=$(turn_mode)
    case "$turnmode" in
        skip|light|research)
            [ -n "$("$plugin_root/bin/turn-scope.sh" --files "$1" 2>/dev/null)" ]
            return
            ;;
    esac
    return 0
}
