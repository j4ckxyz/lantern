# The native screen on a desk

What puts `lantern-screen` on a desk that already has Lantern with the small display
(`install.sh --small-display`), **beside** the text display rather than instead of it. Nothing of
Lantern's own is changed: the text display stays the screen that starts at boot until you choose
otherwise, and one command switches back.

| File | What it is |
|---|---|
| `install.sh` | Installs the program in `/opt/lantern-screen`, its unit, the backlight rule and `lantern-screen-use`. Run as root |
| `lantern-screen.service` | The unit: the `kiosk` account, as for the text display; one screen at a time; the text display back if it keeps failing |
| `99-lantern-backlight.rules` | Lets the `video` group switch the panel's backlight, which the kernel leaves to root |
| `lantern-screen-use` | Switches between the screens: `native`, `native --boot`, `text`, `status` |
| `wake-models.sh` | Puts the wake word's models in `/opt/lantern-screen/wake`: the ones in `wake/`, and the rest downloaded and checked (docs/configuration.md, "The wake word") |
| `wake/hey_hermes.onnx` | "Hey Hermes", Lantern's own model: it reads openWakeWord's features (`[1, 16, 96]`) and gives a score. Trained on computer-made speech |
| `speaker.sh` | Replies read aloud on a Bluetooth speaker, and `--undo` (docs/configuration.md, "A Bluetooth speaker") |
| `try.sh` | Runs the stand-in Hermes, a stand-in OpenRouter and the service on your computer, and tunnels the desk to them |
| `stand-in-openrouter.py` | The stand-in OpenRouter: it answers every voice message with the same sentence |

## Installing

Build for the Pi on your computer (`screen/README.md`), then copy the build and this folder over:

```sh
cd screen
cargo zigbuild --release --target aarch64-unknown-linux-gnu.2.36 --no-default-features
scp -r device pi@desk.local:lantern-screen
scp target/aarch64-unknown-linux-gnu/release/lantern-screen pi@desk.local:lantern-screen/
```

On the desk, one line, as a user who may use sudo:

```sh
sudo bash ~/lantern-screen/install.sh --owner pi --use-native
```

`--owner pi` gives `/opt/lantern-screen` to `pi`, who may then copy in new builds and change the
arguments without root. `--use-native` switches to the native screen straight away, until the
next reboot. Without it, nothing changes until you switch.

## Switching

```sh
sudo lantern-screen-use native          # the native screen now; the text display after a reboot
sudo lantern-screen-use native --boot   # the native screen now and at every boot
sudo lantern-screen-use text            # the text display now and at every boot
lantern-screen-use status               # which one runs, and which starts at boot
```

The two units conflict, so starting one stops the other. If the native screen fails five times
in a minute, systemd starts the text display instead.

## Arguments and new builds

`/opt/lantern-screen/args` holds the screen's arguments (`lantern-screen --help` lists them):

```sh
LANTERN_SCREEN_ARGS="--fb auto --restart-on-update --watch /opt/lantern-screen/args --stats 300"
```

- `--fb auto` draws on the panel's framebuffer, found by its driver's name (`fb_ili9341` and the
  like); `--fb fb_ili9341` or `--fb /dev/fb0` names one. `display_fb` in `settings.toml` does the
  same.
- `--stats 300` logs, every 5 minutes, the mean and worst time to draw a frame and to copy it to
  the panel, and the memory in use: `journalctl -u lantern-screen | grep stats`.
- `--restart-on-update` and `--watch` make the screen exit when its program or this file
  changes, and systemd starts it again. So a new build goes in without root:

  ```sh
  scp target/aarch64-unknown-linux-gnu/release/lantern-screen pi@desk.local:/opt/lantern-screen/lantern-screen.new
  ssh pi@desk.local mv /opt/lantern-screen/lantern-screen.new /opt/lantern-screen/lantern-screen
  ```

Keyboards are found by themselves, and each one plugged in (a Bluetooth one too) is taken for
the screen alone while it runs (`EVIOCGRAB`), so keys typed on the desk do not also reach the
console. `display_keys = "off"` in `settings.toml` reads none, and `display_keymap` chooses the
layout (empty: the Pi's own, from `/etc/default/keyboard`).

## The backlight

When it sleeps the screen switches the panel's backlight off, as well as drawing nothing. The
kernel keeps `/sys/class/backlight/*/bl_power` for root, so `99-lantern-backlight.rules` gives the
`video` group (the screen's account is in it) write access as the device appears.

- fbtft panels (the ILI9341 among them) have a backlight device when their overlay names the
  backlight pin (`led_pin`). It is on or off, with no steps between, so "dim" draws a dark veil
  over the picture instead.
- The framebuffer's own blanking (`FBIOBLANK`) does nothing on fbtft (the driver refuses it), so
  without the backlight device a sleeping screen only draws black and stops drawing.
- `display_backlight` in `settings.toml` chooses one when there are several; `none` keeps the
  backlight on and draws black instead.

Whatever the screen leaves it at, the backlight is on again when the unit stops.

## Trying it without the desk's Hermes

A desk is signed in to someone's real Hermes. To try sending, approvals and voice messages
without posting anything there, run the stand-ins on your computer and tunnel the desk to them:

```sh
make setup                                  # once, for the Python environment
screen/device/try.sh pi@desk.local          # stop `make fake` and `make dev` first
```

Then point the screen at the tunnel, in `/opt/lantern-screen/args`:

```sh
LANTERN_SCREEN_ARGS="--fb auto --url ws://127.0.0.1:18765/ws?t=dev --restart-on-update --watch /opt/lantern-screen/args --stats 30"
```

Every message, answer and voice message then goes to the stand-ins on your computer. The voice
messages are recorded on the desk, as always, and the stand-in OpenRouter logs only their length
and loudness. Put the arguments back (drop `--url`) to return to the desk's own service.

### Keys from a script

`--keys-from PATH` also reads keys from a named pipe, in the kernel's own format, beside any
keyboard: for trying key sequences on the desk without pressing them. The pipe must be readable
by the screen's account, for instance:

```sh
mkfifo -m 0660 /opt/lantern-screen/keys.fifo && chgrp video /opt/lantern-screen/keys.fifo
```

Take it out of the arguments again afterwards: anyone who can write to the pipe can type on
the screen. `--button-from PATH` is the same, but every key in that pipe is the one button: a
way to try the desk as it is with only a button, or to wire a button up from a script.
