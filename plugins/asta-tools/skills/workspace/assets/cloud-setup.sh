#!/usr/bin/env bash
# Provision a Debian/Ubuntu cloud session for an Asta workspace checkout.
set -euo pipefail

if ! root=$(git rev-parse --show-toplevel 2>/dev/null); then
  echo 'Run cloud-setup.sh from the workspace Git checkout.' >&2
  exit 1
fi
cd "$root"

workflow=.github/workflows/docs.yml
if [[ ! -f "$workflow" ]]; then
  echo "Missing $workflow. Add the workspace docs workflow before running cloud setup." >&2
  exit 1
fi
ref=$(sed -nE "s|^[[:space:]]*uses:[[:space:]]*['\"]?allenai/asta-plugins/\.github/workflows/workspace-quarto-site\.yml@([^[:space:]'\"#]+)['\"]?[[:space:]]*(#.*)?$|\1|p" "$workflow")
if [[ ! "$ref" =~ ^[A-Za-z0-9._/-]+$ ]] || ! git check-ref-format "refs/heads/$ref"; then
  echo "Expected one uses: allenai/asta-plugins/.github/workflows/workspace-quarto-site.yml@<ref> in $workflow." >&2
  exit 1
fi

QUARTO_VERSION="${QUARTO_VERSION:-1.7.29}"  # Keep in step with the asta image.
sudo_() { if [ "$(id -u)" = 0 ]; then "$@"; else sudo "$@"; fi; }

export UV_TOOL_BIN_DIR="$HOME/.local/bin"
export PATH="$UV_TOOL_BIN_DIR:$PATH"
if ! command -v uv >/dev/null 2>&1; then
  curl -fsSL https://astral.sh/uv/install.sh | UV_INSTALL_DIR="$UV_TOOL_BIN_DIR" UV_NO_MODIFY_PATH=1 sh
fi
uv tool install --force "git+https://github.com/allenai/asta-plugins.git@$ref"

packages=()
command -v make >/dev/null 2>&1 || packages+=(make)
command -v gh >/dev/null 2>&1 || packages+=(gh)
if [[ -d "${PAPER_DIR:-paper}" ]] && { ! command -v latexmk >/dev/null 2>&1 || ! command -v pdflatex >/dev/null 2>&1; }; then
  packages+=(latexmk texlive-latex-extra texlive-fonts-recommended)
fi
if ((${#packages[@]})); then
  sudo_ apt-get update -qq
  sudo_ apt-get install -y --no-install-recommends "${packages[@]}"
fi

install_quarto() (
  arch=$(dpkg --print-architecture)
  deb="quarto-${QUARTO_VERSION}-linux-${arch}.deb"
  tmp=$(mktemp -d)
  trap 'rm -rf -- "$tmp"' EXIT
  curl -fsSLo "$tmp/$deb" "https://github.com/quarto-dev/quarto-cli/releases/download/v${QUARTO_VERSION}/$deb"
  sudo_ dpkg -i "$tmp/$deb"
)

if ! command -v quarto >/dev/null 2>&1; then
  install_quarto
fi

asta --version
quarto --version
gh --version

# Cloud setup and agent commands can run in separate Bash shells.
# shellcheck disable=SC2016
path_setup='case "$PATH" in "$HOME/.local/bin"|"$HOME/.local/bin:"*) ;; *) export PATH="$HOME/.local/bin:$PATH" ;; esac'
if ! grep -Fxq -- "$path_setup" "$HOME/.bashrc" 2>/dev/null; then
  printf '\n%s\n' "$path_setup" >> "$HOME/.bashrc"
fi
