#!/usr/bin/env bash
# Build a release bundle for the desk: the service as a wheel, its dependencies as arm64 wheels, the
# screen (screen/, built for 64-bit ARM) and the device files. Runs on a Mac, Linux or CI; nothing
# is compiled on the Pi.
#
#   bash device/build-bundle.sh            -> dist/lantern-<version>-arm64.tar.zst, and its .sha256
#
# Needs Python 3.11+, and Rust with cargo-zigbuild (screen/README.md) to build the screen, or
# SCREEN_BIN=FILE, a lantern-screen built for the Pi already. With MINISIGN_KEY set (a minisign
# secret key file), the checksums are signed too, for the update flow.
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO"
VERSION="$(sed -n 's/^version = "\(.*\)"/\1/p' pyproject.toml | head -n1)"
[ -n "$VERSION" ] || { echo "no version in pyproject.toml" >&2; exit 1; }
NAME="lantern-$VERSION-arm64"
OUT="$REPO/dist"
WORK="$(mktemp -d)"
STAGE="$WORK/$NAME"
PYTHON="${PYTHON:-python3}"
trap 'rm -rf "$WORK"' EXIT

if [ -z "${SCREEN_BIN:-}" ]; then
    echo "==> Building the screen for 64-bit ARM"
    (cd screen && cargo zigbuild --release --target aarch64-unknown-linux-gnu.2.36 --no-default-features)
    SCREEN_BIN="$REPO/screen/target/aarch64-unknown-linux-gnu/release/lantern-screen"
fi
# An ELF file for AArch64 (e_machine 183), not this computer's own build.
[ "$(od -An -tu1 -j18 -N1 "$SCREEN_BIN" 2>/dev/null | tr -d ' ')" = 183 ] ||
    { echo "$SCREEN_BIN is not a lantern-screen for 64-bit ARM" >&2; exit 1; }

echo "==> Building the service wheel"
rm -rf build  # setuptools reuses it, and would carry the last build's files into this wheel
mkdir -p "$STAGE/wheels"
"$PYTHON" -m pip wheel --quiet --no-deps --wheel-dir "$STAGE/wheels" .

echo "==> Fetching dependencies for 64-bit ARM (Python 3.13, Raspberry Pi OS Trixie)"
"$PYTHON" -m pip download --quiet --dest "$STAGE/wheels" --only-binary=:all: \
    --platform manylinux2014_aarch64 --platform manylinux_2_17_aarch64 --platform manylinux_2_28_aarch64 \
    --python-version 3.13 --implementation cp "websockets>=13,<17"

echo "==> Adding the device files"
mkdir -p "$STAGE/device"
cp -R device/console.sh device/install.sh device/touch.sh device/overlays device/systemd device/system "$STAGE/device/"
# The screen is a program of its own under the GPL (NOTICE); its source is screen/ at this version.
mkdir -p "$STAGE/screen/licences"
install -m 0755 "$SCREEN_BIN" "$STAGE/screen/lantern-screen"
cp screen/device/install.sh screen/device/lantern-screen.service screen/device/lantern-screen-use \
    screen/device/99-lantern-backlight.rules screen/device/speaker.sh screen/device/wake-models.sh "$STAGE/screen/"
cp -R screen/device/wake "$STAGE/screen/"
cp screen/LICENSE screen/fonts/*-LICENSE.txt "$STAGE/screen/licences/"
# The release key's public half, once there is one: a desk installed from this bundle then only
# takes bundles signed with it (install.sh check_signature).
if [ -f device/minisign.pub ]; then cp device/minisign.pub "$STAGE/device/"; fi
echo "$VERSION" >"$STAGE/VERSION"
SUMS="$WORK/SHA256SUMS"
(cd "$STAGE" && find . -type f -print0 | sort -z | xargs -0 sha256sum >"$SUMS")
mv "$SUMS" "$STAGE/SHA256SUMS"
if [ -n "${MINISIGN_KEY:-}" ]; then
    minisign -S -s "$MINISIGN_KEY" -m "$STAGE/SHA256SUMS" -t "lantern $VERSION"
fi

mkdir -p "$OUT"
tar --zstd -cf "$OUT/$NAME.tar.zst" -C "$WORK" "$NAME"
# What install.sh --latest checks the download against.
(cd "$OUT" && sha256sum "$NAME.tar.zst" >"$NAME.tar.zst.sha256")
echo "==> $OUT/$NAME.tar.zst ($(du -h "$OUT/$NAME.tar.zst" | cut -f1))"
