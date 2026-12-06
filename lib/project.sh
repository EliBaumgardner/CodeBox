root="${CLAUDE_PROJECT_DIR:-$(git rev-parse --show-toplevel 2>/dev/null || pwd)}"
cd "$root" 2>/dev/null || exit 0
suite_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

config=".claude/research.toml"
local_config=".claude/research.local.toml"
analyst="agy"
analyst_model=""
review_model=""
propose_model=""
implement_writer=""
implement_writer_model=""
agy_fallback_model="gemini-4-hydrogen-high"
analyst_fallback_model="gemini-4-hydrogen-high"
agy_effort=""
analyst_dir=".analyst"
[ -d tooling/analyst ] && analyst_dir="tooling/analyst"
delegation_log="$analyst_dir/delegation.tsv"
analyst_profile="$analyst_dir/profile.md"
issues_file=".claude/notes/ongoing-issues.md"
tools_file=".claude/research-tools.md"
tier=""
tier_error=""

eval "$(PYTHONPATH="$suite_root${PYTHONPATH:+:$PYTHONPATH}" CONFIG="$config" python3 - <<'PY' 2>/dev/null
import os
import shlex
from codebox_core.config import DEFAULT_AGY_FALLBACK_MODEL, load_layered_toml

settings = load_layered_toml(os.environ["CONFIG"])
pipeline = dict(settings.get("pipeline", {}))
analyst_dir = "tooling/analyst" if os.path.isdir("tooling/analyst") else ".analyst"
tier = os.environ.get("CODEBOX_TIER", "")
tier_error = ""
if tier:
    chosen = settings.get("tiers", {}).get(tier)
    if isinstance(chosen, dict):
        pipeline.update(chosen)
    else:
        known = ", ".join(sorted(settings.get("tiers", {}))) or "none defined"
        tier_error = "unknown tier \"%s\" - [tiers.<name>] tables in %s: %s" % (tier, os.environ["CONFIG"], known)
values = {
    "tier": tier,
    "tier_error": tier_error,
    "analyst": pipeline.get("analyst", "agy"),
    "analyst_model": pipeline.get("analyst_model", ""),
    "review_model": pipeline.get("review_model", ""),
    "propose_model": pipeline.get("propose_model", ""),
    "implement_writer": pipeline.get("implement_writer", ""),
    "implement_writer_model": pipeline.get("implement_writer_model", ""),
    "agy_fallback_model": pipeline.get("agy_fallback_model") or DEFAULT_AGY_FALLBACK_MODEL,
    "analyst_fallback_model": pipeline.get("analyst_fallback_model") or pipeline.get("agy_fallback_model") or DEFAULT_AGY_FALLBACK_MODEL,
    "agy_effort": pipeline.get("agy_effort", ""),
    "delegation_log": pipeline.get("delegation_log", analyst_dir + "/delegation.tsv"),
    "analyst_profile": settings.get("analyst_profile", analyst_dir + "/profile.md"),
    "issues_file": settings.get("issues_file", ".claude/notes/ongoing-issues.md"),
    "tools_file": settings.get("tools_file", ".claude/research-tools.md"),
}
for name, value in values.items():
    print("%s=%s" % (name, shlex.quote(value)))
PY
)"

if [ -n "$tier_error" ]; then
    echo "$tier_error" >&2
    exit 2
fi

models_run() {
    cat "$@" 2>/dev/null | grep '^codebox-agy: ran on ' | sed 's/^codebox-agy: ran on //' | awk '!seen[$0]++' | paste -sd, -
}
