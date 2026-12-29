# The panel: wiring, touch and installing

Lantern's screen runs on a small SPI panel wired to the Pi's pins. The first one is a **2.8-inch
ILI9341 module with a resistive touch layer (XPT2046) and a stylus, 240x320, sold by Fasizi**, used
on its side at 320x240. What draws on it is `lantern-screen` ([native-ui.md](native-ui.md)), the
only screen Lantern has. Any panel whose Linux driver makes a framebuffer should work the same way.

It can be used in four ways, together or alone:

- **Touch**, with the stylus or a finger. On this board that needs five more plain jumper wires
  ([Touch without soldering](#touch-without-soldering)) or three short solder links
  ([Touch with three links](#touch-with-three-links)).
- **A keyboard**, USB or Bluetooth.
- **One push button** on the Pi's header, with no soldering ([below](#a-button-on-the-header)).
- **Your voice**, with a USB microphone ([Voice messages](#voice-messages)), and with nothing to
  press at all with [the wake word](configuration.md#the-wake-word).

[tested.md](tested.md) says what has run on a Pi and what has not.

![The screen at 320x240, as the panel shows it](images/native/320x240.png)

## The panel

The listing: *2.8 Inch ILI9341 240x320 SPI TFT LCD Display Touch Panel SPI Serial Port Module*.
It is the common red board laid out like LCDWiki's MSP2807: the ILI9341 controller on a 4-wire SPI
bus, a resistive touch layer with its own controller (an XPT2046, which Linux drives as an
ADS7846) brought out on the same 14-pin header, and an SD card slot on the back that Lantern does
not use. The header, as printed on the board:

| 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 | 9 | 10 | 11 | 12 | 13 | 14 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| VCC | GND | CS | RESET | DC | SDI | SCK | LED | SDO | T_CLK | T_CS | T_DIN | T_DO | T_IRQ |

### Wiring

This is the first desk's wiring, inside its case, and the one the driver lines below are written
for. Pin numbers are the physical pins on the Pi's 40-pin header; GPIO numbers are Broadcom's.
Power the Pi off before wiring.

| Module pin | Pi | Header pin |
|---|---|---|
| VCC | 3.3 V | 1 |
| GND | Ground | 6 |
| CS | GPIO 8 (SPI0 CE0) | 24 |
| RESET | GPIO 24 | 18 |
| DC | GPIO 25 | 22 |
| SDI (MOSI) | GPIO 10 (SPI0 MOSI) | 19 |
| SCK | GPIO 11 (SPI0 SCLK) | 23 |
| LED | GPIO 18 | 12 |
| SDO (MISO) | GPIO 9 (SPI0 MISO) | 21 |
| T_CS | GPIO 7 (SPI0 CE1) | 26 |
| T_IRQ | GPIO 17 | 11 |
| T_CLK, T_DIN, T_DO | No wire to the Pi: linked to SCK, SDI and SDO on the module ([below](#touch-with-three-links)) | |

The last two rows are the soldered way. Without soldering, the five touch pins go elsewhere
([next](#touch-without-soldering)).

Without touch, T_CS and T_IRQ need no wires either, and a button goes on pins 37 and 39
([below](#a-button-on-the-header)).

- **VCC:** 3.3 V works. These boards usually carry their own regulator and also take 5 V (pin 2)
  on VCC; the other pins stay at 3.3 V logic either way, so never wire a signal pin to 5 V.
- **LED** is the backlight. On GPIO 18 the driver can switch it, so the panel can go properly
  dark when the desk is off (through the backlight device `fbtft` makes for it). Most of these boards switch the backlight through a transistor, which a
  GPIO pin can drive; if yours has none, wire LED to 3.3 V instead and leave `led_pin` out below
  (the screen then shows black, backlit, when off).
- Keep the jumper wires short. Long or loose wires show up as speckles or a white screen; lower
  the SPI speed (below) if you see them.

### Touch without soldering

The Pi has a second SPI bus (SPI1), and on it each touch pin gets a Pi pin of its own. Five
female-to-female jumpers do it, straight from the module to the Pi, with nothing joined:

| Module pin | Pi | Header pin |
|---|---|---|
| T_CLK | GPIO 21 (SPI1 SCLK) | 40 |
| T_CS | GPIO 16 (SPI1 CE2) | 36 |
| T_DIN | GPIO 20 (SPI1 MOSI) | 38 |
| T_DO | GPIO 19 (SPI1 MISO) | 35 |
| T_IRQ | GPIO 17 | 11 |

The display's own wires stay as they are (SDO can stay unconnected), and pins 37 and 39 stay
free for a button. The Pi's stock `ads7846` overlay only knows the first bus, so Lantern brings
its own, `lantern-touch` ([source](../device/overlays/lantern-touch-overlay.dts)). With Lantern
installed and the wires on:

```sh
sudo bash /opt/lantern/current/device/touch.sh on       # try it now, and keep it if it loads
sudo bash /opt/lantern/current/device/touch.sh status   # is it loaded, and is the pen on the glass?
sudo bash /opt/lantern/current/device/touch.sh off      # not at boot any more
```

`on` loads the driver first and changes `config.txt` (keeping a copy) only once the kernel has
taken it. That shows the driver is happy, not that the wires are right: hold the stylus on the
glass and run `status` to check T_IRQ, then calibrate to check the rest. On a new desk, give the
installer `--overlay dtoverlay=lantern-touch` in place of the `ads7846` line below.

If a boot goes wrong, put the card in a computer and delete the `dtoverlay=lantern-touch` line
from `config.txt`.

### Touch with three links

The soldered way: the touch controller shares the SPI bus with the display, so its clock, data in and data out
(T_CLK, T_DIN, T_DO) must reach the same three Pi pins as SCK, SDI and SDO. The Pi has one pin for
each, and a female jumper fits one pin, so on this board that takes three short links on the
module itself, soldered on the back of its header:

| Link | Header positions |
|---|---|
| SCK to T_CLK | 7 to 10 |
| SDI to T_DIN | 6 to 12 |
| SDO to T_DO | 9 to 13 |

Use short pieces of insulated wire (a jumper cut and stripped at both ends does), soldered pin to
pin. No link joins neighbouring pins, so each one passes other pins on its way: keep the wire
insulated, and check with a multimeter that each link joins only its two pins.

- **Two links instead of three.** The display never sends anything back (`fbtft` only writes to
  it), so the Pi's MISO wire (pin 21) can go to T_DO instead of SDO, with SDO left unconnected.
  Then only SCK to T_CLK and SDI to T_DIN need joining.
- **A junction instead of solder.** Each joint can be made somewhere else: a mini breadboard (a
  female-to-male jumper from the Pi's pin into one row, then two male-to-female jumpers from that
  row, one to each module pin), or a GPIO splitter board that repeats the Pi's header. Both work
  with the jumpers in a DuPont kit, but need a part the kit does not include, and room in the
  case. A Y-splitter crimped into one female housing also works, with a crimping tool.
- **Without the links** there is no touch, but a push button, a keyboard or a mouse does
  everything touch would ([below](#a-button-on-the-header)). Leave the `ads7846` line out then
  (or set `display_touch = "off"`): with nothing on its clock and data pins, the touch driver
  would only read noise.

### The driver

Three lines in `/boot/firmware/config.txt`:

```
dtparam=spi=on
dtoverlay=fbtft,spi0-0,ili9341,bgr,reset_pin=24,dc_pin=25,led_pin=18,rotate=270
dtoverlay=ads7846,cs=1,penirq=17,penirq_pull=2,xohms=80,pmax=255
```

The first turns SPI0 on. The second loads the kernel's `fbtft` driver for the ILI9341 on SPI0,
chip select 0 (CS), with RESET on GPIO 24, DC on GPIO 25 and the backlight on GPIO 18, turned to
landscape. The third loads the touch layer's driver ([Touch](#touch)). The installer writes all
three for you (below). The panel becomes a framebuffer, `/dev/fb1` beside the HDMI output's
`/dev/fb0` (or `/dev/fb0` on its own), named `fb_ili9341`.

- **`rotate`** turns the panel, counter-clockwise: 90 or 270 is landscape (320x240), one for each
  way up; 0 or 180 is portrait (240x320), which Lantern also lays out for. 270 is right for the
  first desk's case; if the picture is upside down for the way yours stands, use 90, then
  calibrate the touch layer again.
- **`bgr`**: these modules usually store blue first. If colours look wrong (Lantern's amber shows
  as blue), take `bgr` out.
- **`speed`**: the SPI clock, 32 MHz unless you say otherwise. A full screen is 150 KB, so that is
  about 25 frames a second. The first desk's panel runs at 50 MHz, which makes pages and menus move
  about twice as smoothly. Put it on a line of its own, straight after the overlay's, since the Pi
  reads only the first 98 characters of a line: `dtparam=speed=50000000,fps=60`. If the picture is
  speckled or stays white, take that line out, or go down with `dtparam=speed=16000000`.
- **`led_pin`**: leave it out if LED is wired to 3.3 V.

The overlays are documented in the Raspberry Pi kernel's
[overlays README](https://github.com/raspberrypi/linux/blob/rpi-6.12.y/arch/arm/boot/dts/overlays/README)
(search for `Name:   fbtft` and `Name:   ads7846`). `fbtft` lives in the kernel's staging area.
The newer alternative is the `mipi-dbi-spi` overlay, which needs an initialisation file for the
panel in `/lib/firmware`; Lantern draws on either, since both make a framebuffer, but only `fbtft`
is described here.

### Touch

The `ads7846` line loads the kernel's driver for the touch layer, on chip select 1 (T_CS) with its
interrupt on GPIO 17 (T_IRQ). It needs the three links above; on wires of its own, the line is
`dtoverlay=lantern-touch` instead, and the rest here is the same. If touches are jumpy or missed, add
`speed=1000000` to the end of that line, which reads the controller more slowly.

It appears as an input device named `ADS7846 Touchscreen`. The screen finds it by itself;
`display_touch` in `settings.toml` can name it, or turn touch off.

The first touch opens the calibration by itself: press four rings, the last of which checks the
other three. The result is saved as `touch_calibration`. It works out which way round the touch
layer is, so there is no need for the driver's `swapxy`, `invx` or `invy`. **Line up the stylus** in
the menu does it again, which a change of `rotate=` needs. Everything works by touch alone, typing
and signing in included ([native-ui.md](native-ui.md#8-one-layout-for-every-size-and-input)).

A resistive panel is noisy, so a touch counts only with enough pressure, starts after two steady
readings close together, and ends only once the stylus has been off the glass for 60 ms.

### A button on the header

A momentary push button between **GPIO 26 (pin 37)** and **ground (pin 39)**, the two pins at the
end of the header's outer row, which the panel's wiring leaves free. Either way round; no
resistor, since the Pi's own pull-up is used. Without soldering, use a button that comes with
female jumper leads (an arcade-style button with leads, or a "push button module" with header
pins and female-to-female jumpers: its signal pin, often marked S, to pin 37 and its ground
pin, marked `-` or GND, to pin 39; leave its VCC pin unconnected).

One more line in `config.txt` makes the button a key:

```
dtoverlay=gpio-key,gpio=26,keycode=582,label=lantern
```

It loads the kernel's `gpio-keys` driver for GPIO 26, pressed when the pin is pulled to ground,
with the Pi's pull-up on (both the overlay's defaults). **Keep `keycode=582`.** It is
`KEY_VOICECOMMAND`, which nothing else on the Pi listens for; without it the overlay's default
is the power key, and a press would shut the Pi down. The kernel and Lantern between them ignore a
button's contacts bouncing.

### A keyboard, a mouse or a remote

Plug it in, at any time; the screen finds it by itself, and a Bluetooth keyboard (a Logitech K380,
say) works once paired with `bluetoothctl`. A one-key USB pad or a presenter remote makes a tidy desk
control: set it to send a key that never types, such as F13, and put that in `button`
([configuration.md](configuration.md#the-one-buttons-gestures)). While a keyboard is plugged in, the
screen has it to itself: what you type never reaches the Pi's text console, and nothing logs it.

Letters follow the Pi's own keyboard layout (`XKBLAYOUT` in `/etc/default/keyboard`, which Raspberry
Pi Imager fills in), or `display_keymap` (`gb` or `us`).

## Installing

1. Flash Raspberry Pi OS Lite (64-bit) and set Wi-Fi, a user and your SSH key in Raspberry Pi
   Imager (the [README](../README.md#set-it-up) has the rest).
2. Wire the panel as above, with the Pi off, and the five touch wires (or three links), or a button.
3. Plug the USB microphone into one of the Pi's USB ports.
4. Fetch the installer from the newest release and install, giving the panel's driver lines with
   `--overlay`, one each:

   ```sh
   curl -fsSLO https://github.com/j4ckxyz/lantern/releases/latest/download/install.sh
   sudo bash install.sh --latest \
       --overlay dtparam=spi=on \
       --overlay dtoverlay=fbtft,spi0-0,ili9341,bgr,reset_pin=24,dc_pin=25,led_pin=18,rotate=270 \
       --overlay dtoverlay=ads7846,cs=1,penirq=17,penirq_pull=2,xohms=80,pmax=255
   sudo tailscale up --ssh
   sudo reboot
   ```

   With touch on five wires of its own, make the last line `--overlay dtoverlay=lantern-touch`.
   Without touch, leave it out; for a button on the header, give its line instead:
   `--overlay dtoverlay=gpio-key,gpio=26,keycode=582,label=lantern`.

5. Give the desk your Hermes address: tap **Set up** on the screen, or over SSH run
   `lantern setup hermes.<your-tailnet>.ts.net` and sign in when it asks. Or run `lantern pair` and
   do it from your phone. An OpenRouter key, for voice messages, goes in with `lantern stt-key`.
6. With touch, touch the screen once and press the rings.

The installer puts your `--overlay` lines in a marked block in `config.txt`. Run it again without
`--overlay` and it keeps them; with `--overlay`, the new lines replace them. (`--small-display`, from
when there were two kinds of screen, is still accepted and does nothing.)

`lantern-screen.service` runs the screen as the `kiosk` account: it can draw, read the touch panel
and keys, record from the microphone, and read this boot's screen address, but not the sign-in or the
OpenRouter key. There is no console login on the screen.

## If the screen stops

- **It crashes:** systemd starts it again within seconds, and goes on trying for as long as it
  takes. The chat is in the service and in Hermes, so nothing is lost but a message half typed.
- **It cannot start at all** (a panel that will not load, say): the panel stays dark or shows the
  console, and everything else carries on. SSH, Tailscale and the service do not depend on it.
  `lantern chat` over SSH is the whole conversation, `journalctl -u lantern-screen -b` says why, and
  `sudo lantern-screen-use native --boot` starts it again.
- **An update brings a screen that will not run:** the installer notices within a minute and puts
  the version before it back, screen included.

## Checking it

```sh
cat /proc/fb                       # the framebuffers: "fb_ili9341" is the panel
dmesg | grep -i -E 'fbtft|ili9341' # the driver starting, or why it did not
lantern-screen-use status          # is the screen running, and does it start at boot?
journalctl -u lantern-screen -b    # its log
grep -A4 -i touch /proc/bus/input/devices   # the touch panel, if there is one
```

## When something is wrong

| What you see | Try |
|---|---|
| White screen, nothing else | The driver did not start. Check `dmesg` and the overlay line; check CS, DC and RESET; lower `speed` |
| Speckles, stripes, a half-drawn screen | Shorter wires, lower `speed` |
| Wrong colours (blue shows orange) | Add or remove `bgr` |
| Upside down | `rotate=90` instead of 270 (or 270 instead of 90), reboot, then **Line up the stylus** in the menu |
| It draws on the HDMI monitor | `lantern config set display_fb=fb_ili9341`, then `sudo systemctl restart lantern-screen` |
| The console's text shows on the panel | Only happens when the panel is `/dev/fb0`. `lantern-screen.service` takes the console off it (`device/console.sh`); check that the service is running |
| Not set up yet | **Set up** on the screen, or `lantern setup <address>` |
| Taps land in the wrong place | **Line up the stylus** in the menu (a keyboard's Ctrl+, opens it) |
| Touch does nothing | `sudo bash /opt/lantern/current/device/touch.sh status` says whether the driver is loaded and the pen is felt. If the driver is missing, check the `ads7846` or `lantern-touch` line, T_CS and T_IRQ; if the pen is not felt, T_CLK, T_DIN and T_DO |
| The button does nothing | Check the `gpio-key` line, and that the wires are on pins 37 and 39 |
| A press of the button shuts the Pi down | The `gpio-key` line is missing `keycode=582`, so the button is the power key |
| A Bluetooth keyboard does nothing | It must be paired and connected (`bluetoothctl devices Connected`) |
| Typing gives the wrong symbols (`@` for `"`) | The layout: `lantern config set display_keymap=gb`, then restart the screen |
| The `button` setting's key does nothing | A key that types cannot be the button: pick F13 or another from [configuration.md](configuration.md#keys) |
| Voice does nothing | No microphone found (`arecord -l`), or no OpenRouter key (`lantern doctor`) |

## Voice messages

Hold the bar at the bottom of the screen (or the button, or Space with nothing typed), say something,
and let go. What you said is turned into text and sent to Hermes as your message, exactly as if you
had typed it. Slide up while holding, or press Esc, to throw it away. A minute is the most. Voice is
off while Hermes is answering, during an approval, before setup, and while the desk is offline.

Replies can be read out too, on [a Bluetooth speaker](configuration.md#a-bluetooth-speaker).

### What you need

- **A USB microphone.** The first is a RILL USB mini microphone, the kind that sits flush in a
  USB port. Any USB microphone that Linux sees as a sound card works; the screen finds the first
  one by itself.
- **An OpenRouter key.** Lantern turns speech into text with
  [OpenRouter's speech-to-text endpoint](https://openrouter.ai/docs/guides/overview/multimodal/stt),
  which you pay for by the second of audio (Whisper Large v3 Turbo is a few hundredths of a cent
  for a short message). Make a key at openrouter.ai, then on the desk:

  ```sh
  lantern stt-key        # paste the key when asked; it is not shown
  lantern doctor         # "OpenRouter key for voice messages"
  ```

  The key is read from the terminal or from standard input, never from the command line, so it
  stays out of the shell's history and out of `ps`.

To check the microphone on its own:

```sh
arecord -l                                            # the USB microphone, usually card 1
arecord -D plughw:1,0 -f S16_LE -r 16000 -c 1 -d 5 /tmp/test.wav   # five seconds from card 1
lantern talk                                          # record, press Enter, see the words and timings
lantern talk --file /tmp/test.wav                     # or send a recording
```

`lantern talk` prints what was heard, how long the words took to come back after you stopped,
how long Hermes took to start answering, and the answer.

### Speed

From letting go to the words appearing is mostly OpenRouter's time. To keep the rest small:

- recording starts as you begin to hold, so the first word is not clipped, and the audio
  goes to the service as it is recorded, so nothing is left to send when you let go;
- silence is trimmed from both ends before it is sent;
- one HTTPS connection to OpenRouter is kept open, and opened (TLS and all) as you start talking;
- the language is given (`en`) rather than detected, and the fastest providers are asked for
  first, with OpenRouter free to fall back to others;
- the request gives up after 15 seconds.

The default model is `openai/whisper-large-v3-turbo`, asking Groq first, then DeepInfra. To
change it: `lantern stt-model openai/whisper-large-v3 --providers deepinfra,groq`, or
`--language ""` to have the language detected. The service's log has the timings for each
message: `journalctl -u lantern | grep voice:` (how long the audio was, how much was sent, how
long OpenRouter took, whether the connection was reused, the cost; never the words).

### Privacy and security

Hermes can reach your email, so voice is built to add as little as possible:

- **The key** is in `/var/lib/lantern/openrouter-key`, mode 0600, owned by the service's account.
  The screen, the pairing page and the local API never see it, and it is never logged.
- **The audio** is recorded only while you hold, unless you turn on
  [the wake word](configuration.md#the-wake-word). It is kept in memory, never written to the SD card,
  and dropped as soon as OpenRouter has answered (or the message is cancelled). Neither the audio nor
  the words are logged.
- **OpenRouter** is asked not to send it to providers that keep or train on data
  (`data_collection: "deny"`). The request goes from the service straight to OpenRouter over
  HTTPS; the address cannot be changed from the local API.
- **The lock.** The home screen is a clock and widgets, not a password. If a lock that closes chat is
  ever added, voice must stop with it ([PLAN.md](../PLAN.md#12-the-small-panel)).
