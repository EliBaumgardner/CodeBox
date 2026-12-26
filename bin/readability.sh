#!/usr/bin/env bash
set -uo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
. "$here/../lib/gates.sh"

maxfunc="$max_function_lines"
minsplit="$min_extract_lines"
maxparams="$max_helper_parameters"

mode="turn"
target=""
session="unknown"
touched_lines_file=""

while [ "$#" -gt 0 ]; do
    case "$1" in
        --all)           mode="all"; shift ;;
        --file)          mode="file"; target="${2:-}"; shift 2 || break ;;
        --turn)          mode="turn"; session="${2:-unknown}"; shift 2 || break ;;
        --touched-lines) mode="touched-lines"; touched_lines_file="${2:-}"; shift 2 || break ;;
        --hook)          mode="${2:-}"; shift 2 || break ;;
        *)               shift ;;
    esac
done

payload=""
if [ "$mode" = "post-tool" ] || [ "$mode" = "stop" ]; then
    payload=$(cat)
    session=$(printf '%s' "$payload" | jq -r '.session_id // "unknown"' 2>/dev/null)
fi

if [ "$mode" = "stop" ]; then
    active=$(printf '%s' "$payload" | jq -r '.stop_hook_active // false' 2>/dev/null)
    if [ "$active" = "true" ]; then
        exit 0
    fi
    if ! stop_gates_wanted "$session"; then
        exit 0
    fi
fi

if [ "$mode" = "post-tool" ]; then
    target=$(printf '%s' "$payload" | jq -r '.tool_input.file_path // ""' 2>/dev/null)
    [ -n "$target" ] || exit 0
    target="${target#"$root"/}"
    in_gated_root "$target" || exit 0
fi

case "$mode" in
    all)
        files=$(cxx_find $gated_roots | sort)
        scope="all $gated_roots files"
        scoped=0
        ;;
    file)
        [ -f "$target" ] || exit 0
        files="$target"
        scope="$target"
        scoped=0
        ;;
    post-tool)
        [ -f "$target" ] || exit 0
        files="$target"
        scope="$target"
        scoped=1
        ;;
    touched-lines)
        if [ -n "$touched_lines_file" ] && [ -f "$touched_lines_file" ]; then
            files=$(cut -d: -f1 "$touched_lines_file" | sort -u)
        else
            files=""
        fi
        scope="touched lines from ${touched_lines_file}"
        scoped=1
        ;;
    *)
        files=$("$here/turn-scope.sh" --files "$session" 2>/dev/null)
        scope="files changed this turn"
        scoped=1
        ;;
esac

files=$(printf '%s\n' $files | grep -v '^$' | while IFS= read -r f; do [ -f "$f" ] && echo "$f"; done)

if [ -z "$files" ]; then
    if [ "$mode" = "post-tool" ] || [ "$mode" = "stop" ]; then
        exit 0
    fi
    echo "readability: no $gated_roots files in scope"
    exit 0
fi

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

if [ -n "$touched_lines_file" ] && [ -f "$touched_lines_file" ]; then
    captured="yes"
else
    captured=$("$here/turn-scope.sh" --captured "$session" 2>/dev/null)
fi

touched="$work/touched"
: > "$touched"
if [ "$scoped" -eq 1 ]; then
    if [ -n "$touched_lines_file" ] && [ -f "$touched_lines_file" ]; then
        cat "$touched_lines_file" > "$touched"
    else
        "$here/turn-scope.sh" --added "$session" 2>/dev/null > "$touched"
    fi
fi

changedmap="$work/changed"
: > "$changedmap"
relevance=0
if [ "$scoped" -eq 1 ] && [ "$captured" = "yes" ]; then
    relevance=1
    if [ -n "$touched_lines_file" ] && [ -f "$touched_lines_file" ]; then
        cat "$touched_lines_file" > "$changedmap"
    else
        "$here/turn-scope.sh" --changed "$session" 2>/dev/null > "$changedmap"
    fi
fi

functionscope="$touched"
filescope="$touched"
if [ "$relevance" -eq 1 ]; then
    functionscope="$changedmap"
    filescope="$work/filemap"
    cut -d: -f1 "$changedmap" | sort -u | while IFS= read -r changedfile; do
        [ -f "$changedfile" ] && awk -v F="$changedfile" '{ print F ":" NR }' "$changedfile"
    done > "$filescope"
fi

scan="$work/scan"
printf '%s\n' "$files" | xargs awk -v MINBLOCK="$minsplit" -f "$scanner" 2>/dev/null > "$scan"

findings=0
report=""

emit() {
    local rule="$1"
    local hits="$2"
    if [ -n "$hits" ]; then
        findings=$((findings + 1))
        report="${report}"$'\n'"[READABILITY] ${rule}"$'\n'"${hits}"$'\n'
    fi
}

long_hits=$(awk -F'\t' -v MAX="$maxfunc" -v MIN="$minsplit" -v SCOPED="$scoped" -v TOUCH="$functionscope" '
    BEGIN {
        if (SCOPED == 1) {
            while ((getline l < TOUCH) > 0) {
                split(l, p, ":")
                key = p[1]
                added[key ":" p[2]] = 1
            }
        }
    }
    $1 == "B" { bf[$2 "\t" $7] = bf[$2 "\t" $7] $3 ":" $4 ":" $5 ":" $6 " " ; next }
    $1 == "F" {
        len = $4 - $3 + 1
        if (len <= MAX) { next }
        if (SCOPED == 1) {
            hit = 0
            for (i = $3; i <= $4; i++) { if (($2 ":" i) in added) { hit = 1; break } }
            if (hit == 0) { next }
        }
        owner = $9
        if (owner != "") { owner = owner "::" }
        printf "  %s:%d  %s%s is %d lines (limit %d)\n", $2, $3, owner, $8, len, MAX
        cands = bf[$2 "\t" $8]
        if (cands == "") {
            printf "      no single block of %d+ lines to lift; the split has to be chosen by hand\n", MIN
            next
        }
        n = split(cands, c, " ")
        shown = 0
        for (i = 1; i <= n; i++) {
            if (c[i] == "") { continue }
            split(c[i], d, ":")
            printf "      refactor.encap %s:%s-%s <name>   (%s-block, %s lines)\n", \
                   $2, d[1], d[2], d[4], d[3]
            shown++
            if (shown >= 3) { break }
        }
    }
' "$scan")
emit "function longer than ${maxfunc} lines - lift a block of ${minsplit}+ lines into its own function" "$long_hits"

cppfiles=$(printf '%s\n' $files | implementing_files)
helper_hits=""
if [ -n "$cppfiles" ]; then
    helper_scope=()
    if [ "$scoped" -eq 1 ]; then
        helper_scope=(--touched "$touched")
    fi
    helper_hits=$(python3 "$here/helper-parameters.py" --max "$maxparams" ${helper_scope[@]+"${helper_scope[@]}"} $cppfiles 2>/dev/null)
fi
emit "helper with more than ${maxparams} parameters - it cannot be separated from its caller: split the caller into steps its own caller runs in turn, or gather the repeating parameters into a struct" "$helper_hits"

multi_hits=""
for f in $files; do
    file_implements "$f" || continue
    hdr=$(declaring_file_of "$f")
    if [ -z "$hdr" ]; then
        stem="${f##*/}"
        stem="${stem%.*}"
        best=""
        for candidate in "${f%/*}"/*; do
            [ -f "$candidate" ] && file_declares "$candidate" || continue
            cstem="${candidate##*/}"
            cstem="${cstem%.*}"
            case "$stem" in
                "$cstem"*)
                    if [ "${#cstem}" -gt "${#best}" ]; then
                        best="$cstem"
                        hdr="$candidate"
                    fi
                    ;;
            esac
        done
    fi
    if [ -z "$hdr" ]; then
        hdr="${f%.*}.h"
    fi
    owner="${hdr##*/}"
    owner="${owner%.*}"
    : > "$work/hdrclasses"
    if [ -f "$hdr" ]; then
        grep -oE '^[[:space:]]*(export[[:space:]]+)?(class|struct)[[:space:]]+[A-Za-z_][A-Za-z0-9_]*' "$hdr" 2>/dev/null \
            | awk '{ print $NF }' | sort -u > "$work/hdrclasses"
    fi
    extra=$(awk -F'\t' -v F="$f" -v OWNER="$owner" -v HC="$work/hdrclasses" -v SCOPED="$scoped" -v TOUCH="$touched" '
        BEGIN {
            while ((getline l < HC) > 0) { if (l != "") { declared[l] = 1 } }
            if (SCOPED == 1) { while ((getline l < TOUCH) > 0) { added[l] = 1 } }
        }
        $1 == "F" && $2 == F && $9 != "" && $11 == "qualified" {
            if (!($9 in first)) { first[$9] = $3; ord[++n] = $9 }
        }
        END {
            base = OWNER
            for (i = 1; i <= n; i++) {
                c = ord[i]
                if (c == base || (c in declared)) { continue }
                if (SCOPED == 1 && !((F ":" first[c]) in added)) { continue }
                printf "      %s (first defined at line %s)\n", c, first[c]
            }
        }
    ' "$scan")
    if [ -n "$extra" ]; then
        multi_hits="${multi_hits}  ${f} implements classes that are neither its own nor declared in its header:"$'\n'"${extra}"$'\n'
    fi
done
emit "several classes implemented in one file - give each class its own translation unit" "$multi_hits"

order_hits=""
for f in $files; do
    file_implements "$f" || continue
    hdr=$(declaring_file_of "$f")
    [ -n "$hdr" ] || continue
    cls="${f##*/}"
    cls="${cls%.*}"
    decl=$(awk -v C="$cls" '
        BEGIN { depth = 0; inclass = 0 }
        {
            line = $0
            sub(/\/\/.*$/, "", line)
            if (match(line, /^[[:space:]]*export[[:space:]]+/)) { line = sprintf("%*s", RLENGTH, "") substr(line, RLENGTH + 1) }
            if (inclass == 0 && line ~ ("^[[:space:]]*(class|struct)[[:space:]]+" C "([^A-Za-z0-9_]|$)") && line !~ /;[[:space:]]*$/) {
                inclass = 1
                section = "private"
                if (line ~ /^[[:space:]]*struct/) { section = "public" }
                next
            }
            if (inclass == 0) { next }
            if (line ~ /\}[[:space:]]*;/) { inclass = 0; next }
            if (line ~ /^[[:space:]]*(public|protected|private)[[:space:]]*:/) {
                section = line
                sub(/^[[:space:]]*/, "", section)
                sub(/[[:space:]]*:.*$/, "", section)
                next
            }
            if (line !~ /\(/) { next }
            if (line ~ /^[[:space:]]*(\/\/|#|template|friend|using|typedef)/) { next }
            sig = line
            sub(/\(.*$/, "", sig)
            sub(/[[:space:]]+$/, "", sig)
            if (match(sig, /[A-Za-z_~][A-Za-z0-9_]*$/)) {
                nm = substr(sig, RSTART, RLENGTH)
                if (nm == C || nm == "~" C) { next }
                if (!(nm in seen)) { seen[nm] = 1; print nm "\t" section }
            }
        }
    ' "$hdr")
    [ -n "$decl" ] || continue
    printf '%s\n' "$decl" > "$work/decl"
    defs=$(awk -F'\t' -v F="$f" -v C="$cls" '$1 == "F" && $2 == F && $9 == C { if (!($8 in s)) { s[$8] = 1; print $8 "\t" $3 } }' "$scan")
    [ -n "$defs" ] || continue
    inv=$(printf '%s' "$defs" | awk -F'\t' -v DECLFILE="$work/decl" -v F="$f" -v SCOPED="$scoped" -v TOUCH="$filescope" '
        BEGIN {
            i = 0
            while ((getline l < DECLFILE) > 0) {
                if (l == "") { continue }
                split(l, part, "\t")
                rank[part[1]] = ++i
                sect[part[1]] = part[2]
            }
            if (SCOPED == 1) { while ((getline l < TOUCH) > 0) { added[l] = 1 } }
        }
        { if ($1 in rank) { r[++k] = rank[$1]; nm[k] = $1; ln[k] = $2 } }
        END {
            bad = 0
            for (i = 1; i <= k; i++) {
                s = sect[nm[i]]
                if ((s in last) && r[i] < r[last[s]]) {
                    if (!(SCOPED == 1 && !((F ":" ln[i]) in added))) {
                        bad++
                        if (bad <= 3) { printf "      %s (line %s) is declared before %s in the %s section but defined after it\n", nm[i], ln[i], nm[last[s]], s }
                    }
                }
                last[s] = i
            }
            if (bad > 0) { printf "COUNT %d\n", bad }
        }
    ')
    cnt=$(printf '%s' "$inv" | awk '/^COUNT/ { print $2 }')
    if [ -n "$cnt" ] && [ "$cnt" -gt 0 ]; then
        detail=$(printf '%s' "$inv" | grep -v '^COUNT')
        order_hits="${order_hits}  ${f}: ${cnt} definition(s) out of header order"$'\n'"${detail}"$'\n'
    fi
done
emit "definition order does not follow the header's declaration order within each access section - run refactor.order on the file" "$order_hits"

group_all=$(printf '%s\n' "$files" | declaring_files | xargs awk -v RELEVANCE="$relevance" -v CHANGED="$changedmap" '
    function finish(msg, firstLine, lastLine,   tag, i) {
        if (msg == "") { return }
        tag = "R"
        if (RELEVANCE == 1) {
            tag = "O"
            for (i = firstLine; i <= lastLine; i++) {
                if ((FILENAME ":" i) in changed) { tag = "R"; break }
            }
        }
        print tag "|" msg
    }
    function kindOf(decl,   stripped) {
        stripped = decl
        gsub(/operator[^(A-Za-z0-9_ ]*/, "operator", stripped)
        while (match(stripped, /<[^<>]*>/)) {
            stripped = substr(stripped, 1, RSTART - 1) substr(stripped, RSTART + RLENGTH)
        }
        if (stripped !~ /\(/) { return "var" }
        if (stripped ~ /^[^(]*\{/) { return "var" }
        if (stripped ~ /=[[:space:]]*[^;]*\(/ && stripped !~ /^[[:space:]]*[A-Za-z_][A-Za-z0-9_:<>,&* ]*\(/) { return "var" }
        return "func"
    }
    BEGIN {
        if (RELEVANCE == 1) { while ((getline l < CHANGED) > 0) { changed[l] = 1 } }
    }
    FNR == 1 {
        depth = 0; sp = 0; bodydepth = -1; curclass = ""
        access = ""; last = ""; flips = 0; reported = 0; pending = ""
    }
    {
        line = $0
        sub(/\/\/.*$/, "", line)
        if (match(line, /^[[:space:]]*export[[:space:]]+/)) { line = sprintf("%*s", RLENGTH, "") substr(line, RLENGTH + 1) }

        tmp = line; opens  = gsub(/\{/, "", tmp)
        tmp = line; closes = gsub(/\}/, "", tmp)

        if (line ~ /^[[:space:]]*(class|struct)[[:space:]]+[A-Za-z_]/ && line !~ /;[[:space:]]*$/) {
            sp++
            stkcls[sp] = curclass; stkacc[sp] = access;  stklast[sp] = last
            stkflips[sp] = flips;  stkrep[sp] = reported
            stkdepth[sp] = depth;  stkbody[sp] = bodydepth
            clsStart[sp] = FNR;    clsMsg[sp] = ""

            c = line
            sub(/^[[:space:]]*(class|struct)[[:space:]]+/, "", c)
            if (match(c, /^[A-Za-z_][A-Za-z0-9_]*/)) { curclass = substr(c, RSTART, RLENGTH) }
            access = "private"
            if (line ~ /^[[:space:]]*struct/) { access = "public" }
            last = ""; flips = 0; reported = 0; pending = ""
            bodydepth = depth + 1
            depth += opens - closes
            next
        }

        if (curclass != "" && depth == bodydepth) {
            if (line ~ /^[[:space:]]*(public|protected|private)[[:space:]]*:/) {
                section = line
                sub(/^[[:space:]]*/, "", section)
                sub(/[[:space:]]*:.*$/, "", section)
                if (section != access) { access = section; last = ""; flips = 0 }
                pending = ""
            }
            else if (line ~ /^[[:space:]]*(using|typedef|friend|template|enum|#|\})/ || line ~ /^[[:space:]]*(struct|class)[[:space:]]+[A-Za-z_][A-Za-z0-9_]*[[:space:]]*;/) {
                pending = ""
            }
            else if (line !~ /^[[:space:]]*$/) {
                pending = pending " " line

                if (opens != closes) {
                    pending = ""
                }
                else if (line ~ /;[[:space:]]*$/) {
                    kind = kindOf(pending)
                    if (last != "" && kind != last) {
                        flips++
                        if (flips == 2 && reported == 0) {
                            reported = 1
                            clsMsg[sp] = sprintf("  %s:%d  %s interleaves member variables and member function declarations", FILENAME, FNR, curclass)
                        }
                    }
                    last = kind
                    pending = ""
                }
                else if (line ~ /\}[[:space:]]*$/) {
                    pending = ""
                }
            }
        }

        depth += opens - closes

        while (sp > 0 && depth <= stkdepth[sp]) {
            finish(clsMsg[sp], clsStart[sp], FNR)
            curclass = stkcls[sp]; access = stkacc[sp]; last = stklast[sp]
            flips = stkflips[sp]; reported = stkrep[sp]; bodydepth = stkbody[sp]
            pending = ""
            sp--
        }
    }
' 2>/dev/null)
group_hits=$(printf '%s\n' "$group_all" | sed -n 's/^R|//p')
unchanged="$(printf '%s\n' "$group_all" | sed -n 's/^O|//p')"
emit "member variables and member functions interleaved - group declarations by kind" "$group_hits"

section_all=$(printf '%s\n' "$files" | declaring_files | xargs awk -v RELEVANCE="$relevance" -v CHANGED="$changedmap" '
    function finish(msg, firstLine, lastLine,   tag, i) {
        if (msg == "") { return }
        tag = "R"
        if (RELEVANCE == 1) {
            tag = "O"
            for (i = firstLine; i <= lastLine; i++) {
                if ((FILENAME ":" i) in changed) { tag = "R"; break }
            }
        }
        print tag "|" msg
    }
    BEGIN {
        if (RELEVANCE == 1) { while ((getline l < CHANGED) > 0) { changed[l] = 1 } }
    }
    FNR == 1 {
        depth = 0; sp = 0; bodydepth = -1; curclass = ""
        delete seen; delete rep
    }
    {
        line = $0
        sub(/\/\/.*$/, "", line)
        if (match(line, /^[[:space:]]*export[[:space:]]+/)) { line = sprintf("%*s", RLENGTH, "") substr(line, RLENGTH + 1) }

        tmp = line; opens  = gsub(/\{/, "", tmp)
        tmp = line; closes = gsub(/\}/, "", tmp)

        if (line ~ /^[[:space:]]*(class|struct)[[:space:]]+[A-Za-z_]/ && line !~ /;[[:space:]]*$/) {
            sp++
            stkcls[sp] = curclass; stkdepth[sp] = depth; stkbody[sp] = bodydepth

            c = line
            sub(/^[[:space:]]*(class|struct)[[:space:]]+/, "", c)
            if (match(c, /^[A-Za-z_][A-Za-z0-9_]*/)) { curclass = substr(c, RSTART, RLENGTH) }

            delete seen[sp, "public"]
            delete seen[sp, "protected"]
            delete seen[sp, "private"]
            rep[sp] = 0
            clsStart[sp] = FNR; clsMsg[sp] = ""

            bodydepth = depth + 1
            depth += opens - closes
            next
        }

        if (curclass != "" && depth == bodydepth && line ~ /^[[:space:]]*(public|protected|private)[[:space:]]*:/) {
            section = line
            sub(/^[[:space:]]*/, "", section)
            sub(/[[:space:]]*:.*$/, "", section)

            if ((sp SUBSEP section) in seen) {
                if (rep[sp] == 0) {
                    rep[sp] = 1
                    clsMsg[sp] = sprintf("  %s:%d  %s reopens %s: - give the class one %s: section, not several", FILENAME, FNR, curclass, section, section)
                }
            }
            else {
                seen[sp, section] = 1
            }
        }

        depth += opens - closes

        while (sp > 0 && depth <= stkdepth[sp]) {
            finish(clsMsg[sp], clsStart[sp], FNR)
            curclass = stkcls[sp]; bodydepth = stkbody[sp]
            sp--
        }
    }
' 2>/dev/null)
section_hits=$(printf '%s\n' "$section_all" | sed -n 's/^R|//p')
unchanged="${unchanged}"$'\n'"$(printf '%s\n' "$section_all" | sed -n 's/^O|//p')"
unchanged=$(printf '%s\n' "$unchanged" | grep -v '^$' || true)
emit "a class opens the same access section more than once - keep one public and one private section" "$section_hits"

initializer_scope=()
if [ "$scoped" -eq 1 ]; then
    initializer_scope=(--touched "$filescope")
fi
initializer_hits=$(printf '%s\n' "$files" | xargs python3 "$here/initializer-lists.py" ${initializer_scope[@]+"${initializer_scope[@]}"} 2>/dev/null)
emit "initializer list not laid out one per line with its ( column aligned - initializer-lists.py --batch <file> | refactor.edit - lays it out" "$initializer_hits"

call_hits=$(printf '%s\n' "$files" | xargs python3 "$here/call-arguments.py" ${initializer_scope[@]+"${initializer_scope[@]}"} 2>/dev/null)
emit "a call works out a value in its own arguments - compute it first into a local named for what it is (style rule: a call takes values, not calculations)" "$call_hits"

if [ "$mode" = "stop" ] || [ "$mode" = "post-tool" ]; then
    if [ "$findings" -eq 0 ]; then
        if [ "$mode" = "stop" ] && [ -n "$unchanged" ]; then
            note="readability: findings in classes this turn did not change, so they are not part of this change and are left alone:"$'\n'"${unchanged}"
            jq -n --arg m "$note" '{systemMessage: $m}'
        fi
        exit 0
    fi
    if [ "$scoped" -eq 1 ] && [ "$captured" != "yes" ]; then
        if [ "$mode" = "post-tool" ]; then
            exit 0
        fi
        reason="readability: no turn snapshot for this session, so these ${findings} finding(s) cover the whole uncommitted working tree, not what you wrote this turn."$'\n'
        reason="${reason}Not blocking on them. Report them to the user as pre-existing and leave them alone unless you actually touched the code."$'\n'"${report}"
        jq -n --arg r "$reason" '{systemMessage: $r}'
        exit 0
    fi
    reason="readability: ${findings} issue(s) in ${scope}."$'\n'"${report}"
    reason="${reason}"$'\n'"Fix every finding above, including lines you did not write: each one is in a class or function this turn changed, so it is part of this change and is left readable with it. Use the command beside a finding where there is one. Regrouping keeps behaviour: where a member's construction relies on the order it is declared in, keep that order and say so."$'\n'
    if [ -n "$unchanged" ]; then
        reason="${reason}Not part of this change, in classes this turn did not change, left alone:"$'\n'"${unchanged}"$'\n'
    fi
    if [ "$mode" = "stop" ]; then
        jq -n --arg r "$reason" '{decision: "block", reason: $r}'
    else
        jq -n --arg r "$reason" '{hookSpecificOutput: {hookEventName: "PostToolUse", additionalContext: $r}}'
    fi
    exit 0
fi

echo "readability: checking ${scope}"
printf '%s\n' "$files" | sed 's/^/  /'
if [ "$findings" -eq 0 ]; then
    echo
    echo "readability: no issues in the machine-checked set"
else
    printf '%s\n' "$report"
fi
echo "readability: machine-checked - function length (>${maxfunc} lines) with ${minsplit}+ line extraction candidates, helpers created this turn with more than ${maxparams} parameters, multiple classes per .cpp, definition order vs header within each access section, member variables kept apart from member functions in headers, repeated access sections, constructor initializer list layout, arithmetic, casts and transforms in the arguments of a call standing as its own statement (statement grouping inside function bodies is the statement_grouping tree's, through unit-check.sh --grouping)"
echo "readability: NOT machine-checked - judge these yourself:"
echo "  Whether names carry the intent that comments are banned from carrying"
echo "  Whether a long function is long because it is doing two jobs, or because one job is genuinely long"
echo "  Whether an extraction candidate is a real concept or an arbitrary slice"
echo "  Whether a number in an initializer means something a name would say better, and whether an initializer nests transforms a local would untangle"

if [ "$findings" -eq 0 ]; then
    exit 0
fi
exit 1
