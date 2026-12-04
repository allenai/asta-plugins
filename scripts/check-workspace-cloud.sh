#!/usr/bin/env bash
set -euo pipefail

case "${1:-}" in
  claude) instructions=CLAUDE.md; skills_dir=.claude/skills ;;
  codex) instructions=AGENTS.md; skills_dir=.agents/skills ;;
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
mkdir -p "$scratch/home" "$scratch/workspace"
cd "$scratch/workspace"
git init -q
mkdir -p .github/workflows scripts "$skills_dir"
cp -R "$skill" "$skills_dir/workspace"
cp "$assets/$instructions" .
cp "$assets/cloud-setup.sh" scripts/
sed -E "s|(workspace-quarto-site\.yml@)[A-Za-z0-9._/-]+|\\1$source_ref|" \
  "$assets/docs.yml" > .github/workflows/docs.yml
if [[ "$(grep -Fc "workspace-quarto-site.yml@$source_ref" .github/workflows/docs.yml)" != 1 ]]; then
  echo "Could not pin the workspace fixture to $source_ref." >&2
  exit 1
fi
cp "$assets/Makefile.managed" Makefile
cp "$assets/gitignore" .gitignore
printf 'project:\n  type: website\n' > _quarto.yml
printf '%s\n' '---' 'title: Cloud workspace smoke test' '---' > index.qmd
git add .github .gitignore scripts "$skills_dir" "$instructions" Makefile _quarto.yml index.qmd

# Use a fresh home and shell with no Asta or GitHub credentials.
clean_shell=(env -i "HOME=$scratch/home" "PATH=$PATH" CI=true bash --noprofile --norc -eu)

# Codex runs setup before the agent phase. Claude runs it in the agent session.
if [[ "$1" == codex ]]; then
  "${clean_shell[@]}" scripts/cloud-setup.sh
fi
"${clean_shell[@]}" -s -- "$1" "$expected_version" <<'AGENT_SHELL'
if [[ "$1" == claude ]]; then
  bash scripts/cloud-setup.sh
fi
export PATH="$HOME/.local/share/asta-workspace/bin:$PATH"
test "$(command -v asta)" = "$HOME/.local/share/asta-workspace/bin/asta"
test "$(asta --version)" = "asta, version $2"
make check
AGENT_SHELL

test -s .asta/cache/workspace.mk
test -s _site/index.html
git diff --exit-code
