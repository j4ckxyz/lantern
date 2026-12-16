# The small display

Lantern can run on a small SPI panel wired to the Pi's pins, instead of the Touch Display 2. The
first one is a **2.8-inch ILI9341 module, 240x320, sold by Fasizi**, used on its side at 320x240.
The desk shows the conversation on it as text. For now you talk to Hermes over SSH; a USB
microphone is the next step (see [Voice, next](#voice-next)). There is no browser, so it suits a
2 GB Pi with room to spare.

> **Not run on a Pi yet.** Everything below was written from the panel's listing, the Raspberry Pi
> kernel's overlay documentation and the code. The drawing itself is tested on a development
> machine against a pretend framebuffer, but no panel has been wired up and no Pi has run the
> installer in this mode. [tested.md](tested.md) has the details. Expect to adjust the wiring
> notes once it has been done.

## What it shows

| | | |
|---|---|---|
| ![A reply](images/small-display/reply.png) | ![A reply being written, with the tool Hermes is running](images/small-display/working.png) | ![A long reply, page 1 of 3](images/small-display/long.png) |
| A reply, under what was asked | Hermes at work: the tool it is running, at the bottom | A long reply turns its own pages (1/3) |
| ![Setting up](images/small-display/setup.png) | ![Setting up from a phone](images/small-display/pairing.png) | ![Resting on the clock](images/small-display/rest.png) |
| Before setup: what to type over SSH | `lantern pair`: the address and code for your phone | Resting: the clock, then off |

These are real output at the panel's size (`make display-shots` draws them).

- **The latest exchange:** your last message (up to three lines) and Hermes's reply below it.
  While a reply is being written, the newest lines stay in view.
- **Long replies page themselves:** each page stays up long enough to read (3 seconds and a third
  of a second a word, between 6 and 45 seconds), with `2/4` in the corner, and the last page
  stays.
- **The status line** says what Hermes is doing: thinking, writing, running a tool, offline and
  retrying, waiting for setup.
- **Resting:** after two minutes with nothing new, it shows a large clock; after ten, the panel
  goes off. Between 23:00 and 07:00 it goes off at two minutes instead of resting. A new message
  wakes it. These are the desk's own settings (`dim_after_s`, `off_after_s`, `quiet_start`,
  `quiet_end` in `/var/lib/lantern/settings.json`).
- **Approvals and questions** from the agent are shown, but cannot be answered from this display
  or from the `lantern` command yet.
- Text uses Terminus, a bitmap font made for screens like this, sized to fit: about 30 columns
  by 9 lines at 320x240, with Markdown (headings, lists, code, tables, quotes) laid out for it.
  Emoji are left out; other characters the font lacks become their plain letter (é stays é, but
  a letter with an unusual accent loses it) or, failing that, `?`.

## The panel

The listing: *2.8 Inch ILI9341 240x320 SPI TFT LCD Display Touch Panel SPI Serial Port Module*.
Modules sold like this have the ILI9341 controller on a 4-wire SPI bus, a resistive touch layer
with its own controller on the same bus (an XPT2046, which Linux drives as an ADS7846), and an SD
card slot on the back that Lantern does not use. Check the labels on your module's pins against
the table below; the names vary a little (`DC` is sometimes `D/C` or `RS`, `SDI` is `MOSI`).

### Wiring

Pin numbers are the physical pins on the Pi's 40-pin header; GPIO numbers are Broadcom's. Power
the Pi off before wiring.

| Module pin | Pi | Header pin |
|---|---|---|
| VCC | 3.3 V | 1 |
| GND | Ground | 6 |
| CS | GPIO 8 (SPI0 CE0) | 24 |
| RESET | GPIO 23 | 16 |
| DC | GPIO 24 | 18 |
| SDI (MOSI) | GPIO 10 (SPI0 MOSI) | 19 |
| SCK | GPIO 11 (SPI0 SCLK) | 23 |
| LED | GPIO 18 | 12 |
| SDO (MISO) | GPIO 9 (SPI0 MISO) | 21 (optional: the display only listens) |

- **VCC:** 3.3 V works. These boards usually carry their own regulator and also take 5 V (pin 2)
  on VCC; the other pins stay at 3.3 V logic either way, so never wire a signal pin to 5 V.
- **LED** is the backlight. On GPIO 18 the driver can switch it, so the panel goes properly dark
  when the desk is off. Most of these boards switch the backlight through a transistor, which a
  GPIO pin can drive; if yours has none, wire LED to 3.3 V instead and leave `led_pin` out below
  (the screen then shows black, backlit, when off).
- Keep the jumper wires short. Long or loose wires show up as speckles or a white screen; lower
  the SPI speed (below) if you see them.

The touch layer is optional, and Lantern does not use it yet (see [Touch](#touch-optional)):

| Module pin | Pi | Header pin |
|---|---|---|
| T_CLK | GPIO 11 (shared with SCK) | 23 |
| T_CS | GPIO 7 (SPI0 CE1) | 26 |
| T_DIN | GPIO 10 (shared with SDI) | 19 |
| T_DO | GPIO 9 (shared with SDO) | 21 |
| T_IRQ | GPIO 17 | 11 |

### The driver

One line in `/boot/firmware/config.txt` loads the kernel's `fbtft` driver for the ILI9341 on SPI0,
chip select 0, with the pins above:

```
dtoverlay=fbtft,spi0-0,ili9341,bgr,reset_pin=23,dc_pin=24,led_pin=18,rotate=90
```

The installer writes it for you (below). It makes a framebuffer, `/dev/fb1` beside the HDMI
output's `/dev/fb0` (or `/dev/fb0` on its own), named `fb_ili9341`.

- **`rotate`** turns the panel, counter-clockwise: 90 or 270 is landscape (320x240), one for each
  way up; 0 or 180 is portrait (240x320), which Lantern also lays out for. Try 90; if the
  picture is upside down for the way the panel stands, use 270.
- **`bgr`**: these modules usually store blue first. If colours look wrong (Lantern's blue state
  light shows orange), take `bgr` out.
- **`speed`**: the SPI clock, 32 MHz unless you say otherwise. A full screen is 150 KB, so that is
  about 25 frames a second, more than text needs. If the picture is speckled or stays white, add
  `speed=16000000`.
- **`led_pin`**: leave it out if LED is wired to 3.3 V.

The overlay is documented in the Raspberry Pi kernel's
[overlays README](https://github.com/raspberrypi/linux/blob/rpi-6.12.y/arch/arm/boot/dts/overlays/README)
(search for `Name:   fbtft`). `fbtft` lives in the kernel's staging area. The newer alternative is
the `mipi-dbi-spi` overlay, which needs an initialisation file for the panel in
`/lib/firmware`; Lantern draws on either, since both make a framebuffer, but only `fbtft` is
described here.

### Touch (optional)

To have the touch layer working for later, add a second line:

```
dtoverlay=ads7846,cs=1,penirq=17,penirq_pull=2,xohms=80,pmax=255
```

It appears as an input device (`evtest` shows it). Turned panels usually also need `swapxy`,
`invx` or `invy` before touch lines up with the picture. Lantern's small display does not read
touch yet; tapping to turn pages and to answer approvals is the obvious use.

## Installing

1. Flash Raspberry Pi OS Lite (64-bit) and set Wi-Fi, a user and your SSH key in Raspberry Pi
   Imager, as for the Touch Display 2 (the [README](../README.md#set-it-up) has the rest).
2. Wire the panel as above, with the Pi off.
3. Copy a release bundle to the Pi and install with `--small-display`, giving the driver line
   (and the touch line, if you want it) with `--overlay`:

   ```sh
   sudo bash install.sh --bundle lantern-0.2.0-arm64.tar.zst --small-display \
       --overlay dtoverlay=fbtft,spi0-0,ili9341,bgr,reset_pin=23,dc_pin=24,led_pin=18,rotate=90
   sudo tailscale up --ssh
   sudo reboot
   ```

4. Give the desk your Hermes address over SSH: `lantern setup hermes.<your-tailnet>.ts.net`, and
   sign in when it asks. Or run `lantern pair` and do it from your phone: the address and code
   appear on the panel.
5. Talk to it: `lantern chat` (or `lantern send "What's on today?"`). The reply appears on the
   panel as it is written.

What `--small-display` changes from the Touch Display 2 install:

- **No cage, Chromium, Plymouth, PipeWire or emoji fonts.** It installs `alsa-utils` instead, for
  the microphone.
- **config.txt** gets your `--overlay` lines in Lantern's marked block instead of the Touch Display
  2's. Run the installer again without `--overlay` and it keeps them; with `--overlay`, the new
  lines replace them.
- **cmdline.txt** gets the same quiet boot, without the splash.
- **`lantern-display.service`** runs instead of the kiosk, as the same `kiosk` account: it can draw
  and read this boot's screen address, but not the sign-in. The machine boots without a
  graphical session (`multi-user.target`), and as before there is no console login on a screen.
- **`/etc/default/lantern-display`** holds the display's own settings (below).
- Running the installer again keeps the small display. `--touch-display` goes back to the Touch
  Display 2.

## Settings

`/etc/default/lantern-display`, then `sudo systemctl restart lantern-display`:

| Setting | What it does |
|---|---|
| `LANTERN_DISPLAY_FB` | Which framebuffer: a driver's name such as `fb_ili9341` (steady across boots, where `/dev/fb` numbers can swap), or a device such as `/dev/fb1`. Empty: found by itself, a small panel's own before the HDMI output's |
| `LANTERN_DISPLAY_ROTATE` | Turns the picture clockwise in software: 0, 90, 180 or 270. Prefer the driver's `rotate=`, which turns touch too. `install.sh --small-display --rotate 90` sets it |
| `LANTERN_DISPLAY_THEME` | `dark` (true black, for the panel's black glass), `light`, or `mono` for a one-colour panel. Empty: the desk's theme |
| `LANTERN_DISPLAY_TEXT_SIZE` | `compact` (about 38 columns by 12 lines at 320x240), `comfortable` (30 by 9) or `large`. Empty: the desk's text size |

## Checking it

```sh
cat /proc/fb                       # the framebuffers: "1 fb_ili9341" is the panel
lantern display --list             # the same, and which one the display draws on
dmesg | grep -i -E 'fbtft|ili9341' # the driver starting, or why it did not
systemctl status lantern-display   # the display itself; journalctl -u lantern-display -b for its log
```

To draw a sample screen on the panel by hand, stop the display first so the two do not take
turns:

```sh
sudo systemctl stop lantern-display
lantern display --demo reply       # or long, code, working, approval, offline, setup, pairing, rest
sudo systemctl start lantern-display
```

`lantern display --once --png /tmp/now.png` draws what the desk shows right now into a picture
instead, which you can copy off the Pi and look at. Anywhere Lantern is installed,
`lantern display --demo working --png working.png --size 320x240` draws a sample, no panel
needed.

## When something is wrong

| What you see | Try |
|---|---|
| White screen, nothing else | The driver did not start. Check `dmesg` and the overlay line; check CS, DC and RESET; lower `speed` |
| Speckles, stripes, a half-drawn screen | Shorter wires, lower `speed` |
| Wrong colours (blue shows orange) | Add or remove `bgr` |
| Upside down | `rotate=270` instead of 90 (or 90 instead of 270) |
| `lantern display --list` says no framebuffers | The overlay line is missing or misspelt (compare it with the overlays README); `dmesg` may say why |
| The display draws on the HDMI monitor | Set `LANTERN_DISPLAY_FB=fb_ili9341` |
| The console's text shows on the panel | Only happens when the panel is `/dev/fb0`. `lantern-display.service` takes the console off it (`device/console.sh`); check that the service is running |
| "Starting Lantern", then "Lantern isn't running" | The service is down: `systemctl status lantern` |
| "Waiting for a Hermes address" | Run `lantern setup <address>` |

The display waits up to a minute after boot for the panel's driver before it settles for HDMI,
and waits for any framebuffer at all for as long as it takes, so a slow driver is not an error.

## Voice, next

The plan is voice in through a USB microphone, replies as text on this panel, and spoken replies
later. Nothing of it is built yet. To check a microphone now (`alsa-utils` is installed):

```sh
arecord -l                                            # list capture devices: note the card number
arecord -D plughw:1,0 -f S16_LE -r 16000 -c 1 -d 5 /tmp/test.wav   # five seconds from card 1
```

Copy `test.wav` off the Pi to listen to it. Most USB microphones appear as card 1, since card 0 is
the Pi's own HDMI or headphone audio. [PLAN.md](../PLAN.md#12-the-small-display) has the plan for
the rest.
