#!/usr/bin/env bash
# Provision a Debian/Ubuntu cloud session for an Asta workspace checkout.
set -euo pipefail

if ((EUID == 0)) && [[ -n "${SUDO_USER:-}" && "$SUDO_USER" != root ]]; then
  echo 'Run cloud-setup.sh without sudo, as the user that will run make check.' >&2
  exit 1
fi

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
if [[ ! "$QUARTO_VERSION" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
  echo 'Set QUARTO_VERSION to an exact release version, such as 1.7.29.' >&2
  exit 1
fi
sudo_() { if ((EUID == 0)); then "$@"; else sudo -H "$@"; fi; }

tool_dir="$HOME/.local/share/asta-workspace"
bin_dir="$tool_dir/bin"
mkdir -p "$bin_dir"
export PATH="$bin_dir:$PATH"

if ! command -v uv >/dev/null 2>&1; then
  curl -fsSL https://astral.sh/uv/0.13.13/install.sh |
    env UV_UNMANAGED_INSTALL="$bin_dir" sh
fi

download_dir=$(mktemp -d)
trap 'rm -rf -- "$download_dir"' EXIT
archive="$download_dir/asta.tar.gz"
curl -fsSLo "$archive" "https://github.com/allenai/asta-plugins/archive/$ref.tar.gz"
UV_TOOL_DIR="$tool_dir/tools" UV_TOOL_BIN_DIR="$bin_dir" \
  UV_PYTHON_INSTALL_DIR="$tool_dir/python" uv tool install --force "$archive"

packages=()
command -v make >/dev/null 2>&1 || packages+=(make)
if [[ -d "${PAPER_DIR:-paper}" ]] && { ! command -v latexmk >/dev/null 2>&1 || ! command -v pdflatex >/dev/null 2>&1; }; then
  packages+=(latexmk texlive-latex-extra texlive-fonts-recommended)
fi
if ((${#packages[@]})); then
  sudo_ /usr/bin/apt-get update -qq
  sudo_ /usr/bin/env DEBIAN_FRONTEND=noninteractive /usr/bin/apt-get install -y --no-install-recommends "${packages[@]}"
fi

arch=$(dpkg --print-architecture)
if ! command -v gh >/dev/null 2>&1; then
  gh_version=2.106.1
  deb="$download_dir/gh.deb"
  curl -fsSLo "$deb" "https://github.com/cli/cli/releases/download/v${gh_version}/gh_${gh_version}_linux_${arch}.deb"
  sudo_ /usr/bin/dpkg -i "$deb"
fi

if [[ "$(quarto --version 2>/dev/null)" != "$QUARTO_VERSION" ]]; then
  quarto_dir="$tool_dir/quarto-$QUARTO_VERSION"
  if [[ ! -x "$quarto_dir/bin/quarto" ]]; then
    (
      staging_dir=$(mktemp -d "$tool_dir/quarto.XXXXXXXX")
      trap 'rm -rf -- "$staging_dir"' EXIT
      tarball="$download_dir/quarto.tar.gz"
      curl -fsSLo "$tarball" "https://github.com/quarto-dev/quarto-cli/releases/download/v${QUARTO_VERSION}/quarto-${QUARTO_VERSION}-linux-${arch}.tar.gz"
      tar -xf "$tarball" -C "$staging_dir" --strip-components=1
      [[ "$("$staging_dir/bin/quarto" --version)" == "$QUARTO_VERSION" ]]
      mv -nT "$staging_dir" "$quarto_dir"
    )
  fi
  ln -sfnT "$quarto_dir/bin/quarto" "$bin_dir/quarto"
fi

asta --version
quarto_version=$(quarto --version)
if [[ "$quarto_version" != "$QUARTO_VERSION" ]]; then
  echo "Found Quarto $quarto_version but expected $QUARTO_VERSION." >&2
  exit 1
fi
printf 'Quarto %s\n' "$quarto_version"
gh --version
