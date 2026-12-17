#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
# Try the native screen on a desk without going near its Hermes: runs the stand-in Hermes, a
# stand-in OpenRouter and the service here, in a throwaway home, and opens an SSH tunnel so the
# desk reaches that service at 127.0.0.1:18765. Messages, approvals and voice messages sent from
# the desk then go to the stand-ins, never to the desk's own Hermes (AGENTS.md rule 6).
#
#   screen/device/try.sh pi@desk.local [ssh options...]
#
# On the desk, point the native screen at the tunnel (screen/device/README.md):
#   LANTERN_SCREEN_ARGS="--fb auto --url ws://127.0.0.1:18765/ws?t=dev ..."
# Ctrl+C stops everything here; the desk's screen then waits for its service again.
#
# Needs the Python dev environment (make setup). Uses ports 9119, 9120 and 8765 here, so stop
# `make fake` and `make dev` first.
set -euo pipefail

root=$(cd "$(dirname "$0")/../.." && pwd)
host=${1:?usage: screen/device/try.sh USER@DESK [ssh options...]}
shift
py=${PY:-$root/.venv/bin/python}
home=$(mktemp -d /tmp/ltry.XXXXXX)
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

"$py" -m lantern fakehermes --port 9119 >"$home/fake.log" 2>&1 &
pids+=($!)
"$py" "$root/screen/device/stand-in-openrouter.py" 9120 &
pids+=($!)
wait_for http://127.0.0.1:9119/
LANTERN_HOME=$home LANTERN_PASSWORD=pw "$py" -m lantern setup http://127.0.0.1:9119 --username ada >"$home/setup.log" 2>&1
echo "sk-or-stand-in" | LANTERN_HOME=$home "$py" -m lantern stt-key >/dev/null
LANTERN_HOME=$home LANTERN_OPENROUTER_URL=http://127.0.0.1:9120/api/v1 "$py" -m lantern run --dev >"$home/service.log" 2>&1 &
pids+=($!)
wait_for "http://127.0.0.1:8765/?t=dev"
echo "The stand-ins are up; the service's log is $home/service.log"
echo "Tunnel to $host: the desk reaches this service at ws://127.0.0.1:18765/ws?t=dev (Ctrl+C to stop)"
ssh -N -o ExitOnForwardFailure=yes -o ServerAliveInterval=15 -R 18765:127.0.0.1:8765 "$@" "$host"
