#!/usr/bin/env bash
# Environment setup for a workspace in Claude Code on the web or Codex cloud,
# which don't run the ghcr.io/allenai/asta devcontainer image. Installs the
# asta CLI at this repo's docs.yml pin, Quarto, and gh. Idempotent.
set -euo pipefail

cd "$(git rev-parse --show-toplevel 2>/dev/null || pwd)"
QUARTO_VERSION="${QUARTO_VERSION:-1.7.29}"  # Keep in step with the asta image.
sudo_() { if [ "$(id -u)" = 0 ]; then "$@"; else sudo "$@"; fi; }

if ! command -v uv >/dev/null 2>&1; then
  curl -LsSf https://astral.sh/uv/install.sh | sh
  export PATH="$HOME/.local/bin:$PATH"
fi

ref=$(sed -nE 's#.*allenai/asta-plugins/\.github/workflows/workspace-quarto-site\.yml@([^[:space:]]+).*#\1#p' \
  .github/workflows/docs.yml 2>/dev/null | head -n1)
uv tool install --force "git+https://github.com/allenai/asta-plugins${ref:+@$ref}"

if ! command -v quarto >/dev/null 2>&1; then
  arch=$(dpkg --print-architecture)
  deb="quarto-${QUARTO_VERSION}-linux-${arch}.deb"
  curl -fsSLo "/tmp/$deb" "https://github.com/quarto-dev/quarto-cli/releases/download/v${QUARTO_VERSION}/$deb"
  sudo_ dpkg -i "/tmp/$deb"
  rm -f "/tmp/$deb"
fi

if ! command -v gh >/dev/null 2>&1; then
  sudo_ apt-get update -qq
  sudo_ apt-get install -y --no-install-recommends gh
fi

asta --version
quarto --version
gh --version | head -n1
if [ -z "${GH_TOKEN:-${GITHUB_TOKEN:-}}" ]; then
  echo "note: no GH_TOKEN; make deployed-url and wait-for-preview.sh need an authenticated gh" >&2
fi
if [ -d paper ] && ! command -v latexmk >/dev/null 2>&1; then
  echo "note: paper/ found but no TeX; the PR preview still builds it, local paper checks cannot" >&2
fi
