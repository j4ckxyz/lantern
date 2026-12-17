#!/usr/bin/env bash
# Turn a fresh Raspberry Pi OS Lite (64-bit, Trixie) into the Lantern desk.
#
#   sudo bash install.sh --bundle lantern-0.2.0-arm64.tar.zst [--rotate 90] [--no-tailscale] [--lock-ssh] [--yes]
#   sudo bash install.sh --bundle lantern-0.2.0-arm64.tar.zst --small-display [--overlay LINE]... [--yes]
#
# --rotate turns the screen: 90 or 270 is landscape, one for each way up (the default is 90);
# 0 keeps the panel's native portrait. Run again with the other value if the picture is upside down.
#
# --small-display is for a small panel instead of the Touch Display 2, such as a 2.8-inch ILI9341
# on the SPI pins: no browser, just the conversation as text (lantern-display.service). Give the
# panel's driver with --overlay, one config.txt line each time. For the 2.8-inch ILI9341 module
# wired as in docs/small-display.md:
#   --overlay dtparam=spi=on
#   --overlay dtoverlay=fbtft,spi0-0,ili9341,bgr,reset_pin=24,dc_pin=25,led_pin=18,rotate=270
#   --overlay dtoverlay=ads7846,cs=1,penirq=17,penirq_pull=2,xohms=80,pmax=255
# Without the touch layer's links, leave out the ads7846 line; a push button between GPIO 26 and
# ground (pins 37 and 39) then does what touch would, with this line:
#   --overlay dtoverlay=gpio-key,gpio=26,keycode=582,label=lantern
# (582 is a key nothing else uses; without keycode= the button would be the power key.)
# Here --rotate turns the picture in software (default 0); the driver's own rotate= is better
# where it has one. Settings: /etc/default/lantern-display.
# Run again, the installer keeps the small display and its --overlay lines unless given new ones;
# --touch-display goes back to the Touch Display 2.
#
# --no-tailscale leaves Tailscale out, for a Hermes on your home network or behind your own https
# address. Tailscale is still the easy and safe way, so it is installed unless you say otherwise.
#
# What it does, in order (each step is safe to run again):
#   1. installs cage, Chromium, Plymouth, PipeWire, emoji fonts, zram and (unless told not to) Tailscale
#      (with --small-display: no browser, splash or PipeWire, but ALSA's tools for a USB microphone)
#   2. makes two accounts: `lantern` (the service, holds the sign-in) and `kiosk` (the screen)
#   3. installs the release from the bundle into /opt/lantern/releases/<version>
#   4. sets the boot up for the Touch Display 2 (or the --overlay lines) and a quiet start
#      (config.txt and cmdline.txt are backed up first; changes sit in a marked block),
#      and turns the screen and its touch to the chosen way round
#   5. keeps logs and swap in RAM so the SD card is written as little as possible
#   6. starts the service and the screen at boot
#   7. with --lock-ssh, and only once Tailscale SSH works: turns OpenSSH off
#
# Build a bundle on your Mac or in CI with device/build-bundle.sh.

set -euo pipefail

BUNDLE=""
LOCK_SSH=0
ASSUME_YES=0
BOOT_CONFIG=1
ROTATE=""
TAILSCALE=1
SMALL=0
SCREEN_GIVEN=0
OVERLAYS=()
PREFIX=/opt/lantern
BOOT=/boot/firmware

say() { printf '\033[1m==>\033[0m %s\n' "$*"; }
warn() { printf '\033[33mwarning:\033[0m %s\n' "$*" >&2; }
die() { printf '\033[31merror:\033[0m %s\n' "$*" >&2; exit 1; }

usage() {
    awk 'NR == 1 { next } /^#/ { sub(/^# ?/, ""); print; next } { exit }' "$0"
}

while [ $# -gt 0 ]; do
    case "$1" in
        --bundle) BUNDLE="${2:-}"; shift ;;
        --rotate) ROTATE="${2:-}"; shift ;;
        --small-display) SMALL=1; SCREEN_GIVEN=1 ;;
        --touch-display) SMALL=0; SCREEN_GIVEN=1 ;;
        --overlay) OVERLAYS+=("${2:-}"); shift ;;
        --no-tailscale) TAILSCALE=0 ;;
        --lock-ssh) LOCK_SSH=1 ;;
        --no-boot-config) BOOT_CONFIG=0 ;;
        --yes|-y) ASSUME_YES=1 ;;
        -h|--help) usage; exit 0 ;;
        *) usage >&2; die "unknown option: $1" ;;
    esac
    shift
done
# Installed before with the small display: keep it, unless told which screen this time.
if [ "$SCREEN_GIVEN" = 0 ] && systemctl is-enabled --quiet lantern-display.service 2>/dev/null; then
    SMALL=1
fi
ROTATE_GIVEN=0
if [ -n "$ROTATE" ]; then ROTATE_GIVEN=1; elif [ "$SMALL" = 1 ]; then ROTATE=0; else ROTATE=90; fi
case "$ROTATE" in 0|90|180|270) ;; *) die "--rotate takes 0, 90, 180 or 270" ;; esac
if [ "${#OVERLAYS[@]}" -gt 0 ]; then
    [ "$SMALL" = 1 ] || die "--overlay goes with --small-display"
    for line in "${OVERLAYS[@]}"; do
        # One config.txt line each: an overlay or a parameter, nothing that could break the boot file.
        [[ "$line" =~ ^(dtoverlay|dtparam)=[A-Za-z0-9_.,=:-]+$ ]] ||
            die "--overlay takes one config.txt line, like dtoverlay=fbtft,spi0-0,ili9341,... (not: $line)"
    done
fi

confirm() {
    [ "$ASSUME_YES" = 1 ] && return 0
    local answer
    printf '%s [y/N] ' "$1"
    read -r answer </dev/tty || true
    case "$answer" in y|Y|yes|YES) return 0 ;; *) return 1 ;; esac
}

preflight() {
    [ "$(id -u)" -eq 0 ] || die "Run this with sudo."
    [ -n "$BUNDLE" ] && [ -f "$BUNDLE" ] || die "Give the release bundle: --bundle lantern-<version>-arm64.tar.zst"
    [ "$(uname -m)" = aarch64 ] || warn "This is $(uname -m), not 64-bit ARM; the desk is built for a Raspberry Pi 4 or 5."
    # shellcheck disable=SC1091
    . /etc/os-release
    [ "${VERSION_CODENAME:-}" = trixie ] || warn "This is ${PRETTY_NAME:-an unknown system}; the desk is tested on Raspberry Pi OS Trixie."
    [ -d "$BOOT" ] || BOOT=/boot
    say "Installing the Lantern desk on $(tr -d '\0' </proc/device-tree/model 2>/dev/null || echo 'this machine')"
}

install_packages() {
    say "Installing system packages"
    export DEBIAN_FRONTEND=noninteractive
    apt-get update -qq
    if [ "$SMALL" = 1 ]; then
        # No browser: the small display is a Python process drawing on the framebuffer.
        apt-get install -y --no-install-recommends \
            alsa-utils zram-tools python3-venv python3-pip zstd curl ca-certificates
    else
        apt-get install -y --no-install-recommends \
            cage wlr-randr chromium plymouth pipewire pipewire-pulse wireplumber fonts-noto-color-emoji \
            zram-tools python3-venv python3-pip zstd curl ca-certificates
    fi
    if [ "$TAILSCALE" = 1 ] && ! command -v tailscale >/dev/null 2>&1; then
        say "Installing Tailscale (from tailscale.com)"
        curl -fsSL https://tailscale.com/install.sh | sh
    fi
}

make_accounts() {
    say "Making the lantern and kiosk accounts"
    getent group lantern >/dev/null || groupadd --system lantern
    id lantern >/dev/null 2>&1 || useradd --system --gid lantern --home-dir /var/lib/lantern \
        --shell /usr/sbin/nologin lantern
    id kiosk >/dev/null 2>&1 || useradd --system --create-home --home-dir /home/kiosk \
        --shell /usr/sbin/nologin kiosk
    # The screen needs the display, input and sound; and the start URL, which group lantern can read.
    usermod -a -G video,render,input,audio,lantern kiosk
    install -d -m 0700 -o lantern -g lantern /var/lib/lantern
    # settings.toml lives here, for people and agents to edit (docs/configuration.md). The service
    # writes the screens' changes back into it, so the folder is its own. No secret is ever here.
    install -d -m 0755 -o lantern -g lantern /etc/lantern
    # Looks (themes/NAME.toml, named by the colours setting) and typefaces to drop in: fonts/ for
    # the touch screen (fontconfig reads it, below) and fonts/NAME/ for the small display's PSF fonts.
    install -d -m 0755 -o lantern -g lantern /etc/lantern/themes /etc/lantern/fonts
    install -d -m 0755 /etc/fonts/conf.d
    cat >/etc/fonts/conf.d/60-lantern.conf <<'EOF'
<?xml version="1.0"?>
<!DOCTYPE fontconfig SYSTEM "urn:fontconfig:fonts.dtd">
<!-- Lantern: typefaces dropped into /etc/lantern/fonts, for the font setting (docs/configuration.md). -->
<fontconfig>
  <dir>/etc/lantern/fonts</dir>
</fontconfig>
EOF
}

install_release() {
    local work version
    work="$(mktemp -d)"
    say "Unpacking $BUNDLE"
    tar --zstd -xf "$BUNDLE" -C "$work"
    local root
    root="$(find "$work" -mindepth 1 -maxdepth 1 -type d | head -n1)"
    [ -f "$root/VERSION" ] || die "That bundle has no VERSION file."
    (cd "$root" && sha256sum --quiet -c SHA256SUMS) || die "The bundle's checksums do not match; it may be damaged."
    version="$(cat "$root/VERSION")"
    local target="$PREFIX/releases/$version"
    say "Installing release $version into $target"
    rm -rf "$target"
    install -d "$PREFIX/releases"
    cp -a "$root" "$target"
    python3 -m venv "$target/venv"
    "$target/venv/bin/pip" install --quiet --no-index --find-links "$target/wheels" lantern
    chmod 0755 "$target/device/kiosk.sh" "$target/device/console.sh"
    ln -sfn "$target" "$PREFIX/current.new"
    mv -T "$PREFIX/current.new" "$PREFIX/current"
    install -m 0755 "$target/device/system/lantern-admin" /usr/local/bin/lantern
    rm -rf "$work"
    # Keep the two newest releases for rollback.
    find "$PREFIX/releases" -mindepth 1 -maxdepth 1 -type d -printf '%T@ %p\n' | sort -rn |
        tail -n +3 | cut -d' ' -f2- | xargs -r -d '\n' rm -rf
}

configure_boot() {
    [ "$BOOT_CONFIG" = 1 ] || { warn "Leaving config.txt and cmdline.txt alone (--no-boot-config)."; return; }
    local config="$BOOT/config.txt" cmdline="$BOOT/cmdline.txt" stamp
    stamp="$(date +%Y%m%d-%H%M%S)"
    local screen="the Touch Display 2" panel=("dtoverlay=vc4-kms-dsi-ili9881-5inch")
    if [ "$SMALL" = 1 ]; then
        screen="the small display"
        panel=("${OVERLAYS[@]}")
        if [ "${#panel[@]}" -eq 0 ]; then
            # Run again without --overlay: keep the panel's lines from last time.
            mapfile -t panel < <(sed -n '/^# lantern begin/,/^# lantern end/p' "$config" |
                grep -E '^(dtoverlay|dtparam)=' | grep -v '^dtoverlay=vc4-kms-' || true)
        fi
        [ "${#panel[@]}" -gt 0 ] ||
            warn "No --overlay given, so the small panel's driver is not set up. See docs/small-display.md."
    fi
    say "Setting up the boot for $screen and a quiet start (backups: *.lantern-$stamp)"
    cp "$config" "$config.lantern-$stamp"
    cp "$cmdline" "$cmdline.lantern-$stamp"
    # One marked block in config.txt, replaced on every run.
    sed -i '/^# lantern begin/,/^# lantern end/d' "$config"
    local kms=""
    grep -q '^dtoverlay=vc4-kms-v3d' "$config" || kms="dtoverlay=vc4-kms-v3d"
    local block
    block="$(printf '%s\n' "# lantern begin (managed by the Lantern installer; edit outside this block)" "[all]" \
        $kms "${panel[@]}" "disable_splash=1" "# lantern end")"
    printf '%s\n' "$block" >>"$config"
    # cmdline.txt is one line: hide boot text on the screen (kernel messages go to tty3) and repair
    # the filesystem by itself after a power cut.
    local line
    line="$(tr -d '\n' <"$cmdline")"
    line="$(echo "$line" | sed -E 's/(^| )console=tty1( |$)/\1console=tty3\2/')"
    local tokens=(quiet splash loglevel=3 logo.nologo vt.global_cursor_default=0 consoleblank=0
                  plymouth.ignore-serial-consoles fsck.repair=yes)
    if [ "$SMALL" = 1 ]; then
        # No Plymouth, so no splash; take away a Touch Display 2 install's splash tokens.
        tokens=(quiet loglevel=3 logo.nologo vt.global_cursor_default=0 consoleblank=0 fsck.repair=yes)
        local words kept=() word
        read -ra words <<<"$line"
        for word in "${words[@]}"; do
            case "$word" in splash|plymouth.ignore-serial-consoles) ;; *) kept+=("$word") ;; esac
        done
        line="${kept[*]}"
    fi
    for token in "${tokens[@]}"; do
        case " $line " in *" $token "*) ;; *) line="$line $token" ;; esac
    done
    echo "$line" >"$cmdline"
}

configure_small_display() {
    local settings=/etc/default/lantern-display
    if [ ! -f "$settings" ]; then
        say "Writing the small display's settings to $settings"
        install -m 0644 "$PREFIX/current/device/system/lantern-display.default" "$settings"
    fi
    [ "$ROTATE_GIVEN" = 1 ] || return 0
    say "Turning the small display's picture to $ROTATE degrees"
    if grep -q '^LANTERN_DISPLAY_ROTATE=' "$settings"; then
        sed -i "s/^LANTERN_DISPLAY_ROTATE=.*/LANTERN_DISPLAY_ROTATE=$ROTATE/" "$settings"
    else
        echo "LANTERN_DISPLAY_ROTATE=$ROTATE" >>"$settings"
    fi
    # Once the desk has made settings.toml, its [display] section wins over the line above.
    local toml=/etc/lantern/settings.toml
    if [ -f "$toml" ] && grep -Eq '^#? *display_rotate *=' "$toml"; then
        sed -Ei "s/^#? *display_rotate *=.*/display_rotate = $ROTATE/" "$toml"
    fi
}

configure_display() {
    [ "$SMALL" = 1 ] && { configure_small_display; return; }
    say "Turning the screen to $ROTATE degrees ($( [ "$ROTATE" = 0 ] || [ "$ROTATE" = 180 ] && echo portrait || echo landscape))"
    # The kiosk reads this at start and turns the output inside cage (kiosk.sh).
    printf '%s\n' "# The desk's screen orientation, read by the kiosk at start. 90 and 270 are landscape" \
        "# (one for each way up), 0 is the panel's native portrait. Set by install.sh --rotate." \
        "ROTATE=$ROTATE" >/etc/lantern/display
    # Touch must turn with the picture: libinput reads this matrix for any touchscreen.
    local matrix
    case "$ROTATE" in
        0) matrix="1 0 0 0 1 0" ;;
        90) matrix="0 -1 1 1 0 0" ;;
        180) matrix="-1 0 1 0 -1 1" ;;
        270) matrix="0 1 0 -1 0 1" ;;
    esac
    printf '%s\n' "# Turns touch to match the screen (install.sh --rotate $ROTATE)." \
        "ENV{ID_INPUT_TOUCHSCREEN}==\"1\", ENV{LIBINPUT_CALIBRATION_MATRIX}=\"$matrix\"" \
        >/etc/udev/rules.d/90-lantern-touch.rules
    udevadm control --reload 2>/dev/null || true
    udevadm trigger --subsystem-match=input 2>/dev/null || true
}

install_splash() {
    [ "$SMALL" = 1 ] && return 0
    say "Installing the boot splash"
    install -d /usr/share/plymouth/themes/lantern
    install -m 0644 "$PREFIX/current/device/plymouth/lantern/"* /usr/share/plymouth/themes/lantern/
    plymouth-set-default-theme -R lantern >/dev/null
}

harden_storage() {
    say "Keeping logs and swap in RAM"
    install -d /etc/systemd/journald.conf.d
    install -m 0644 "$PREFIX/current/device/system/journald.conf.d/lantern.conf" /etc/systemd/journald.conf.d/
    install -m 0644 "$PREFIX/current/device/system/zramswap" /etc/default/zramswap
    if systemctl list-unit-files dphys-swapfile.service >/dev/null 2>&1; then
        systemctl disable --now dphys-swapfile.service 2>/dev/null || true
        dphys-swapfile swapoff 2>/dev/null || true
        rm -f /var/swap
    fi
    systemctl enable --now zramswap.service 2>/dev/null || warn "zram swap did not start; check: systemctl status zramswap"
    # noatime: reading a file no longer writes to the card.
    if ! grep -q noatime < <(awk '$2 == "/" {print $4}' /etc/fstab); then
        sed -i -E '/^[^#]\S+\s+\/\s/ s/(\s+\S+\s+)(defaults)/\1\2,noatime/' /etc/fstab
    fi
    # Updates are the desk's own business; no background apt runs that write to the card.
    systemctl disable --now apt-daily.timer apt-daily-upgrade.timer man-db.timer 2>/dev/null || true
    systemctl restart systemd-journald || warn "The journal did not restart; the RAM-only log setting applies from the next boot."
}

install_units() {
    say "Starting the service and the screen at boot"
    local unit
    for unit in lantern.service lantern-kiosk.service lantern-display.service; do
        install -m 0644 "$PREFIX/current/device/systemd/$unit" /etc/systemd/system/
    done
    systemctl daemon-reload
    # No console login on a screen either way; the desk is reached over SSH.
    systemctl mask getty@tty1.service >/dev/null 2>&1 || true
    if [ "$SMALL" = 1 ]; then
        # No graphical session: the display draws on the framebuffer itself, and takes the console
        # off the panel when the two would share one (console.sh).
        systemctl disable --now lantern-kiosk.service >/dev/null 2>&1 || true
        systemctl set-default multi-user.target >/dev/null
        systemctl enable lantern.service lantern-display.service >/dev/null
        systemctl restart lantern.service lantern-display.service
        return
    fi
    systemctl disable --now lantern-display.service >/dev/null 2>&1 || true
    systemctl set-default graphical.target >/dev/null
    systemctl enable lantern.service lantern-kiosk.service >/dev/null
    systemctl restart lantern.service
}

lock_ssh() {
    [ "$LOCK_SSH" = 1 ] || return 0
    # grep reads from a process substitution, not a pipe: under pipefail, grep -q quitting early
    # could make a pipe's writer fail and the test come out false (ShellCheck SC2337).
    if grep -q '"BackendState": *"Running"' < <(tailscale status --json 2>/dev/null) &&
       grep -q '"RunSSH": *true' < <(tailscale debug prefs 2>/dev/null); then
        if confirm "Tailscale SSH is on. Turn OpenSSH off, so the desk is reachable only over Tailscale?"; then
            systemctl disable --now ssh.service ssh.socket 2>/dev/null || true
            say "OpenSSH is off. Reach the desk with: ssh <user>@<desk's tailnet name>"
        fi
    else
        warn "Not turning OpenSSH off: Tailscale SSH is not running yet. First run: sudo tailscale up --ssh"
    fi
}

main() {
    preflight
    install_packages
    make_accounts
    install_release
    configure_boot
    configure_display
    install_splash
    harden_storage
    install_units
    lock_ssh
    say "Done. Version $(cat "$PREFIX/current/VERSION") is installed."
    printf '\nNext:\n'
    if [ "$TAILSCALE" = 1 ]; then
        echo "  1. If you have not yet: sudo tailscale up --ssh     (approve the device in your tailnet)"
    else
        echo "  1. Tailscale is left out: the desk reaches Hermes over your network or its https address."
    fi
    if [ "$SMALL" = 1 ]; then
        cat <<'NEXT'
  2. Reboot: sudo reboot. The small display says what to do next. Give the desk your Hermes
     address here: lantern setup hermes.<your-tailnet>.ts.net
     (or run lantern pair and do it from your phone). Then try: lantern send hello
  3. With a touch panel: lantern display --calibrate, then press the three targets. Without
     one, a button on the header, a USB keyboard or a mouse does the same (no setup needed).
  4. Voice messages (hold the screen, the button or Space, and speak) need a USB microphone and
     an OpenRouter key: lantern stt-key, then paste the key when asked. Try it with: lantern talk
  5. Nothing on the panel? lantern display --list shows the framebuffers, touch panel, keys and
     microphone the desk can see, and docs/small-display.md has the rest.
NEXT
        return
    fi
    cat <<'EOF'
  2. Reboot: sudo reboot. The desk starts into its setup screen. Type your Hermes address and
     sign in there, or tap "Use your phone instead" and do it from your phone.
     Or here: lantern setup hermes.<your-tailnet>.ts.net
  3. Later, to keep OpenSSH off the network (Tailscale SSH only): sudo bash install.sh --bundle ... --lock-ssh
EOF
}

main
