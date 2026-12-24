#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-only
# Installs the desk's screen: the program and its arguments in /opt/lantern-screen, its unit, a udev
# rule letting the video group switch the backlight, and lantern-screen-use. The Lantern installer
# (device/install.sh) runs this from its bundle; on its own it puts a build of your own on a desk
# that has Lantern. Run as root, from a folder holding this script, the files beside it and a
# lantern-screen binary:
#
#   sudo bash install.sh [--owner USER]
#
# --owner USER  /opt/lantern-screen belongs to USER, who may then copy in new builds and change the
#               arguments without root (the screen restarts itself when they change). Default: whoever
#               owns it already, else root.
set -euo pipefail

here=$(cd "$(dirname "$0")" && pwd)
owner=
use=0
quiet=0
while [ $# -gt 0 ]; do
	case "$1" in
	--owner) owner=${2:?--owner needs a user}; shift 2 ;;
	--use-native) use=1; shift ;; # start it now too, as earlier versions of this script were told to
	--quiet) quiet=1; shift ;;
	*) echo "install.sh: $1: not an option" >&2; exit 2 ;;
	esac
done
[ "$(id -u)" = 0 ] || { echo "install.sh: run it as root (sudo bash install.sh ...)" >&2; exit 1; }
[ -d /opt/lantern/current ] || { echo "install.sh: Lantern is not installed here" >&2; exit 1; }
id kiosk >/dev/null 2>&1 || { echo "install.sh: no kiosk account (run the Lantern installer first)" >&2; exit 1; }
[ -x "$here/lantern-screen" ] || { echo "install.sh: no lantern-screen binary beside this script" >&2; exit 1; }

dest=/opt/lantern-screen
[ -n "$owner" ] || owner=$(stat -c %U "$dest" 2>/dev/null || echo root)
id "$owner" >/dev/null 2>&1 || owner=root
install -d -o "$owner" -g "$(id -gn "$owner")" -m 0755 "$dest"
install -o "$owner" -g "$(id -gn "$owner")" -m 0755 "$here/lantern-screen" "$dest/lantern-screen.new"
mv -f "$dest/lantern-screen.new" "$dest/lantern-screen"
if [ ! -e "$dest/args" ]; then
	install -o "$owner" -g "$(id -gn "$owner")" -m 0644 /dev/null "$dest/args"
	cat >"$dest/args" <<'ARGS'
# The screen's arguments (lantern-screen --help). It restarts when this file changes.
LANTERN_SCREEN_ARGS="--fb auto --restart-on-update --watch /opt/lantern-screen/args --stats 300"
ARGS
fi
install -m 0644 "$here/lantern-screen.service" /etc/systemd/system/lantern-screen.service
install -m 0644 "$here/99-lantern-backlight.rules" /etc/udev/rules.d/99-lantern-backlight.rules
install -m 0755 "$here/lantern-screen-use" /usr/local/sbin/lantern-screen-use
udevadm control --reload || true
udevadm trigger --subsystem-match=backlight --action=add || true
systemctl daemon-reload
[ "$use" = 0 ] || /usr/local/sbin/lantern-screen-use native
[ "$quiet" = 1 ] || /usr/local/sbin/lantern-screen-use status
