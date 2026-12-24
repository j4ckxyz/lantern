#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
# The screen's screenshot tour: starts the stand-in Hermes and the real service in a
# throwaway home, then runs lantern-screen headless through a conversation at each size.
#
#   screen/shots.sh OUT_DIR ["320x240 --depth 16" "1280x720 --scale 2" ...]
#
# Needs the Python dev environment (make setup) and a release build (make screen). It uses the
# development ports, 9119 and 8765, so stop `make fake` and `make dev` first, or give it others:
# SHOTS_HERMES_PORT, SHOTS_PORT and LANTERN_MCP_PORT.
set -euo pipefail

root=$(cd "$(dirname "$0")/.." && pwd)
out=${1:?usage: screen/shots.sh OUT_DIR [SIZE...]}
shift
sizes=("$@")
if [ ${#sizes[@]} -eq 0 ]; then
	sizes=("320x240 --depth 16" "240x320 --depth 16" "1280x720 --scale 2" "720x1280 --scale 2")
fi
py=${PY:-$root/.venv/bin/python}
hermes_port=${SHOTS_HERMES_PORT:-9119}
port=${SHOTS_PORT:-8765}
bin=${SCREEN_BIN:-$root/screen/target/release/lantern-screen}

# Unix socket paths are short, so the home is too.
home=$(mktemp -d /tmp/lshot.XXXXXX)
pids=()
cleanup() {
	if [ ${#pids[@]} -gt 0 ]; then
		kill "${pids[@]}" 2>/dev/null || true
		wait "${pids[@]}" 2>/dev/null || true
	fi
	rm -rf "$home"
}
trap cleanup EXIT

wait_for() {
	for _ in $(seq 100); do
		curl -s -o /dev/null "$1" && return 0
		sleep 0.2
	done
	echo "nothing answered at $1" >&2
	return 1
}

# A bright picture for behind the chat: sky, sun, sand and a hard black and white edge.
mkdir "$home/pictures"
"$py" - "$home/pictures/tour.png" <<'PY'
import struct, sys, zlib
w, h, rows = 640, 480, b""
for y in range(h):
    row = bytearray(b"\0")
    for x in range(w):
        if (x - 470) ** 2 + (y - 120) ** 2 < 4900:
            row += b"\xff\xf6\xd0"
        elif y > 330:
            row += b"\xff\xff\xff" if (x // 40 + y // 40) % 2 else b"\x10\x10\x10"
        else:
            row += bytes((90 + y // 3, 170 + y // 6, 255))
    rows += bytes(row)
def chunk(kind, data):
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
open(sys.argv[1], "wb").write(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
                              + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))
PY

"$py" -m lantern fakehermes --port "$hermes_port" >"$home/fake.log" 2>&1 &
pids+=($!)
wait_for "http://127.0.0.1:$hermes_port/"
LANTERN_HOME=$home LANTERN_PASSWORD=pw "$py" -m lantern setup "http://127.0.0.1:$hermes_port" --username ada >"$home/setup.log" 2>&1
# Hermes is on this machine, with or without Tailscale.
LANTERN_MCP_HOST=127.0.0.1 LANTERN_HOME=$home "$py" -m lantern run --dev --port "$port" >"$home/service.log" 2>&1 &
pids+=($!)
wait_for "http://127.0.0.1:$port/?t=dev"

mkdir -p "$out"
for size in "${sizes[@]}"; do
	# shellcheck disable=SC2086 # each size carries its own options
	"$bin" --url "ws://127.0.0.1:$port/ws?t=dev" --headless $size --shots "$out" --clock 09:41 ||
		{ tail -n 20 "$home/service.log" >&2; exit 1; }
done
