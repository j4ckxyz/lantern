#!/usr/bin/env bash
# The small display's touch layer on a wire of its own for each pin (the Pi's second SPI bus), with
# no soldering: loads the lantern-touch overlay, checks the kernel took it, and only then keeps it
# for every boot. The wiring is in docs/small-display.md.
#
#   sudo bash touch.sh on      load it now, and at every boot if that worked
#   sudo bash touch.sh off     not at boot any more (then reboot)
#   sudo bash touch.sh status  what is loaded, and whether the pen is on the glass
#
# If a boot ever goes wrong: put the card in a computer and delete the dtoverlay=lantern-touch
# line from config.txt on it, or copy the config.txt.touch-... backup over it.
set -euo pipefail

BOOT="${LANTERN_BOOT:-/boot/firmware}"
SYS="${LANTERN_SYS:-/sys}"
CONFIG="$BOOT/config.txt"
LINE="dtoverlay=lantern-touch"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

die() { echo "touch.sh: $*" >&2; exit 1; }

# The touch panel's name, as the kernel lists it, or nothing.
panel() {
    local name
    for name in "$SYS"/class/input/event*/device/name; do
        [ -r "$name" ] && grep -s ADS7846 "$name" && return 0
    done
    return 1
}

status() {
    local pen
    if ! panel; then
        echo "No touch panel: the driver is not loaded."
        return 1
    fi
    for pen in "$SYS"/bus/spi/devices/*/pen_down; do
        [ -r "$pen" ] || continue
        if [ "$(cat "$pen")" = 1 ]; then echo "The pen is on the glass."; else echo "The pen is not on the glass."; fi
    done
    if grep -q "^$LINE" "$CONFIG"; then echo "It loads at every boot."; else echo "It does not load at boot."; fi
}

backup() {
    local copy
    copy="$CONFIG.touch-$(date +%Y%m%d-%H%M%S)"
    cp "$CONFIG" "$copy"
    echo "config.txt is backed up as $copy"
}

on() {
    [ -f "$CONFIG" ] || die "no $CONFIG here"
    if grep -Eq '^dtoverlay=(ads7846|spi1-)' "$CONFIG"; then
        die "config.txt already has an ads7846 or spi1 line, which wants the same pins or the same panel. Take it out first."
    fi
    install -m 0644 "$HERE/overlays/lantern-touch.dtbo" "$BOOT/overlays/lantern-touch.dtbo"
    if ! panel >/dev/null; then
        # Live first, so that a line that does not work never reaches the boot files.
        dtoverlay lantern-touch || die "the kernel refused the overlay; config.txt is unchanged"
        local n
        for n in $(seq 20); do
            panel >/dev/null && break
            if [ "$n" = 20 ]; then
                dtoverlay -r lantern-touch || true
                die "no touch panel appeared; config.txt is unchanged (dmesg | grep -i ads7846)"
            fi
            sleep 0.5
        done
    fi
    if ! grep -q "^$LINE" "$CONFIG"; then
        backup
        if grep -q '^# lantern end' "$CONFIG"; then
            # In the installer's own block, where it keeps the panel's lines when run again.
            sed -i "/^# lantern end/i $LINE" "$CONFIG"
        else
            printf '\n[all]\n%s\n' "$LINE" >>"$CONFIG"
        fi
        sync
    fi
    status
}

off() {
    if grep -q "^$LINE" "$CONFIG"; then
        backup
        sed -i "/^$LINE/d" "$CONFIG"
        sync
    fi
    echo "Touch is off from the next boot: sudo reboot"
}

case "${1:-status}" in
    status) status ;;
    on|off)
        [ "$(id -u)" = 0 ] || die "run it as root (sudo bash touch.sh $1)"
        "$1"
        ;;
    *) die "on, off or status" ;;
esac
