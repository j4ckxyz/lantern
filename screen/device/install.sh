#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-only
# Installs the native screen beside the text display on a desk that has Lantern (install.sh
# --small-display), without replacing anything: the program and its arguments in
# /opt/lantern-screen, its unit, a udev rule letting the video group switch the backlight, and
# lantern-screen-use to switch between the screens. Run as root, from a folder holding this script,
# the files beside it and a lantern-screen binary:
#
#   sudo bash install.sh [--owner USER] [--use-native]
#
# --owner USER  /opt/lantern-screen belongs to USER, who may then copy in new builds and change the
#               arguments without root (the screen restarts itself when they change). Default root.
# --use-native  switch to the native screen once installed (until the next reboot).
set -euo pipefail

here=$(cd "$(dirname "$0")" && pwd)
owner=root
use=0
while [ $# -gt 0 ]; do
	case "$1" in
	--owner) owner=${2:?--owner needs a user}; shift 2 ;;
	--use-native) use=1; shift ;;
	*) echo "install.sh: $1: not an option" >&2; exit 2 ;;
	esac
done
[ "$(id -u)" = 0 ] || { echo "install.sh: run it as root (sudo bash install.sh ...)" >&2; exit 1; }
[ -d /opt/lantern/current ] || { echo "install.sh: Lantern is not installed here" >&2; exit 1; }
id kiosk >/dev/null 2>&1 || { echo "install.sh: no kiosk account (install Lantern with --small-display)" >&2; exit 1; }
[ -x "$here/lantern-screen" ] || { echo "install.sh: no lantern-screen binary beside this script" >&2; exit 1; }
id "$owner" >/dev/null

dest=/opt/lantern-screen
install -d -o "$owner" -g "$(id -gn "$owner")" -m 0755 "$dest"
install -o "$owner" -g "$(id -gn "$owner")" -m 0755 "$here/lantern-screen" "$dest/lantern-screen.new"
mv -f "$dest/lantern-screen.new" "$dest/lantern-screen"
if [ ! -e "$dest/args" ]; then
	install -o "$owner" -g "$(id -gn "$owner")" -m 0644 /dev/null "$dest/args"
	cat >"$dest/args" <<'ARGS'
# The native screen's arguments (lantern-screen --help). It restarts when this file changes.
LANTERN_SCREEN_ARGS="--fb auto --restart-on-update --watch /opt/lantern-screen/args --stats 300"
ARGS
fi
install -m 0644 "$here/lantern-screen.service" /etc/systemd/system/lantern-screen.service
install -m 0644 "$here/99-lantern-backlight.rules" /etc/udev/rules.d/99-lantern-backlight.rules
install -m 0755 "$here/lantern-screen-use" /usr/local/sbin/lantern-screen-use
udevadm control --reload
udevadm trigger --subsystem-match=backlight --action=add
systemctl daemon-reload
echo "Installed. The text display is still the one that starts at boot."
if [ "$use" = 1 ]; then
	/usr/local/sbin/lantern-screen-use native
else
	/usr/local/sbin/lantern-screen-use status
fi
