#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
# Replies read aloud on a Bluetooth speaker, for a desk with the native screen. Run as root:
#
#   sudo bash speaker.sh ADDRESS     the speaker, already paired (bluetoothctl devices Paired)
#   sudo bash speaker.sh --undo      as it was before
#
# It installs BlueALSA (bluez-alsa-utils), which lets ALSA play to a Bluetooth speaker with no
# desktop session, and lets it play only: other devices can't send the desk sound, and the
# speaker's own microphone stays off. lantern-speaker.service connects to the speaker at boot and
# when it comes back. settings.toml gets `speaker` and `read_aloud`. Keyboards and microphones are
# not touched.
set -euo pipefail

settings=${LANTERN_CONFIG:-/etc/lantern}/settings.toml
unit=/etc/systemd/system/lantern-speaker.service
helper=/usr/local/sbin/lantern-speaker
dropin=/etc/systemd/system/bluealsa.service.d/lantern.conf
ours=/var/lib/lantern-speaker.installed # there when this script installed BlueALSA

# set_settings KEY=TOML-VALUE...: each on a line of its own in [sound], every other line kept. An
# empty value takes the key out. The file keeps its owner and mode, and is only replaced by one
# that still reads as TOML.
set_settings() {
	python3 -I - "$settings" "$@" <<'PY'
import os, re, sys, tomllib
path, changes = sys.argv[1], dict(a.split("=", 1) for a in sys.argv[2:])
lines = open(path, encoding="utf-8").read().splitlines() if os.path.exists(path) else []
lines = [l for l in lines if not re.match(r"\s*(%s)\s*=" % "|".join(changes), l)]
new = [f"{k} = {v}" for k, v in changes.items() if v]
at = next((i for i, l in enumerate(lines) if re.match(r"\s*\[sound\]", l)), None)
if new and at is None:
    lines += ["", "[sound]"]
    at = len(lines) - 1
if new:
    lines[at + 1:at + 1] = new
text = "\n".join(lines) + "\n"
tomllib.loads(text)
with open(path + ".new", "w", encoding="utf-8") as f:
    f.write(text)
if os.path.exists(path):
    st = os.stat(path)
    os.chown(path + ".new", st.st_uid, st.st_gid)
    os.chmod(path + ".new", st.st_mode & 0o7777)
else:
    os.chmod(path + ".new", 0o644)
os.replace(path + ".new", path)
PY
}

# Two soft notes as raw sound: signed 16-bit, 24 kHz, one channel.
chime() {
	python3 -I -c '
import math, struct, sys
r = 24000
out = [0] * (r // 2)
for f in (587, 880):
    out += [int(5000 * math.exp(-5 * i / r) * math.sin(2 * math.pi * f * i / r)) for i in range(r // 2)]
sys.stdout.buffer.write(struct.pack("<%dh" % len(out), *out))'
}

case "${1:-}" in
--undo) address= ;;
*) address=${1:?usage: sudo bash speaker.sh ADDRESS | --undo} ;;
esac
[ "$(id -u)" = 0 ] || { echo "speaker.sh: run it as root (sudo bash speaker.sh ...)" >&2; exit 1; }

if [ -z "$address" ]; then
	[ ! -e "$settings" ] || set_settings speaker= read_aloud=false
	systemctl disable --now lantern-speaker.service 2>/dev/null || true
	rm -f "$unit" "$helper" "$dropin"
	rmdir "$(dirname "$dropin")" 2>/dev/null || true
	if [ -e "$ours" ]; then
		DEBIAN_FRONTEND=noninteractive apt-get purge -y -q bluez-alsa-utils libasound2-plugin-bluez
		rm -f "$ours"
	fi
	systemctl daemon-reload
	echo "Replies are silent again. The speaker is still paired."
	exit 0
fi

[[ $address =~ ^([0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}$ ]] || { echo "speaker.sh: $address is not a Bluetooth address" >&2; exit 2; }
address=${address^^}
bluetoothctl info "$address" | grep -q 'Paired: yes' || {
	echo "speaker.sh: $address is not paired yet: bluetoothctl pair $address" >&2
	exit 1
}

if ! dpkg-query -W -f='${Status}' bluez-alsa-utils 2>/dev/null | grep -q 'ok installed'; then
	apt-get update -q
	DEBIAN_FRONTEND=noninteractive apt-get install -y -q --no-install-recommends bluez-alsa-utils
	touch "$ours"
fi
# Its player would send sound from other devices to the desk. The desk only ever plays.
systemctl disable --now bluealsa-aplay.service 2>/dev/null || true
daemon=$(command -v bluealsa || command -v bluealsad)
install -d "$(dirname "$dropin")"
cat >"$dropin" <<CONF
# From Lantern (screen/device/speaker.sh): play to a speaker, nothing else. The stream stays open a
# few seconds between replies, so the start of the next is not lost.
[Service]
ExecStart=
ExecStart=$daemon -S --keep-alive=5 -p a2dp-source
CONF

cat >"$helper" <<'SH'
#!/bin/sh
# Keeps the desk connected to its Bluetooth speaker (screen/device/speaker.sh). Tries every half
# minute, then less and less often, down to every 5 minutes, while the speaker is off or away. Most
# speakers also reconnect by themselves when switched on.
wait=30
while :; do
	if bluetoothctl info "$1" | grep -q 'Connected: yes'; then
		wait=30
	elif timeout 20 bluetoothctl connect "$1" >/dev/null 2>&1; then
		echo "connected to $1"
		wait=30
	else
		wait=$((wait * 2 > 300 ? 300 : wait * 2))
	fi
	sleep "$wait"
done
SH
chmod 0755 "$helper"
cat >"$unit" <<CONF
[Unit]
Description=Lantern: stay connected to the Bluetooth speaker
After=bluetooth.service bluealsa.service
Wants=bluealsa.service

[Service]
ExecStart=$helper $address
Restart=always
RestartSec=10
NoNewPrivileges=yes
ProtectSystem=strict
ProtectHome=yes
PrivateTmp=yes
PrivateDevices=yes
RestrictAddressFamilies=AF_UNIX

[Install]
WantedBy=multi-user.target
CONF

systemctl daemon-reload
systemctl restart bluealsa.service
bluetoothctl trust "$address" >/dev/null
echo "Connecting to $address"
for try in 1 2 3; do
	if timeout 20 bluetoothctl connect "$address" >/dev/null 2>&1; then
		break
	fi
	[ "$try" = 3 ] || sleep 3
done
systemctl enable -q lantern-speaker.service
systemctl restart lantern-speaker.service

device="bluealsa:DEV=$address,PROFILE=a2dp"
set_settings "speaker=\"$device\"" read_aloud=true

# As the screen's own account, so this proves the screen can play too.
sleep 1
if chime | timeout 20 runuser -u kiosk -g kiosk -G audio -- aplay -q -D "$device" -f S16_LE -r 24000 -c 1 -t raw; then
	echo "Done: you should have heard two notes. Answers to what you ask at the desk are now read out."
else
	echo "Set up, but the speaker did not play. Switch it on and wait half a minute; if it stays" >&2
	echo "quiet: systemctl status bluealsa lantern-speaker" >&2
	exit 1
fi
