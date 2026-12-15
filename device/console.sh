#!/bin/sh
# The text console and the small display must not draw on the same framebuffer. Run as root by
# lantern-display.service: `release` before the display starts, `restore` after it stops.
#
# The console is taken off only when the display's panel is the console's framebuffer (fb0: an
# HDMI or DSI screen, or an SPI panel on a Pi with no other display output). An SPI panel beside
# fb0, such as an ILI9341 module on /dev/fb1, leaves the console where it is.
set -eu

LANTERN="${LANTERN:-/opt/lantern/current/venv/bin/lantern}"
case "${1:-}" in
    release) bind=0 ;;
    restore) bind=1 ;;
    *) echo "usage: console.sh release|restore" >&2; exit 2 ;;
esac

if [ "$bind" = 0 ]; then
    panel="$("$LANTERN" display --which 2>/dev/null || true)"
    [ "$panel" = /dev/fb0 ] || exit 0
fi
for con in /sys/class/vtconsole/vtcon*; do
    [ -w "$con/bind" ] || continue
    case "$(cat "$con/name")" in
        *"frame buffer"*) echo "$bind" >"$con/bind" ;;
    esac
done
