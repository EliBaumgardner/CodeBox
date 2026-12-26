#!/usr/bin/env bash
set -uo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
gates_optional=1
. "$here/../lib/gates.sh"

mode="${1:-}"
subject=""
session="${2:-unknown}"
case "$mode" in
    --record|--repo-of)
        subject="${2:-}"
        session="${3:-unknown}"
        ;;
esac
session="${session//[^A-Za-z0-9_-]/_}"

session_root="${CODEBOX_SESSION_ROOT:-$root}"
session_root="$(cd "$session_root" 2>/dev/null && pwd -P)"
base="${TMPDIR:-/tmp}/claude-turnsnap-${session}"
repos_file="$base/.repos"

snapshot_of() {
    if [ "$1" = "$session_root" ]; then
        echo "$base"
    else
        echo "$base/repos/$(printf '%s' "$1" | tr -c 'A-Za-z0-9_-' '_')"
    fi
}

snap="$(snapshot_of "$root")"
stamp="$snap/.captured"

repo_of() {
    local dir probe
    dir=$(dirname "$1")
    while [ ! -d "$dir" ]; do
        dir=$(dirname "$dir")
    done
    probe=$(cd "$dir" && pwd -P)
    while :; do
        if [ -f "$probe/.claude/refactor.toml" ] || [ -f "$probe/.refactor.toml" ] || [ -e "$probe/.git" ]; then
            echo "$probe"
            return
        fi
        if [ "$probe" = "/" ]; then
            return
        fi
        probe=$(dirname "$probe")
    done
}

snapshot() {
    rm -rf "$snap"
    mkdir -p "$snap/$sources" || return 0
    if [ -d "$sources" ]; then
        find "$sources" -type f \( "${cxx_name_tests[@]}" \) -print0 \
            | while IFS= read -r -d '' f; do
                mkdir -p "$snap/$(dirname "$f")"
                cp "$f" "$snap/$f"
            done
    fi
    : > "$snap/.full"
    date +%s > "$stamp"
}

record() {
    local file repo rel target
    is_cxx_file "$1" || return 0
    file="$1"
    repo=$(repo_of "$file")
    [ -n "$repo" ] || return 0
    file="$(cd "$(dirname "$file")" 2>/dev/null && pwd -P)/$(basename "$file")"
    rel="${file#"$repo"/}"
    target=$(snapshot_of "$repo")
    if [ "$repo" = "$session_root" ] && [ -f "$target/.full" ]; then
        case "$rel" in
            "$sources"/*)
                grep -qxF "$rel" "$target/.written" 2>/dev/null || echo "$rel" >> "$target/.written"
                return 0
                ;;
        esac
    fi
    if [ -f "$target/.recorded" ] && grep -qxF "$rel" "$target/.recorded"; then
        return 0
    fi
    mkdir -p "$target"
    if [ -f "$file" ]; then
        mkdir -p "$target/$(dirname "$rel")"
        cp "$file" "$target/$rel"
    fi
    echo "$rel" >> "$target/.recorded"
    if [ ! -f "$target/.captured" ]; then
        date +%s > "$target/.captured"
    fi
    if [ ! -f "$repos_file" ] || ! grep -qxF "$repo" "$repos_file"; then
        echo "$repo" >> "$repos_file"
    fi
}

repos() {
    {
        echo "$session_root"
        if [ -f "$repos_file" ]; then
            cat "$repos_file"
        fi
    } | awk 'NF && !seen[$0]++'
}

changed_files() {
    if [ -f "$snap/.full" ]; then
        { diff -rq "$snap/$sources" "$sources" 2>/dev/null || true; } | awk -v SNAP="$snap/" '
            /^Files / { path = $4 }
            /^Only in / { dir = substr($3, 1, length($3) - 1); path = dir "/" $4 }
            path != "" {
                if (index(path, SNAP) == 1) { path = substr(path, length(SNAP) + 1) }
                print path
                path = ""
            }
        ' | while IFS= read -r changed; do
            if [ -d "$changed" ]; then
                find "$changed" -type f
            elif [ -d "$snap/$changed" ]; then
                find "$snap/$changed" -type f | sed "s#^$snap/##"
            else
                echo "$changed"
            fi
        done | if [ "${TURN_SCOPE_ALL:-0}" = 1 ]; then
            cat
        else
            grep -xF -f "$snap/.written" 2>/dev/null || true
        fi
    fi
    if [ -f "$snap/.recorded" ]; then
        cat "$snap/.recorded"
    fi
}

raw_diff() {
    if [ ! -f "$stamp" ]; then
        git rev-parse --is-inside-work-tree >/dev/null 2>&1 || return 0
        git diff HEAD -- "${gated_specs[@]}" 2>/dev/null
        git ls-files --others --exclude-standard -- "${gated_specs[@]}" 2>/dev/null \
            | sed 's/^/new untracked file: /'
        return
    fi
    { changed_files | grep -E "$cxx_suffix_pattern" || true; } | sort -u | while IFS= read -r f; do
        [ -n "$f" ] || continue
        old="$snap/$f"
        new="$f"
        [ -f "$old" ] || old=/dev/null
        [ -f "$new" ] || new=/dev/null
        [ "$old" = /dev/null ] && [ "$new" = /dev/null ] && continue
        { git --no-pager diff --no-index --no-color --unified="${unified:-3}" \
            --src-prefix="a/" --dst-prefix="b/" -- "$old" "$new" 2>/dev/null || true; } \
            | awk -v F="$f" '
                /^diff --git / { print "diff --git a/" F " b/" F; next }
                /^--- / { if ($2 == "/dev/null") { print } else { print "--- a/" F } ; next }
                /^\+\+\+ / { if ($2 == "/dev/null") { print } else { print "+++ b/" F } ; next }
                { print }
            '
    done
}

turn_diff() {
    repos | while IFS= read -r repo; do
        key="${repo##*/}"
        if [ "$repo" = "$session_root" ]; then
            raw_diff
        else
            (cd "$repo" && CLAUDE_PROJECT_DIR="$repo" CODEBOX_SESSION_ROOT="$session_root" "$here/turn-scope.sh" --diff "$session") \
                | sed -e "s#^+++ b/#+++ b/$key/#" -e "s#^--- a/#--- a/$key/#" -e "s#^new untracked file: #new untracked file: $key/#"
        fi
    done
}

case "$mode" in
    --snapshot)
        snapshot
        ;;
    --record)
        record "$subject"
        ;;
    --repos)
        repos
        ;;
    --repo-of)
        repo_of "$subject"
        ;;
    --captured)
        if [ -f "$stamp" ]; then
            echo yes
        else
            echo no
        fi
        ;;
    --taken)
        cat "$stamp" 2>/dev/null
        ;;
    --diff)
        raw_diff
        ;;
    --files)
        raw_diff | awk '
            /^\+\+\+ b\// { f = substr($0, 7); if (f != "/dev/null") { print f } }
            /^new untracked file: / { print substr($0, 20) }
        ' | sort -u
        ;;
    --added)
        unified=0 raw_diff | awk '
            /^\+\+\+ b\// { F = substr($0, 7); next }
            /^@@/ {
                if (F != "" && F != "/dev/null" && match($0, /\+[0-9]+(,[0-9]+)?/)) {
                    spec = substr($0, RSTART + 1, RLENGTH - 1)
                    n = split(spec, a, ",")
                    start = a[1] + 0
                    count = 1
                    if (n > 1) { count = a[2] + 0 }
                    for (i = 0; i < count; i++) { print F ":" (start + i) }
                }
            }
        '
        ;;
    --changed)
        unified=0 raw_diff | awk '
            /^\+\+\+ b\// { F = substr($0, 7); next }
            /^@@/ {
                if (F != "" && F != "/dev/null" && match($0, /\+[0-9]+(,[0-9]+)?/)) {
                    spec = substr($0, RSTART + 1, RLENGTH - 1)
                    n = split(spec, a, ",")
                    start = a[1] + 0
                    count = 1
                    if (n > 1) { count = a[2] + 0 }
                    if (count == 0) {
                        if (start > 0) { print F ":" start }
                        print F ":" (start + 1)
                    }
                    for (i = 0; i < count; i++) { print F ":" (start + i) }
                }
            }
        '
        ;;
    --stats)
        unified=0 turn_diff | awk -v SMALLFILES="$small_change_files" -v SMALLLINES="$small_change_lines" '
            /^\+\+\+ b\// { f = substr($0, 7); if (f != "/dev/null") { files[f] = 1 } ; next }
            /^--- a\// { f = substr($0, 7); files[f] = 1; next }
            /^(---|\+\+\+) \/dev\/null/ { next }
            /^new untracked file: / { files[substr($0, 20)] = 1; untracked++; next }
            /^\+/ { added++; next }
            /^-/ { removed++; next }
            END {
                count = 0
                for (f in files) { count++ }
                size = "large"
                if (count == 0) { size = "none" }
                else if (untracked == 0 && count <= SMALLFILES && added + removed <= SMALLLINES) { size = "small" }
                printf "{\"size\":\"%s\",\"files\":%d,\"added\":%d,\"removed\":%d,\"smallFiles\":%d,\"smallLines\":%d}\n", size, count, added, removed, SMALLFILES, SMALLLINES
            }
        '
        ;;
    *)
        echo "usage: turn-scope.sh --snapshot|--repos|--captured|--taken|--diff|--files|--added|--changed|--stats <session>"
        echo "       turn-scope.sh --record|--repo-of <file> <session>"
        ;;
esac
