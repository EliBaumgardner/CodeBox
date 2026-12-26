function strip(s) {
    gsub(/\\./, "", s)
    gsub(/"[^"]*"/, "\"\"", s)
    gsub(/'[^']*'/, "@", s)
    sub(/\/\/.*$/, "", s)
    return s
}
function nameOf(sig,   s) {
    s = sig
    sub(/\(.*$/, "", s)
    gsub(/[[:space:]]+$/, "", s)
    if (match(s, /[A-Za-z_~][A-Za-z0-9_]*$/)) { return substr(s, RSTART, RLENGTH) }
    return "?"
}
function classOf(sig,   s) {
    s = sig
    sub(/\(.*$/, "", s)
    if (match(s, /[A-Za-z_][A-Za-z0-9_]*[[:space:]]*::[[:space:]]*[A-Za-z_~][A-Za-z0-9_]*[[:space:]]*$/)) {
        s = substr(s, RSTART, RLENGTH)
        sub(/[[:space:]]*::.*$/, "", s)
        return s
    }
    return ""
}
function braceDelta(s,   i, c, d) {
    d = 0
    for (i = 1; i <= length(s); i++) {
        c = substr(s, i, 1)
        if (c == "{") { d++ }
        else if (c == "}") { d-- }
    }
    return d
}
function trackScopes(s,   i, c, named) {
    if (match(s, /^[[:space:]]*export[[:space:]]+/)) {
        s = sprintf("%*s", RLENGTH, "") substr(s, RLENGTH + 1)
    }
    if (pendclass == "" && s ~ /^[[:space:]]*(class|struct)[[:space:]]+[A-Za-z_][A-Za-z0-9_]*/ && s !~ /;[[:space:]]*$/) {
        named = s
        sub(/^[[:space:]]*(class|struct)[[:space:]]+/, "", named)
        if (match(named, /^[A-Za-z_][A-Za-z0-9_]*/)) { pendclass = substr(named, RSTART, RLENGTH) }
    }
    for (i = 1; i <= length(s); i++) {
        c = substr(s, i, 1)
        if (c == "{") {
            outerdepth++
            if (pendclass != "") { classat[outerdepth] = pendclass; pendclass = "" }
        }
        else if (c == "}") {
            delete classat[outerdepth]
            if (outerdepth > 0) { outerdepth-- }
        }
    }
}
function scopeName(depth,   d) {
    for (d = depth; d >= 1; d--) {
        if (classat[d] != "") { return classat[d] }
    }
    return ""
}
function bodyBrace(s,   i, c, depth) {
    depth = 0
    for (i = 1; i <= length(s); i++) {
        c = substr(s, i, 1)
        if (c == "(") { depth++ }
        else if (c == ")") { if (depth > 0) { depth-- } }
        else if (c == "{" && depth == 0) { return i }
    }
    return 0
}
function hasInitializerColon(s,   i, c, depth) {
    depth = 0
    for (i = 1; i <= length(s); i++) {
        c = substr(s, i, 1)
        if (c == "(") { depth++ }
        else if (c == ")") { if (depth > 0) { depth-- } }
        else if (c == ":" && depth == 0) {
            if ((i == 1 || substr(s, i - 1, 1) != ":") && (i == length(s) || substr(s, i + 1, 1) != ":")) {
                return 1
            }
        }
    }
    return 0
}
function isFunction(sig,   before, b) {
    if (sig !~ /\(/ || sig !~ /\)/) { return 0 }
    if (sig ~ /^[[:space:]]*(if|for|while|switch|catch|else|return|do|case)[^A-Za-z0-9_]/) { return 0 }
    if (sig ~ /(^|[^A-Za-z0-9_])(class|struct|enum|namespace|union)[^A-Za-z0-9_]/) { return 0 }
    if (sig ~ /\[[^]]*\][[:space:]]*\(/ && !hasInitializerColon(sig)) { return 0 }
    if (sig ~ /=[[:space:]]*$/) { return 0 }
    if (sig ~ /^[[:space:]]*#/) { return 0 }
    b = bodyBrace(sig)
    if (b > 0) { before = substr(sig, 1, b - 1) }
    else { before = sig }
    if (before !~ /\)/) { return 0 }
    return 1
}

FNR == 1 {
    infunc = 0
    incomment = 0
    cand = ""
    candline = 0
    pendclass = ""
    outerdepth = 0
    split("", classat)
}

{
    line = strip($0)

    if (incomment) {
        if (line ~ /\*\//) { sub(/^.*\*\//, "", line); incomment = 0 }
        else { next }
    }
    while (match(line, /\/\*/)) {
        pre = substr(line, 1, RSTART - 1)
        rest = substr(line, RSTART + 2)
        if (match(rest, /\*\//)) { line = pre substr(rest, RSTART + 2) }
        else { line = pre; incomment = 1; break }
    }

    if (infunc == 0) {
        if (line ~ /^[[:space:]]*$/) { next }
        if (line ~ /^[[:space:]]*#/) { cand = ""; candline = 0; next }

        trackScopes(line)

        if (candline == 0) { candline = FNR }
        cand = cand " " line

        if (cand ~ /;/ && cand !~ /\{/) { cand = ""; candline = 0; next }

        if (bodyBrace(cand) > 0) {
            if (isFunction(cand)) {
                infunc = 1
                fstart = candline
                fname = nameOf(cand)
                fclass = classOf(cand)
                fsig = cand
                sub(/^[[:space:]]+/, "", fsig)
                fsig = substr(fsig, 1, bodyBrace(fsig) - 1)
                fctor = 0
                if (fname ~ /^~/ || (fclass != "" && fclass == fname)) { fctor = 1 }
                fdepth = 0
                stmts = 0
                nested = 0
                btext = ""
                blockopen = 0
                blockline = 0
                blockkind = ""
                pendkind = ""
                p = bodyBrace(cand) - (length(cand) - length(line))
                body = substr(line, p)
                outerdepth -= braceDelta(body)
                line = body
            }
            else { cand = ""; candline = 0; next }
        }
        else { next }
    }

    btext = btext " " line

    if (fdepth == 1) {
        probe = line
        sub(/^[[:space:]]*\}[[:space:]]*/, "", probe)
        if (match(probe, /^[[:space:]]*(if|for|while|switch|do|else)[^A-Za-z0-9_]/)) {
            pendkind = probe
            sub(/^[[:space:]]*/, "", pendkind)
            if (match(pendkind, /^[A-Za-z]+/)) { pendkind = substr(pendkind, RSTART, RLENGTH) }
        }
    }

    for (i = 1; i <= length(line); i++) {
        c = substr(line, i, 1)
        if (c == "{") {
            fdepth++
            if (fdepth > 1) { nested++ }
            if (fdepth == 2 && blockopen == 0) {
                blockopen = 1
                blockline = FNR
                blockkind = pendkind
                if (blockkind == "") { blockkind = "block" }
                pendkind = ""
            }
        }
        else if (c == "}") {
            fdepth--
            if (fdepth == 1 && blockopen == 1) {
                blockopen = 0
                if (FNR - blockline + 1 >= MINBLOCK) {
                    print "B\t" FILENAME "\t" blockline "\t" FNR "\t" (FNR - blockline + 1) "\t" blockkind "\t" fname
                }
            }
            if (fdepth <= 0) {
                kind = "function"
                if (fctor == 1) { kind = "ctor" }
                owner = fclass
                if (owner == "") { owner = scopeName(outerdepth) }
                ret = ""
                if (stmts == 1 && nested == 0 && match(btext, /return[[:space:]]+[A-Za-z_][A-Za-z0-9_]*[[:space:]]*;/)) {
                    ret = substr(btext, RSTART, RLENGTH)
                    sub(/return[[:space:]]+/, "", ret)
                    sub(/[[:space:]]*;/, "", ret)
                    if (ret == "true" || ret == "false" || ret == "nullptr" || ret == "this") { ret = "" }
                }
                qualified = "free"
                if (fclass != "") { qualified = "qualified" }
                gsub(/\t/, " ", fsig)
                print "F\t" FILENAME "\t" fstart "\t" FNR "\t" stmts "\t" nested "\t" kind "\t" fname "\t" owner "\t" ret "\t" qualified "\t" fsig
                infunc = 0
                cand = ""
                candline = 0
                break
            }
        }
        else if (c == ";" && fdepth == 1) { stmts++ }
    }
}
