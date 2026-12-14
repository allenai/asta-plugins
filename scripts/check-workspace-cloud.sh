#!/usr/bin/env bash
set -euo pipefail

case "${1:-}" in
  claude) instructions=(CLAUDE.md AGENTS.md) ;;
  codex) instructions=(AGENTS.md) ;;
  *) echo "Usage: $0 {claude|codex}" >&2; exit 2 ;;
esac

source_root=$(git -C "$(dirname "${BASH_SOURCE[0]}")" rev-parse --show-toplevel)
source_ref=$(git -C "$source_root" rev-parse HEAD)
expected_version=$(git -C "$source_root" show "$source_ref:pyproject.toml" |
  python3 -c 'import sys, tomllib; print(tomllib.load(sys.stdin.buffer)["project"]["version"])')
skill="$source_root/plugins/asta-tools/skills/workspace"
assets="$skill/assets"
scratch=$(mktemp -d)
trap 'rm -rf -- "$scratch"' EXIT
mkdir -p "$scratch/home" "$scratch/workspace" "$scratch/bin" "$scratch/python"
checkout_archive="$scratch/asta-plugins.tar.gz"
git -C "$source_root" archive --format=tar.gz --prefix="asta-plugins-$source_ref/" \
  --output="$checkout_archive" "$source_ref"
archive_url="https://github.com/allenai/asta-plugins/archive/$source_ref.tar.gz"

# Serve the exact checkout to setup and workspace sync, including synthetic PR merges.
cat > "$scratch/bin/curl" <<'CURL'
#!/usr/bin/env bash
if [[ $# == 4 && "$1" == -fsSL && "$2" == --output && "$4" == "$CHECKOUT_ARCHIVE_URL" ]]; then
  exec cp "$CHECKOUT_ARCHIVE" "$3"
fi
for arg in "$@"; do
  if [[ "$arg" == "$CHECKOUT_ARCHIVE_URL" ]]; then
    echo 'Unexpected curl arguments for the local checkout archive.' >&2
    exit 1
  fi
done
exec "$REAL_CURL" "$@"
CURL
chmod +x "$scratch/bin/curl"
cat > "$scratch/python/sitecustomize.py" <<'PY'
import os
from pathlib import Path
from urllib import request

urlopen = request.urlopen

def checkout_urlopen(url, *args, **kwargs):
    if url == os.environ["CHECKOUT_ARCHIVE_URL"]:
        url = Path(os.environ["CHECKOUT_ARCHIVE"]).as_uri()
    return urlopen(url, *args, **kwargs)

request.urlopen = checkout_urlopen
PY

cd "$scratch/workspace"
git init -q
mkdir -p .github/workflows scripts
for file in "${instructions[@]}"; do cp "$assets/$file" .; done
cp "$assets/cloud-setup.sh" scripts/
sed -E "s|(workspace-quarto-site\.yml@)[A-Za-z0-9._/-]+|\\1$source_ref|" \
  "$assets/docs.yml" > .github/workflows/docs.yml
if [[ "$(grep -Fc "workspace-quarto-site.yml@$source_ref" .github/workflows/docs.yml)" != 1 ]]; then
  echo "Could not pin the workspace fixture to $source_ref." >&2
  exit 1
fi
quarto_version=1.7.29
if [[ "$1" == claude ]]; then
  quarto_version=1.7.31
  sed -i "/workspace-quarto-site\\.yml@$source_ref\$/a\\    with:\\n      quarto-version: \"$quarto_version\"" .github/workflows/docs.yml
  mkdir .claude
  cp "$assets/claude-settings.json" .claude/settings.json
  git add .claude/settings.json
  broken_quarto="$scratch/home/.local/share/asta-workspace/quarto-$quarto_version/bin"
  mkdir -p "$broken_quarto"
  touch "$broken_quarto/quarto"
else
  sed -i "/workspace-quarto-site\\.yml@$source_ref\$/a\\    with:\\n      # Use the shared Quarto default." .github/workflows/docs.yml
fi
claude_skill="$scratch/home/.claude/skills/workspace"
mkdir -p "$claude_skill"
printf '%s\n' 'Existing workspace skill' > "$claude_skill/SKILL.md"
if [[ "$1" == claude ]]; then
  touch "$claude_skill/.asta-cloud-managed"
fi
cp "$assets/Makefile.managed" Makefile
cp "$assets/gitignore" .gitignore
printf 'project:\n  type: website\n' > _quarto.yml
printf '%s\n' '---' 'title: Cloud workspace smoke test' '---' > index.qmd
git add .github .gitignore scripts "${instructions[@]}" Makefile _quarto.yml index.qmd

# Use a fresh home and shell with no Asta or GitHub credentials.
clean_env=(
  env -i "HOME=$scratch/home" "PATH=$scratch/bin:$PATH" CI=true
  "CHECKOUT_ARCHIVE=$checkout_archive" "CHECKOUT_ARCHIVE_URL=$archive_url" "REAL_CURL=$(command -v curl)"
)
clean_shell=("${clean_env[@]}" bash --noprofile --norc -eu)

# Codex runs setup before the agent phase; Claude runs it from a SessionStart hook.
if [[ "$1" == codex ]]; then
  # Two sessions can initialize the same home at the same time.
  "${clean_shell[@]}" scripts/cloud-setup.sh &
  first_setup=$!
  "${clean_shell[@]}" scripts/cloud-setup.sh &
  second_setup=$!
  setup_status=0
  wait "$first_setup" || setup_status=$?
  wait "$second_setup" || setup_status=$?
  test "$setup_status" -eq 0
else
  hook=$(python3 - <<'PY'
import json
from pathlib import Path

config = json.loads(Path(".claude/settings.json").read_text())
(startup,) = (entry for entry in config["hooks"]["SessionStart"]
              if entry["matcher"] == "startup")
(command,) = startup["hooks"]
assert command["type"] == "command"
print(command["command"])
PY
  )
  test -z "$("${clean_shell[@]}" -c "$hook")"
  grep -Fx 'Existing workspace skill' "$claude_skill/SKILL.md"
  (
    cd "$scratch"
    "${clean_env[@]}" CLAUDE_CODE_REMOTE=true "CLAUDE_PROJECT_DIR=$scratch/workspace" \
      bash --noprofile --norc -eu -c "$hook"
  ) | python3 -c 'import json, sys; assert json.load(sys.stdin)["hookSpecificOutput"] == {"hookEventName": "SessionStart", "reloadSkills": True}'
fi
"${clean_shell[@]}" -s -- "$1" "$expected_version" "$quarto_version" "$scratch/python" <<'AGENT_SHELL'
export PATH="$HOME/.local/share/asta-workspace/bin:$PATH"
test "$(command -v asta)" = "$HOME/.local/share/asta-workspace/bin/asta"
test "$(asta --version)" = "asta, version $2"
test "$(quarto --version)" = "$3"
PYTHONPATH="$4" make check
if [[ "$1" == claude ]]; then
  if QUARTO_VERSION=1.7.29 bash scripts/cloud-setup.sh > conflict.log 2>&1; then
    echo 'Expected setup to reject a Quarto override that conflicts with CI.' >&2
    exit 1
  fi
  grep -F 'QUARTO_VERSION=1.7.29 conflicts with with.quarto-version=1.7.31' conflict.log
fi
AGENT_SHELL

# Setup installs or updates managed skills and preserves existing custom skills.
cmp "$skill/SKILL.md" "$scratch/home/.agents/skills/workspace/SKILL.md"
if [[ "$1" == claude ]]; then
  cmp "$skill/SKILL.md" "$claude_skill/SKILL.md"
else
  grep -Fx 'Existing workspace skill' "$claude_skill/SKILL.md"
  test ! -e "$claude_skill/.asta-cloud-managed"
fi
test -s .asta/cache/workspace.mk
shopt -s nullglob
cached_archives=(.asta/cache/archives/*)
if ((${#cached_archives[@]} != 1)); then
  echo "Expected one cached archive, found ${#cached_archives[@]}." >&2
  exit 1
fi
cmp "$checkout_archive" "${cached_archives[0]}"
test -s _site/index.html
git diff --exit-code
