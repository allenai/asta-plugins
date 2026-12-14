#!/usr/bin/env bash
# Verify `npx skills add` installs every Asta skill and OpenCode v2 loads them.
# The smoke test uses a local server and needs no model-provider credentials.
#
# Usage: scripts/verify-opencode-install.sh
#
# `opencode` must be on PATH. SKILLS_CLI_BIN selects a skills CLI executable;
# otherwise the public `npx skills` install path is used.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd -P)"
for tool in opencode python3; do
  if ! command -v "$tool" >/dev/null; then
    echo "  ✗ $tool is required" >&2
    exit 1
  fi
done

skills_tool="${SKILLS_CLI_BIN:-npx}"
if ! skills_bin="$(type -P -- "$skills_tool")"; then
  echo "  ✗ $skills_tool must be executable" >&2
  exit 1
fi
# Preserve relative executable paths when moving into the isolated project.
[[ "$skills_bin" = /* ]] || skills_bin="$PWD/$skills_bin"
skills_cli=("$skills_bin")
if [[ -z "${SKILLS_CLI_BIN:-}" ]]; then
  skills_cli+=(-y "${SKILLS_CLI:-skills@latest}")
fi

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
# Install this checkout so the smoke test sees changes before merge.
"${skills_cli[@]}" add "$REPO_ROOT" --global --agent opencode --yes

echo "==> Verifying the skills OpenCode loads"
python3 - "$REPO_ROOT" "$SKILLS_DIR" <<'PYTHON'
import base64
import json
import os
import secrets
import subprocess
import sys
import time
from http.client import IncompleteRead
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import ProxyHandler, Request, build_opener


def wait_for_server_url(server, stdout):
    deadline = time.monotonic() + 20
    pending = b""
    while time.monotonic() < deadline:
        chunk = stdout.read(4096)
        if not chunk:
            if server.poll() is not None:
                sys.exit("==> FAILED: OpenCode exited before reporting its server URL")
            time.sleep(0.1)
            continue
        *lines, pending = (pending + chunk).split(b"\n")
        for line in lines:
            try:
                message = json.loads(line)
            except ValueError:
                continue
            if isinstance(message, dict):
                url = message.get("url")
                if isinstance(url, str) and url:
                    return url.rstrip("/")
    sys.exit("==> FAILED: OpenCode did not report its server URL within 20 seconds")


def load_skills(server, request, expected):
    opener = build_opener(ProxyHandler({}))
    loaded = None
    last_error = ""
    # OpenCode starts listening before its skill discovery plugins finish.
    deadline = time.monotonic() + 20
    while server.poll() is None and (remaining := deadline - time.monotonic()) > 0:
        try:
            with opener.open(request, timeout=min(5, remaining)) as response:
                skills = json.load(response)["data"]
                if not isinstance(skills, list):
                    raise ValueError("expected a list of skills")
                inventory = {skill["id"]: skill["path"] for skill in skills}
                if not all(
                    isinstance(name, str) and isinstance(path, str) and path
                    for name, path in inventory.items()
                ):
                    raise ValueError("expected string skill IDs and paths")
        except HTTPError as error:
            error.close()
            last_error = f"HTTP {error.code}"
            if error.code < 500:
                sys.exit(f"==> FAILED: OpenCode skill API returned {last_error}")
        except (URLError, TimeoutError, ConnectionError) as error:
            last_error = type(error).__name__
        except (IncompleteRead, KeyError, TypeError, ValueError):
            last_error = "invalid skill API response"
        else:
            loaded = inventory
            if expected <= loaded.keys():
                return loaded
        time.sleep(0.25)
    if loaded is None:
        reason = "OpenCode exited" if server.poll() is not None else "timed out"
        detail = f" ({last_error})" if last_error else ""
        sys.exit(f"==> FAILED: OpenCode skill API {reason}{detail}")
    return loaded


repo, skills_dir = (Path(arg).resolve() for arg in sys.argv[1:])
expected = {p.parent.name for p in repo.glob("plugins/*/skills/*/SKILL.md")}
if not expected:
    sys.exit("==> FAILED: no Asta SKILL.md files found")

password = secrets.token_hex()
auth = base64.b64encode(f"opencode:{password}".encode()).decode()
server_env = {
    name: value
    for name, value in os.environ.items()
    if not name.startswith("OPENCODE_")
    and name not in {"CLAUDE_CONFIG_DIR", "XDG_CONFIG_DIRS", "XDG_DATA_DIRS"}
}
server_env["OPENCODE_PASSWORD"] = password
# OpenCode keeps stdout open after readiness. A file lets it write without a reader.
server_log = Path.home() / "server.stdout"
with (
    server_log.open("wb") as output,
    server_log.open("rb") as stdout,
    subprocess.Popen(
        ["opencode", "serve", "--stdio", "--hostname", "127.0.0.1", "--port", "0"],
        stdin=subprocess.PIPE,
        stdout=output,
        env=server_env,
    ) as server,
):
    try:
        url = wait_for_server_url(server, stdout)
        request = Request(
            f"{url}/api/skill",
            headers={"Authorization": f"Basic {auth}"},
        )
        loaded = load_skills(server, request, expected)
    finally:
        server.terminate()
        try:
            server.wait(timeout=5)
        except subprocess.TimeoutExpired:
            server.kill()
            server.wait()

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
