#!/usr/bin/env bash
# Verify `npx skills add` installs every asta skill for OpenCode and that
# OpenCode itself loads them (`opencode debug skill`). No API auth required.
#
# Usage: scripts/verify-opencode-install.sh
#
# `opencode` must be on PATH. SKILLS_CLI_BIN selects a locked skills CLI;
# otherwise the public `npx skills` install path is used.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd -P)"
skills_cli=(npx -y "${SKILLS_CLI:-skills@latest}")
if [[ -n "${SKILLS_CLI_BIN:-}" ]]; then
  skills_cli=("$SKILLS_CLI_BIN")
fi
for tool in opencode python3; do
  if ! command -v "$tool" >/dev/null; then
    echo "  ✗ $tool is required" >&2
    exit 1
  fi
done

TMPHOME="$(mktemp -d)"
trap 'rm -rf "$TMPHOME"' EXIT
# Isolate every OpenCode/XDG location so only this install is visible.
export HOME="$TMPHOME" XDG_CONFIG_HOME="$TMPHOME/.config" \
  XDG_CACHE_HOME="$TMPHOME/.cache" XDG_DATA_HOME="$TMPHOME/.local/share" \
  XDG_STATE_HOME="$TMPHOME/.local/state" npm_config_cache="$TMPHOME/.npm"
# `skills add -g -a opencode` writes to the shared ~/.agents/skills dir, which
# OpenCode reads; it does not use ~/.config/opencode/skills.
SKILLS_DIR="$HOME/.agents/skills"
mkdir -p "$XDG_CONFIG_HOME/opencode" "$TMPHOME/project"

echo "==> Installing asta skills for OpenCode (HOME=$TMPHOME)"
(cd "$TMPHOME/project" && "${skills_cli[@]}" add "$REPO_ROOT" --global --agent opencode --yes)

echo "==> Verifying the skills OpenCode loads"
(cd "$TMPHOME/project" && opencode debug skill) >"$TMPHOME/skills.json"
python3 - "$REPO_ROOT" "$SKILLS_DIR" "$TMPHOME/skills.json" <<'PYTHON'
import json
import os
import sys
from pathlib import Path

repo, skills_dir, listing = map(Path, sys.argv[1:4])
expected = {p.parent.name for p in repo.glob("plugins/*/skills/*/SKILL.md")}
loaded = {}
for skill in json.loads(listing.read_text(encoding="utf-8")):
    loaded[skill["name"]] = skill.get("location", "")

fail = False
for name in sorted(expected):
    location = loaded.get(name)
    if location is None:
        print(f"  ✗ {name}: not loaded by OpenCode", file=sys.stderr)
        fail = True
    elif not os.path.realpath(location).startswith(os.path.realpath(skills_dir)):
        print(f"  ✗ {name}: loaded from {location}, not {skills_dir}", file=sys.stderr)
        fail = True
if fail:
    sys.exit("==> FAILED: OpenCode skill verification")
print(f"  ✓ OpenCode loads all {len(expected)} asta skills from {skills_dir}")
PYTHON
echo "==> OK: asta skills installed into OpenCode"
