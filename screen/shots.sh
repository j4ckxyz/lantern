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

mkdir -p "$out"
out=$(cd "$out" && pwd)
cd "$root"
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

"$py" -m lantern fakehermes --port "$hermes_port" >"$home/fake.log" 2>&1 &
pids+=($!)
wait_for "http://127.0.0.1:$hermes_port/"
LANTERN_HOME=$home LANTERN_PASSWORD=pw "$py" -m lantern setup "http://127.0.0.1:$hermes_port" --username ada >"$home/setup.log" 2>&1
# A widget from a file, with a month behind it, for the lock screen's pages: the tour moves it into
# place when it gets there.
"$py" - "$home" <<'EOF'
import datetime, json, math, pathlib, sys
home = pathlib.Path(sys.argv[1])
layout = json.loads(pathlib.Path("examples/widgets/bluesky.json").read_text())["layout"]
(home / "followers.json").write_text(json.dumps(
    {"title": "Followers", "layout": layout, "data": {"followers": 1284}}))
today = datetime.date.today()
rows = []
for ago in range(29, 0, -1):
    value = round(1278 - ago * 6 - 14 * math.sin(ago / 3))
    rows.append([str(today - datetime.timedelta(days=ago)), value, value])
rows[-1][2] = 1278
(home / "widget-days.json").write_text(json.dumps({"file-followers": {"followers": {"from": "", "days": rows}}}))
EOF
# Mini apps for the home screen: two of the examples, and a lamp that keeps its own values.
mkdir -p "$home/apps"
cp examples/apps/ask-hermes.json examples/apps/counter.json "$home/apps/"
cat >"$home/apps/bedroom.json" <<'EOF'
{
  "title": "Bedroom", "icon": "bulb", "style": { "accent": "#ffc861" },
  "data": { "state": "on", "brightness": 145 },
  "layout": [
    { "type": "stat", "icon": "bulb", "value": "{state}", "caption": "Bedroom light" },
    { "type": "slider", "label": "Brightness", "value": "{brightness}", "min": 0, "max": 255, "step": 5,
      "do": { "set": { "brightness": "{value}" } } },
    { "type": "button", "label": "On or off", "icon": "power", "on": "{state}", "do": { "set": { "state": "off" } } }
  ]
}
EOF
export SHOTS_HOME=$home
LANTERN_HOME=$home "$py" -m lantern run --dev --port "$port" >"$home/service.log" 2>&1 &
pids+=($!)
wait_for "http://127.0.0.1:$port/?t=dev"

for size in "${sizes[@]}"; do
	# shellcheck disable=SC2086 # each size carries its own options
	"$bin" --url "ws://127.0.0.1:$port/ws?t=dev" --headless $size --shots "$out" --clock 09:41 ||
		{ tail -n 20 "$home/service.log" >&2; exit 1; }
done
