#!/bin/sh
# The text console and the desk's screen must not draw on the same framebuffer. Run as root by
# lantern-screen.service: `release` before the screen starts, `restore` after it stops.
#
# The console is taken off only when the screen's panel is the console's framebuffer (fb0: an SPI
# panel on a Pi with no other display output). An SPI panel beside fb0, such as an ILI9341 module
# on /dev/fb1, leaves the console where it is.
set -eu

SYS="${LANTERN_SYS:-/sys}"
SETTINGS="${LANTERN_CONFIG:-/etc/lantern}/settings.toml"
case "${1:-}" in
    release) bind=0 ;;
    restore) bind=1 ;;
    *) echo "usage: console.sh release|restore" >&2; exit 2 ;;
esac

# The panel's framebuffer, chosen as the screen chooses it (find_fb in screen/src/platform.rs):
# display_fb, a device or a driver's name, else the first fbtft panel (fb_...), else the first.
panel() {
    want="$(sed -n 's/^[[:space:]]*display_fb[[:space:]]*=[[:space:]]*["'"'"']\([^"'"'"']*\)["'"'"'].*/\1/p' "$SETTINGS" 2>/dev/null | head -n1)"
    case "$want" in /*) echo "$want"; return ;; esac
    first=""
    for n in 0 1 2 3 4 5 6 7; do
        [ -r "$SYS/class/graphics/fb$n/name" ] || continue
        name="$(cat "$SYS/class/graphics/fb$n/name")"
        if [ -n "$want" ]; then
            if [ "$name" = "$want" ]; then echo "/dev/fb$n"; return; fi
            continue
        fi
        case "$name" in fb_*) echo "/dev/fb$n"; return ;; esac
        [ -n "$first" ] || first="/dev/fb$n"
    done
    echo "$first"
}

if [ "$bind" = 0 ]; then
    [ "$(panel)" = /dev/fb0 ] || exit 0
fi
for con in "$SYS"/class/vtconsole/vtcon*; do
    [ -w "$con/bind" ] || continue
    case "$(cat "$con/name")" in
        *"frame buffer"*) echo "$bind" >"$con/bind" ;;
    esac
done
