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
# Bootstrap before Asta is installed. See WORKFLOW_LINE in src/asta/commands/workspace.py.
ref=$(sed -nE "s|^[[:space:]]*uses:[[:space:]]*(['\"]?)allenai/asta-plugins/\.github/workflows/workspace-quarto-site\.yml@([A-Za-z0-9._/-]+)\1[[:space:]]*(#.*)?$|\2|p" "$workflow")
if [[ ! "$ref" =~ ^[A-Za-z0-9._/-]+$ ]] || ! git check-ref-format "refs/heads/$ref"; then
  echo "Expected one uses: allenai/asta-plugins/.github/workflows/workspace-quarto-site.yml@<ref> in $workflow." >&2
  exit 1
fi

QUARTO_VERSION="${QUARTO_VERSION:-1.7.29}"  # Keep in step with the asta image.
sudo_() { if ((EUID == 0)); then "$@"; else sudo -H "$@"; fi; }

tool_dir=/opt/asta-workspace
bin_dir=/usr/local/bin
export PATH="$bin_dir:$PATH"

# Install outside the setup user's home so a new agent shell can run Asta.
uv_bin=uv
if ! sudo_ sh -c 'command -v uv >/dev/null'; then
  uv_bin="$tool_dir/uv/uv"
  if [[ ! -x "$uv_bin" ]]; then
    curl -fsSL https://astral.sh/uv/0.13.13/install.sh |
      sudo_ env UV_UNMANAGED_INSTALL="$tool_dir/uv" sh
  fi
fi
sudo_ env UV_TOOL_DIR="$tool_dir/tools" UV_TOOL_BIN_DIR="$bin_dir" \
  UV_PYTHON_INSTALL_DIR="$tool_dir/python" "$uv_bin" tool install --force \
  "asta @ https://github.com/allenai/asta-plugins/archive/$ref.tar.gz"

packages=()
command -v make >/dev/null 2>&1 || packages+=(make)
if [[ -d "${PAPER_DIR:-paper}" ]] && { ! command -v latexmk >/dev/null 2>&1 || ! command -v pdflatex >/dev/null 2>&1; }; then
  packages+=(latexmk texlive-latex-extra texlive-fonts-recommended)
fi
if ((${#packages[@]})); then
  sudo_ apt-get update -qq
  sudo_ env DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends "${packages[@]}"
fi

install_deb() (
  url=$1
  tmp=$(mktemp -d)
  trap 'rm -rf -- "$tmp"' EXIT
  deb="$tmp/${url##*/}"
  curl -fsSLo "$deb" "$url"
  sudo_ dpkg -i "$deb"
)

arch=$(dpkg --print-architecture)
if ! command -v gh >/dev/null 2>&1; then
  gh_version=2.106.1
  install_deb "https://github.com/cli/cli/releases/download/v${gh_version}/gh_${gh_version}_linux_${arch}.deb"
fi

if ! command -v quarto >/dev/null 2>&1; then
  install_deb "https://github.com/quarto-dev/quarto-cli/releases/download/v${QUARTO_VERSION}/quarto-${QUARTO_VERSION}-linux-${arch}.deb"
fi

asta --version
quarto_version=$(quarto --version)
if [[ "$quarto_version" != "$QUARTO_VERSION" ]]; then
  echo "Using existing Quarto $quarto_version. Cloud setup expects $QUARTO_VERSION." >&2
fi
printf 'Quarto %s\n' "$quarto_version"
gh --version
