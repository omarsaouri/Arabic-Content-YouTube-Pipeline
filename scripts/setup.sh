#!/usr/bin/env bash
set -Eeuo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
source "$PROJECT_DIR/scripts/toolchain.sh"
if [ "$PROJECT_DIR" != "$PROJECT_ROOT" ] && [ "$TOOLCHAIN" = "$SHARED_TOOLCHAIN" ] \
        && [ -x "$TOOLCHAIN/bin/python" ]; then
    "$PROJECT_DIR/scripts/doctor.sh" --offline
    exit 0
fi
# Bootstrap only a local prefix if the shared one is inaccessible; never
# install packages into a prefix another worktree may be using.
if [ ! -x "$TOOLCHAIN/bin/python" ]; then
    TOOLCHAIN="$PROJECT_DIR/.toolchain"
fi
BOOTSTRAP="$PROJECT_DIR/.toolchain-bootstrap"
MAMBA="$BOOTSTRAP/bin/micromamba"

case "$TOOLCHAIN" in
    "$PROJECT_DIR"/.toolchain) ;;
    *) echo "FAIL: TOOLCHAIN must be inside this worktree's .toolchain" >&2; exit 2 ;;
esac
if [ ! -x "$MAMBA" ]; then
    mkdir -p "$BOOTSTRAP"
    archive="$BOOTSTRAP/micromamba.tar.bz2"
    # Versioned bootstrap; conda packages below are pinned separately.
    curl --fail --location --retry 2 --max-time 120 \
        https://micro.mamba.pm/api/micromamba/osx-arm64/2.5.0 --output "$archive"
    tar -xjf "$archive" -C "$BOOTSTRAP" bin/micromamba
    chmod +x "$MAMBA"
fi
mkdir -p "$BOOTSTRAP/home" "$BOOTSTRAP/cache"
export MAMBA_ROOT_PREFIX="$BOOTSTRAP/root"
if [ ! -x "$TOOLCHAIN/bin/python" ]; then
    HOME="$BOOTSTRAP/home" XDG_CACHE_HOME="$BOOTSTRAP/cache" "$MAMBA" create \
        --yes --override-channels -c conda-forge -p "$TOOLCHAIN" \
        'python=3.12.16' 'pip=25.3' 'ffmpeg=7.1.1'
fi
"$TOOLCHAIN/bin/python" -m pip install --disable-pip-version-check \
    --requirement "$PROJECT_DIR/requirements.txt"
TOOLCHAIN="$TOOLCHAIN" "$PROJECT_DIR/scripts/doctor.sh" --offline
