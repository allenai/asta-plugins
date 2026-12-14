#!/usr/bin/env bash
# Verify `npx skills add` installs every Asta skill and OpenCode v2 loads them.
# The smoke test uses a local server and needs no model-provider credentials.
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
# `skills add -g -a opencode` writes to the shared ~/.agents/skills directory.
SKILLS_DIR="$HOME/.agents/skills"
mkdir -p "$TMPHOME/project"
cd "$TMPHOME/project"

echo "==> Installing asta skills for OpenCode (HOME=$TMPHOME)"
"${skills_cli[@]}" add "$REPO_ROOT" --global --agent opencode --yes

echo "==> Verifying the skills OpenCode loads"
python3 - "$REPO_ROOT" "$SKILLS_DIR" <<'PYTHON'
import base64
import json
import os
import secrets
import select
import subprocess
import sys
import time
from pathlib import Path
from urllib.request import ProxyHandler, Request, build_opener

repo, skills_dir = (Path(arg).resolve() for arg in sys.argv[1:])
expected = {p.parent.name for p in repo.glob("plugins/*/skills/*/SKILL.md")}
if not expected:
    sys.exit("==> FAILED: no Asta SKILL.md files found")

password = secrets.token_hex()
auth = base64.b64encode(f"opencode:{password}".encode()).decode()
opener = build_opener(ProxyHandler({}))
with subprocess.Popen(
    ["opencode", "serve", "--stdio", "--hostname", "127.0.0.1", "--port", "0"],
    stdin=subprocess.PIPE,
    stdout=subprocess.PIPE,
    text=True,
    env={**os.environ, "OPENCODE_PASSWORD": password},
) as server:
    try:
        if not select.select([server.stdout], [], [], 20)[0]:
            sys.exit("==> FAILED: OpenCode did not start within 20 seconds")
        ready = server.stdout.readline()
        if not ready:
            sys.exit("==> FAILED: OpenCode exited before reporting its server URL")
        request = Request(
            f"{json.loads(ready)['url']}/api/skill",
            headers={"Authorization": f"Basic {auth}"},
        )
        # OpenCode starts listening before its skill discovery plugins finish.
        deadline = time.monotonic() + 20
        while True:
            with opener.open(request, timeout=5) as response:
                loaded = {skill["id"]: skill["path"] for skill in json.load(response)["data"]}
            if expected <= loaded.keys() or time.monotonic() >= deadline:
                break
            time.sleep(0.25)
    finally:
        server.terminate()
        try:
            server.wait(timeout=5)
        except subprocess.TimeoutExpired:
            server.kill()

fail = False
for name in sorted(expected):
    location = loaded.get(name)
    if location is None:
        print(f"  ✗ {name}: not loaded by OpenCode", file=sys.stderr)
        fail = True
    elif not Path(location).resolve().is_relative_to(skills_dir):
        print(f"  ✗ {name}: loaded from {location}, not {skills_dir}", file=sys.stderr)
        fail = True
if fail:
    sys.exit("==> FAILED: OpenCode skill verification")
print(f"  ✓ OpenCode loads all {len(expected)} asta skills from {skills_dir}")
PYTHON
echo "==> OK: asta skills installed into OpenCode"
