keep_awake() {
    command -v caffeinate >/dev/null 2>&1 || return 0
    caffeinate -i -w "$$" >/dev/null 2>&1 &
}
