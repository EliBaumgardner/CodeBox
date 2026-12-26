#!/usr/bin/env bash
# Reports, at the start of a turn, the GitHub CI result of every push ci-push-facts.py recorded
# whose runs have finished since. A push whose runs all passed is marked passed and says nothing;
# one with a failed run is marked failed and printed once, so Claude fixes it before other work in
# that repository. Runs still going stay pending. Rows older than seven days are dropped unread.
set -u
log="${CODEBOX_PUSHES:-$HOME/.cache/codebox/pushes.tsv}"
[ -s "$log" ] || exit 0
command -v gh >/dev/null || exit 0
now=$(date +%s)
week=$((7 * 24 * 3600))
next="$log.next"
: > "$next"
failures=""
while IFS=$'\t' read -r slug sha pushed status; do
    [ -n "$slug" ] || continue
    if [ "$status" != pending ] || [ $((now - pushed)) -gt "$week" ]; then
        [ "$status" = pending ] || printf '%s\t%s\t%s\t%s\n' "$slug" "$sha" "$pushed" "$status" >> "$next"
        continue
    fi
    runs=$(GH_PROMPT_DISABLED=1 gh run list -R "$slug" --commit "$sha" --json name,status,conclusion,url 2>/dev/null || echo '[]')
    total=$(printf '%s' "$runs" | jq 'length')
    open=$(printf '%s' "$runs" | jq '[.[] | select(.status != "completed")] | length')
    if [ "$total" -eq 0 ] || [ "$open" -gt 0 ]; then
        printf '%s\t%s\t%s\tpending\n' "$slug" "$sha" "$pushed" >> "$next"
        continue
    fi
    failed=$(printf '%s' "$runs" | jq -r '.[] | select(.conclusion != "success" and .conclusion != "skipped") | "  \(.name): \(.conclusion) \(.url)"')
    if [ -n "$failed" ]; then
        failures+="$slug ${sha:0:7}:"$'\n'"$failed"$'\n'
        printf '%s\t%s\t%s\tfailed\n' "$slug" "$sha" "$pushed" >> "$next"
    else
        printf '%s\t%s\t%s\tpassed\n' "$slug" "$sha" "$pushed" >> "$next"
    fi
done < "$log"
tail -n 200 "$next" > "$log"
rm -f "$next"
if [ -n "$failures" ]; then
    printf 'CI failed on a push Claude made and did not wait for. Find the cause and fix it, or tell the owner, before other work in that repository. A job cancelled before it started ("not acquired by Runner") is GitHub capacity: re-run it with gh run rerun --failed.\n%s' "$failures"
fi
