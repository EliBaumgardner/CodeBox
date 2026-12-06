set_analyst_command() {
    case "$analyst" in
        agy)
            if [ -z "$analyst_model" ]; then
                analyst_model="gemini-4-hydrogen-high"
            fi
            analyst_command=("$suite_root/bin/agy-run" "$analyst_model" "$analyst_fallback_model" --dangerously-skip-permissions --disable-slash-commands --print-timeout 0)
            if [ -n "$agy_effort" ]; then
                analyst_command+=(--effort "$agy_effort")
            fi
            analyst_continue=(--continue)
            ;;
        gemini)
            analyst_command=(gemini --approval-mode yolo)
            analyst_continue=(--resume latest)
            if [ -n "$analyst_model" ]; then
                analyst_command+=(-m "$analyst_model")
            fi
            ;;
        claude)
            analyst_command=(env -u CLAUDECODE claude --permission-mode auto)
            analyst_continue=(--continue)
            if [ -n "$analyst_model" ]; then
                analyst_command+=(--model "$analyst_model")
            fi
            ;;
        *)
            log "unknown analysis agent \"$analyst\" under [pipeline] in $config - use agy, gemini or claude"
            fail "configuration"
            ;;
    esac
}

build_prompt() {
    awk '/^prompt = """/ { inside = 1; next } inside && /^"""/ { inside = 0 } inside' "$1" \
        | while IFS= read -r line; do
            case "$line" in
                @\{*\})
                    included="${line#@\{}"
                    included="${included%\}}"
                    if [ "$included" = "profile" ]; then
                        cat "$analyst_profile"
                    elif [ "$included" = "problems" ]; then
                        cat "$run_dir/problems.txt"
                    elif [ "$included" = "tools" ]; then
                        if [ -f "$tools_file" ]; then
                            cat "$tools_file"
                        else
                            printf '%s\n' "This project has no tools file. Use the build and test commands the profile gives, and read the code by hand."
                        fi
                    else
                        cat "$suite_root/analyst/$included"
                    fi
                    ;;
                *)
                    line="${line//\{\{args\}\}/$subject}"
                    printf '%s\n' "${line//\{\{out\}\}/${out_dir:-}}"
                    ;;
            esac
        done > "$2"
    if ! grep -q . "$2"; then
        log "could not read the analysis prompt from $1"
        fail "analyze"
    fi
}
