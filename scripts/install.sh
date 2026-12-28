#!/bin/sh
# YSBASE POSIX CLI Installer (macOS arm64/x64 & Linux x64/arm64)
#
# Usage:
#   curl -fsSL https://github.com/needyamin/ysbase/releases/latest/download/install.sh | sh
#
# Optional environment overrides:
#   YSBASE_VERSION=v1.8.0        Install a specific release tag (default: latest)
#   YSBASE_INSTALL_DIR=/opt/bin  Override destination bin directory
#   YSBASE_NO_MODIFY_PATH=1      Do not print PATH shell profile hints

set -eu

REPO="needyamin/ysbase"
VERSION="${YSBASE_VERSION:-latest}"
USER_INSTALL_DIR="${YSBASE_INSTALL_DIR:-}"
NO_MODIFY_PATH="${YSBASE_NO_MODIFY_PATH:-0}"

say() {
  printf '%s\n' "$*"
}

err() {
  printf 'ysbase installer error: %s\n' "$*" >&2
  exit 1
}

need_cmd() {
  command -v "$1" >/dev/null 2>&1
}

detect_os() {
  uname_s="$(uname -s)"
  case "$uname_s" in
    Darwin) printf 'macos' ;;
    Linux)  printf 'linux' ;;
    *)      err "Unsupported operating system: $uname_s (use install.ps1 on Windows)" ;;
  esac
}

detect_arch() {
  uname_m="$(uname -m)"
  case "$uname_m" in
    arm64|aarch64) printf 'arm64' ;;
    x86_64|amd64)  printf 'x64' ;;
    *)             err "Unsupported CPU architecture: $uname_m" ;;
  esac
}

download_file() {
  dl_url="$1"
  dl_out="$2"
  if need_cmd curl; then
    curl -fsSL --retry 3 --retry-delay 2 -o "$dl_out" "$dl_url"
  elif need_cmd wget; then
    wget -q -O "$dl_out" "$dl_url"
  else
    err "Either curl or wget is required to download YSBASE."
  fi
}

resolve_latest_tag() {
  if need_cmd curl; then
    eff_url="$(curl -fsSLI -o /dev/null -w '%{url_effective}' "https://github.com/$REPO/releases/latest")"
    tag="${eff_url##*/}"
    if [ -n "$tag" ] && [ "$tag" != "latest" ]; then
      printf '%s' "$tag"
      return 0
    fi
  fi
  if need_cmd wget; then
    eff_url="$(wget --max-redirect=5 --spider -S "https://github.com/$REPO/releases/latest" 2>&1 | awk '/^  Location:/{loc=$2} END{print loc}' | tr -d '\r')"
    tag="${eff_url##*/}"
    if [ -n "$tag" ] && [ "$tag" != "latest" ]; then
      printf '%s' "$tag"
      return 0
    fi
  fi
  err "Could not resolve the latest YSBASE release tag from GitHub."
}

verify_sha256() {
  v_file="$1"
  v_name="$2"
  v_sums="$3"

  expected="$(awk -v name="$v_name" '{
    f = $2;
    sub(/^\*/, "", f);
    if (f == name) { print tolower($1); exit }
  }' "$v_sums")"

  if [ -z "$expected" ]; then
    err "Checksum entry for '$v_name' not found in SHA256SUMS.txt."
  fi

  if need_cmd sha256sum; then
    actual="$(sha256sum "$v_file" | awk '{print tolower($1)}')"
  elif need_cmd shasum; then
    actual="$(shasum -a 256 "$v_file" | awk '{print tolower($1)}')"
  elif need_cmd openssl; then
    actual="$(openssl dgst -sha256 "$v_file" | awk '{print tolower($NF)}')"
  else
    err "No SHA-256 tool found (sha256sum, shasum, or openssl required)."
  fi

  if [ "$actual" != "$expected" ]; then
    err "SHA-256 mismatch for $v_name (expected $expected, got $actual)."
  fi
}

choose_install_dir() {
  if [ -n "$USER_INSTALL_DIR" ]; then
    INSTALL_DIR="$USER_INSTALL_DIR"
    USE_SUDO=0
    return 0
  fi

  if [ -d "/usr/local/bin" ] && [ -w "/usr/local/bin" ]; then
    INSTALL_DIR="/usr/local/bin"
    USE_SUDO=0
  elif [ "$(id -u)" -eq 0 ]; then
    INSTALL_DIR="/usr/local/bin"
    USE_SUDO=0
  elif need_cmd sudo; then
    INSTALL_DIR="/usr/local/bin"
    USE_SUDO=1
  else
    INSTALL_DIR="$HOME/.local/bin"
    USE_SUDO=0
  fi
}

install_binary() {
  src="$1"
  dst="$2"
  if [ "$USE_SUDO" -eq 1 ]; then
    if sudo -n mkdir -p "$(dirname "$dst")" 2>/dev/null && sudo -n cp "$src" "$dst" 2>/dev/null && sudo -n chmod 0755 "$dst" 2>/dev/null; then
      return 0
    fi
    # Fallback cleanly to user directory when passwordless sudo is unavailable.
    say "Note: Could not write to $(dirname "$dst") without sudo prompt; falling back to $HOME/.local/bin."
    INSTALL_DIR="$HOME/.local/bin"
    USE_SUDO=0
    dst="$INSTALL_DIR/$(basename "$dst")"
  fi
  mkdir -p "$(dirname "$dst")"
  cp "$src" "$dst"
  chmod 0755 "$dst"
}

main() {
  OS="$(detect_os)"
  ARCH="$(detect_arch)"

  if [ "$VERSION" = "latest" ]; then
    TAG="$(resolve_latest_tag)"
  else
    case "$VERSION" in
      v*) TAG="$VERSION" ;;
      *)  TAG="v$VERSION" ;;
    esac
  fi

  CLEAN_VER="${TAG#v}"
  ARCHIVE_NAME="ysbase-${CLEAN_VER}-${OS}-${ARCH}.tar.gz"
  BASE_URL="https://github.com/$REPO/releases/download/$TAG"

  TMP_DIR="$(mktemp -d)"
  trap 'rm -rf "$TMP_DIR"' EXIT INT TERM

  say "Downloading YSBASE $TAG ($ARCHIVE_NAME)..."
  download_file "$BASE_URL/$ARCHIVE_NAME" "$TMP_DIR/$ARCHIVE_NAME"
  download_file "$BASE_URL/SHA256SUMS.txt" "$TMP_DIR/SHA256SUMS.txt"

  verify_sha256 "$TMP_DIR/$ARCHIVE_NAME" "$ARCHIVE_NAME" "$TMP_DIR/SHA256SUMS.txt"
  say "SHA-256 verified."

  tar -xzf "$TMP_DIR/$ARCHIVE_NAME" -C "$TMP_DIR"

  choose_install_dir
  if [ ! -f "$TMP_DIR/bin/ysbased" ]; then
    err "Archive layout unexpected: bin/ysbased not found."
  fi

  install_binary "$TMP_DIR/bin/ysbased" "$INSTALL_DIR/ysbased"
  if [ -f "$TMP_DIR/bin/ysbase-console" ]; then
    install_binary "$TMP_DIR/bin/ysbase-console" "$INSTALL_DIR/ysbase-console"
  fi

  say ""
  say "Installed YSBASE $TAG to $INSTALL_DIR"
  "$INSTALL_DIR/ysbased" version
  say ""
  say "Quick start:"
  say "  ysbased serve --data-dir \"\$HOME/ysbase-data\" --allow-plaintext-loopback"
  say "  psql -h 127.0.0.1 -p 5432 -U ysbase"
  say "  ysbase-console"

  if [ "$NO_MODIFY_PATH" != "1" ]; then
    case ":${PATH}:" in
      *":${INSTALL_DIR}:"*) ;;
      *)
        say ""
        say "Add $INSTALL_DIR to your PATH:"
        say "  export PATH=\"$INSTALL_DIR:\$PATH\""
        ;;
    esac
  fi
}

main "$@"
