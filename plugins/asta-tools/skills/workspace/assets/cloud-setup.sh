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

default_quarto=1.7.29  # Keep in step with the asta image.
QUARTO_VERSION="${QUARTO_VERSION:-$default_quarto}"
if [[ ! "$QUARTO_VERSION" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
  echo 'Set QUARTO_VERSION to an exact release version, such as 1.7.29.' >&2
  exit 1
fi

uv_version=0.13.13
gh_version=2.106.1
arch=$(dpkg --print-architecture)
case "$arch" in
  amd64)
    uv_arch=x86_64
    uv_sha=f5721ccf97321af0b405ca7d615a830a332848e3dfb293bcd93e95c829ab37a9
    gh_sha=1bbab1a7006c882dcfb729ea48dd592958b0a681b38da26692018f941955266d
    quarto_sha=5055cdca8becbd198b4c01d0dcffd7619c0be2cbbdc709ab4d0085cb755791a9
    ;;
  arm64)
    uv_arch=aarch64
    uv_sha=0fde2c32458c8679c6abfd391a99a3c313527d777859ac2331aa9882bff0aa9e
    gh_sha=b661012cb007e5bb27ddc95946c1a4280d266f93af0c99cae7623b7480b72024
    quarto_sha=6be23c5d6ece31321647ee7238030552568a335e9ef84732c3377bfd28a0feb4
    ;;
  *) echo "Cloud workspace setup supports amd64 and arm64 (found $arch)." >&2; exit 1 ;;
esac

sudo_() { if ((EUID == 0)); then "$@"; else sudo -H "$@"; fi; }

download() {
  if ! curl -fsSL --output "$2" "$1"; then
    echo "Could not download $1." >&2
    return 1
  fi
}

verify_sha256() {
  local actual
  actual=$(sha256sum < "$1")
  if [[ "${actual%% *}" != "${2,,}" ]]; then
    echo "SHA-256 verification failed for ${1##*/}." >&2
    return 1
  fi
}

tool_dir="$HOME/.local/share/asta-workspace"
bin_dir="$tool_dir/bin"
mkdir -p "$bin_dir"
export PATH="$bin_dir:$PATH"

download_dir=$(mktemp -d)
trap 'rm -rf -- "$download_dir"' EXIT

if ! command -v uv >/dev/null 2>&1; then
  uv_asset="uv-$uv_arch-unknown-linux-gnu"
  uv_archive="$download_dir/$uv_asset.tar.gz"
  download "https://github.com/astral-sh/uv/releases/download/$uv_version/$uv_asset.tar.gz" "$uv_archive"
  verify_sha256 "$uv_archive" "$uv_sha"
  tar -xf "$uv_archive" -C "$download_dir" "$uv_asset/uv"
  install -m 0755 "$download_dir/$uv_asset/uv" "$bin_dir/uv"
fi

archive="$download_dir/asta.tar.gz"
download "https://github.com/allenai/asta-plugins/archive/$ref.tar.gz" "$archive"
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

if ! command -v gh >/dev/null 2>&1; then
  gh_asset="gh_${gh_version}_linux_${arch}"
  gh_archive="$download_dir/$gh_asset.tar.gz"
  download "https://github.com/cli/cli/releases/download/v$gh_version/$gh_asset.tar.gz" "$gh_archive"
  verify_sha256 "$gh_archive" "$gh_sha"
  tar -xf "$gh_archive" -C "$download_dir" "$gh_asset/bin/gh"
  install -m 0755 "$download_dir/$gh_asset/bin/gh" "$bin_dir/gh"
fi

if [[ "$(quarto --version 2>/dev/null)" != "$QUARTO_VERSION" ]]; then
  quarto_dir="$tool_dir/quarto-$QUARTO_VERSION"
  if [[ ! -x "$quarto_dir/bin/quarto" ]]; then
    (
      staging_dir=$(mktemp -d "$tool_dir/quarto.XXXXXXXX")
      trap 'rm -rf -- "$staging_dir"' EXIT
      release_url="https://github.com/quarto-dev/quarto-cli/releases/download/v$QUARTO_VERSION"
      asset="quarto-$QUARTO_VERSION-linux-$arch.tar.gz"
      tarball="$download_dir/$asset"
      download "$release_url/$asset" "$tarball"
      if [[ "$QUARTO_VERSION" != "$default_quarto" ]]; then
        checksums="$download_dir/quarto-checksums.txt"
        download "$release_url/quarto-$QUARTO_VERSION-checksums.txt" "$checksums"
        quarto_sha=$(awk -v asset="$asset" '$2 == asset || $2 == "*" asset {print $1}' "$checksums")
      fi
      verify_sha256 "$tarball" "$quarto_sha"
      tar -xf "$tarball" -C "$staging_dir" --strip-components=1
      [[ "$("$staging_dir/bin/quarto" --version)" == "$QUARTO_VERSION" ]]
      if ! mv -nT "$staging_dir" "$quarto_dir" && [[ ! -x "$quarto_dir/bin/quarto" ]]; then
        exit 1
      fi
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
