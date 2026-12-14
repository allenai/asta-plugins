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

scratch="$(mktemp -d)"
trap 'rm -rf "$scratch"' EXIT
# Keep the home outside the project's ancestor chain to test global discovery.
export HOME="$scratch/home"
export XDG_CONFIG_HOME="$HOME/.config" XDG_CACHE_HOME="$HOME/.cache" \
  XDG_DATA_HOME="$HOME/.local/share" XDG_STATE_HOME="$HOME/.local/state" \
  npm_config_cache="$HOME/.npm"
unset CLAUDE_CONFIG_DIR XDG_CONFIG_DIRS XDG_DATA_DIRS "${!OPENCODE_@}"
# `skills add -g -a opencode` writes to the shared ~/.agents/skills directory.
SKILLS_DIR="$HOME/.agents/skills"
mkdir -p "$HOME" "$scratch/project"
cd "$scratch/project"

echo "==> Installing asta skills for OpenCode (HOME=$HOME)"
# Install this checkout so the smoke test sees changes before merge.
"${skills_cli[@]}" add "$REPO_ROOT" --global --agent opencode --yes

echo "==> Verifying the skills OpenCode loads"
python3 - "$REPO_ROOT" "$SKILLS_DIR" <<'PYTHON'
import base64
import json
import os
import re
import secrets
import subprocess
import sys
import time
from contextlib import closing
from http.client import HTTPConnection, HTTPException
from pathlib import Path

HOST = "127.0.0.1"


def wait_for_server_port(server, stdout):
    deadline = time.monotonic() + 20
    pending = b""
    origin = re.compile(rf"http://{re.escape(HOST)}:([0-9]{{1,5}})/?")
    while time.monotonic() < deadline:
        chunk = stdout.read(4096)
        if not chunk:
            if server.poll() is not None:
                sys.exit(
                    f"==> FAILED: OpenCode exited with status {server.returncode} "
                    "before reporting its server URL"
                )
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
                if isinstance(url, str) and (match := origin.fullmatch(url)):
                    port = int(match[1])
                    if 0 < port <= 65535:
                        return port
    sys.exit("==> FAILED: OpenCode did not report a loopback server URL within 20 seconds")


def load_skills(server, port, auth, expected):
    loaded = None
    last_error = ""
    # OpenCode starts listening before its skill discovery plugins finish.
    deadline = time.monotonic() + 20
    while server.poll() is None and (remaining := deadline - time.monotonic()) > 0:
        try:
            # Connect directly so the auth header cannot follow a redirect.
            with closing(HTTPConnection(HOST, port, timeout=min(5, remaining))) as connection:
                connection.request("GET", "/api/skill", headers={"Authorization": auth})
                with connection.getresponse() as response:
                    last_error = f"HTTP {response.status}"
                    if 200 <= response.status < 300:
                        skills = json.load(response)["data"]
                        if not isinstance(skills, list):
                            raise ValueError("expected a list of skills")
                    elif response.status < 500:
                        sys.exit(f"==> FAILED: OpenCode skill API returned {last_error}")
                    else:
                        skills = None
            if skills is not None:
                inventory = {}
                for skill in skills:
                    name, path = skill["id"], skill["path"]
                    if not isinstance(name, str) or not isinstance(path, str) or not path:
                        raise ValueError("expected string skill IDs and paths")
                    if name in inventory:
                        sys.exit("==> FAILED: OpenCode skill API returned a duplicate skill ID")
                    inventory[name] = path
                loaded = inventory
                last_error = ""
                if expected <= loaded.keys():
                    return loaded
        except (OSError, HTTPException) as error:
            last_error = type(error).__name__
        except (KeyError, TypeError, ValueError):
            last_error = "invalid skill API response"
        time.sleep(0.25)
    returncode = server.poll()
    if returncode is None and loaded is not None and not last_error:
        return loaded
    reason = (
        f"ended when OpenCode exited with status {returncode}"
        if returncode is not None else "timed out"
    )
    detail = f" ({last_error})" if last_error else ""
    sys.exit(f"==> FAILED: OpenCode skill API {reason}{detail}")


repo, skills_dir = (Path(arg).resolve() for arg in sys.argv[1:])
skill_files = list(repo.glob("plugins/*/skills/*/SKILL.md"))
expected = {p.parent.name for p in skill_files}
if not expected:
    sys.exit("==> FAILED: no Asta SKILL.md files found")
if len(expected) != len(skill_files):
    sys.exit("==> FAILED: duplicate Asta skill names across plugins")

password = secrets.token_hex()
auth = "Basic " + base64.b64encode(f"opencode:{password}".encode()).decode()
# OpenCode keeps stdout open after readiness. A file lets it write without a reader.
server_log = Path.home() / "server.stdout"
with (
    server_log.open("wb") as output,
    server_log.open("rb") as stdout,
    subprocess.Popen(
        ["opencode", "serve", "--stdio", "--hostname", HOST, "--port", "0"],
        stdin=subprocess.PIPE,
        stdout=output,
        env={**os.environ, "OPENCODE_PASSWORD": password},
    ) as server,
):
    try:
        port = wait_for_server_port(server, stdout)
        loaded = load_skills(server, port, auth, expected)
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
