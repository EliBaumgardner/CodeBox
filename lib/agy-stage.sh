run_skill_on_agy() {
    local skill="$1" argument="$2" model="${3:-$analyst_model}" log_file="$4"
    local effort=()
    local prompt
    if [ -n "$agy_effort" ]; then
        effort=(--effort "$agy_effort")
    fi
    prompt="Follow $suite_root/skills/$skill/SKILL.md exactly for this one argument: $argument
Wherever the skill names \${CLAUDE_PLUGIN_ROOT}, it stands for $suite_root. You run on agy, which has no slash commands and no Agent tool: do the skill's steps yourself, run its commands through the shell, and where it says to start another agent, run $suite_root/skills/analyst/run-analyst.sh through the shell instead."
    CLAUDE_PLUGIN_ROOT="$suite_root" "$suite_root/bin/agy-run" "$model" "$agy_fallback_model" \
        --dangerously-skip-permissions --disable-slash-commands "${effort[@]}" --print-timeout 0 \
        -p "$prompt" > "$log_file" 2>&1
}
