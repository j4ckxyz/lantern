# The small display

Lantern can run on a small SPI panel wired to the Pi's pins, instead of the Touch Display 2. The
first one is a **2.8-inch ILI9341 module with a resistive touch layer (XPT2046) and a stylus,
240x320, sold by Fasizi**, used on its side at 320x240. The desk shows the conversation on it
like a small app: your message in a bubble, Hermes's reply on a card, a bar along the top and a
dock along the bottom. Tap to turn pages, answer Hermes's approvals with two big buttons, and
**hold the screen to talk**: with a USB microphone and an OpenRouter key, what you say is sent to
Hermes as your message ([Voice messages](#voice-messages)). There is no browser, so it suits a
2 GB Pi with room to spare.

Touch is optional. On this board it needs either five more plain jumper wires
([Touch without soldering](#touch-without-soldering)) or three short solder links
([Touch with three links](#touch-with-three-links)). Without them, **one push button on the
Pi's header, a USB or Bluetooth keyboard or a mouse does everything touch would**, with no
soldering: hold it to talk, press it to turn the page, and answer approvals with it
([Without touch](#without-touch)). A keyboard also types: messages, Hermes's commands and answers
to its questions ([Typing](#typing)).
With nothing plugged in at all, the panel still shows the conversation, turning long replies'
pages by itself.

> **Not run on a Pi yet.** Everything below was written from the panel's listing, the Raspberry Pi
> kernel's overlay documentation, OpenRouter's documentation and the code. Drawing, touch
> handling and voice messages are tested on a development machine against a pretend
> framebuffer, a pretend touch panel, a pretend microphone and a stand-in OpenRouter, but no
> panel has been wired up, no microphone recorded, and no Pi has run the installer in this mode.
> [tested.md](tested.md) has the details. Expect to adjust the wiring and touch notes once it has
> been done.

## What it shows

| | | |
|---|---|---|
| ![A reply](images/small-display/reply.png) | ![A reply being written, with the tool Hermes is running](images/small-display/working.png) | ![A long reply, its second page](images/small-display/page.png) |
| Your message in a bubble, the reply on a card. The dock says what a hold does | Hermes at work: the tool it is running, in the dock | A long reply turns its own pages; arrows at the edge and dots in the dock say where you are |
| ![An approval with two buttons](images/small-display/approval.png) | ![Holding the screen to talk](images/small-display/listening.png) | ![Sliding away to cancel](images/small-display/sliding.png) |
| An approval: Deny or Allow once | Holding the screen: the microphone swells with your voice, the seconds, the sound so far | Sliding away: the track fills, and past it the recording is thrown away |
| ![Turning speech into text](images/small-display/transcribing.png) | ![Before any conversation, with touch not yet calibrated](images/small-display/uncalibrated.png) | ![Resting on the clock](images/small-display/rest.png) |
| Let go: the words come back and are sent as your message | First boot: what to do, and how to calibrate touch | Resting: the clock, then off |
| ![Resting with Hermes's widgets](images/small-display/lock.png) | | |
| Resting with widgets from Hermes: two small ones side by side, a wide one across | | |
| ![A reply, with a button instead of touch](images/small-display/button.png) | ![An approval answered with one button](images/small-display/button-approval.png) | ![Holding the button to deny](images/small-display/button-choosing.png) |
| Without touch: the dock names the button to hold | An approval with the button: a tap gives the filled choice, Allow once | Holding the button: Deny fills, and answers when full |
| ![Typing a message with a keyboard](images/small-display/typing.png) | ![Hermes's question, with numbered answers](images/small-display/question.png) | ![The first screen with a keyboard](images/small-display/keyboard-empty.png) |
| A keyboard: the dock is a message box, and Enter sends | Hermes asks: type an answer, or its number | With a keyboard and nothing said yet |
| ![A new chat after a quiet spell, with the earlier one to go back to](images/small-display/fresh.png) | ![The list of chats](images/small-display/chats.png) | ![A new chat with the one button](images/small-display/fresh-button.png) |
| After a quiet spell: a new chat, and the earlier one a key away | Ctrl+O: the chats to go back to | The same with the one button: a tap goes back |

More in [images/small-display](images/small-display): thinking, media, setup, pairing,
calibrating, offline, a voice error, a keyboard's approval and recording, the screen with
nothing to press, and the light theme and portrait. These are real output at
the panel's size (`make display-shots` draws them).

- **The bar along the top:** a dot that is the accent colour when the desk is connected
  (breathing while it connects) and coral when it is not; who you are talking to; a short word
  for what is happening (Ready, Thinking, Writing, Working, Asking, Listening, Offline); and the
  time.
- **The conversation:** your last message in a tinted bubble on the right (two lines at most,
  a little smaller), Hermes's reply below it on a full-width card. Markdown is laid out for a
  character grid: headings in the accent colour, lists with hanging indents and coloured bullets,
  code on a darker band, a bar beside quotes, tables row by row, and a small picture beside
  anything the agent sent that this screen cannot show (open it on your phone). While Hermes
  thinks, a bubble of three dots waits for the reply; while it writes, the newest lines stay in
  view.
- **The dock along the bottom** says what a touch (or a key) does now: **Hold to talk** on a
  pill that lights the moment a finger lands ("Hold the button to talk" or "Hold Space to talk"
  without touch, where there is room); what Hermes is doing and for how long while it works;
  while you talk, "Let go to send" and a track that fills as you slide away to cancel; "Tap to
  cancel" while the words come back; or why voice is off (no microphone, or no OpenRouter key
  yet).
- **Answers sized for the screen:** what you type or say here asks Hermes to answer in about a
  screenful and a quarter (55 words on this panel, from its 30 columns and 9 lines), the answer
  first. **Ctrl+L** asks for the longer version of the newest reply
  ([configuration.md](configuration.md#short-answers)).
- **Long replies page themselves:** each page stays up long enough to read (3 seconds and a third
  of a second a word, between 6 and 45 seconds), and the last page stays. Pages end between
  paragraphs or list items where they can, or at least after a sentence, and a heading always
  starts a page with its text. An arrow at the card's edge says there is another page that way,
  and dots in the dock say which page this is. A page slides in, and a new message rises into
  place, over a quarter of a second; otherwise nothing moves.
- **Touch:** tap the right half of the screen for the next page, the left half for the one
  before. Any touch stops the pages turning by themselves until the next reply. Without touch,
  a press of the button turns the page (after the last, back to the first), and a keyboard's
  arrows turn them either way ([What the keys do](#what-the-keys-do)).
- **A new chat after a quiet spell:** after 4 hours with nothing new (`new_chat_after_s`), the
  screen shows a new chat, with the earlier one on a card below: when it was, and its last words.
  Your first message starts the new one (on your phone and computer too); until then nothing
  changes in Hermes. **←** goes back to the earlier chat, as does a tap of the one button (or of
  the screen); **Ctrl+O** lists every earlier chat, and **Ctrl+N** starts a new one at any time.
  This never wakes the screen ([configuration.md](configuration.md#new-chats-and-earlier-ones)).
- **Approvals:** two buttons in place of the dock, Deny (with a cross) and Allow once (with a
  tick), each half the width and at least 56 pixels tall, outlined while pressed. They count only
  if you lift your finger or stylus on the same button, and not until 0.3 seconds after they
  appear (they show dimmed until then). A tap elsewhere on an approval turns its pages, so a long
  command can be read in full first; it never records. Allow once and Deny are the only
  answers, and the service enforces that, whatever a screen sends. Without touch, the buttons
  are slimmer and sit above the dock: the choice a press would give is filled and the other
  outlined, and the dock says how to answer ([What the keys do](#what-the-keys-do)). With a
  keyboard that is Deny to begin with, and so it is with the one button, where a press switches and a hold answers (`button_approval` `tap` makes a tap allow once). With nothing to press, there are no buttons, the
  question's pages go round by themselves, and the dock says "Answer this on another device".
- **Not calibrated yet:** until `lantern display --calibrate` has run, a note above the
  conversation says so, with the command.
- **Resting:** after two minutes with nothing new, it shows its lock screen: a large clock, or,
  once Hermes has set some widgets (its `put_widget` tool), a smaller clock above them. Two small
  widgets sit side by side and a wide one goes across; more than fit take turns every 8 seconds.
  After ten minutes the panel goes off. Hermes can lock it at once when you ask ("lock the desk",
  or "turn the screen off" for a dark panel); then only a touch or a key wakes it. Between 23:00 and 07:00 it goes off at two minutes instead of resting. A new message
  or a touch (or a key) wakes it, and **the touch that wakes it does nothing else**: touches and
  keys are ignored for 0.3 seconds after waking, so a tap on a dark screen can never answer an
  approval. These are
  the desk's own settings (`lock_after_s` or `dim_after_s`, whichever is sooner, `off_after_s`,
  `quiet_start`, `quiet_end` in `/etc/lantern/settings.toml`; [configuration.md](configuration.md)).
- **Colour:** true black with cards a step lighter, neutral greys and one accent, amber by
  default. The desk's look gives the accent (`colours`, or colours Hermes chose); with none,
  the `accent` setting does (`amber`, `green`, `blue`, `white` or any `#rrggbb` that reads on
  black; [configuration.md](configuration.md#looks-colours-and-typefaces)). Warnings stay coral
  and errors red. `light` is a light grey screen with white cards; `mono`, for a
  one-colour panel, draws outlines instead of fills.
- Text uses Terminus, a bitmap font made for screens like this (`display_font` swaps in other
  console fonts of the same sizes, within a few seconds; ask Hermes for Tamzen or Spleen and it
  adds them, [from a fixed list](configuration.md#looks-colours-and-typefaces)): 10x20 for replies (30 columns,
  9 lines on a full page at 320x240), 8x16 for your message, the bars and the dock. Compact
  text is 8x16 throughout (38 columns by 11 lines); large is 12x24. Emoji are left out; other
  characters the font lacks become their plain letter (é stays é, but a letter with an unusual
  accent loses it) or, failing that, `?`.
- **Cost:** only the rows that changed are written to the panel, at most twelve frames a second
  and only while something moves (the working dots change a few rows five times a second; a
  page turn is three frames). Otherwise the screen is redrawn once a minute, for the clock.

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
([Without touch](#without-touch)).

- **VCC:** 3.3 V works. These boards usually carry their own regulator and also take 5 V (pin 2)
  on VCC; the other pins stay at 3.3 V logic either way, so never wire a signal pin to 5 V.
- **LED** is the backlight. On GPIO 18 the driver can switch it, so the panel can go properly
  dark when the desk is off (whether `fbtft` turns it off when Lantern blanks the screen is still
  to be checked on a Pi; if not, the screen is black but lit). Most of these boards switch the backlight through a transistor, which a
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
  everything touch would ([Without touch](#without-touch)). Leave the `ads7846` line out then
  (or set `LANTERN_DISPLAY_TOUCH=off`): with nothing on its clock and data pins, the touch driver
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
  about 25 frames a second, more than text needs. If the picture is speckled or stays white, add
  `speed=16000000`.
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

It appears as an input device named `ADS7846 Touchscreen` (`lantern display --list` shows it).
Lantern reads it straight from `/dev/input` with the standard library, and finds it by itself;
`LANTERN_DISPLAY_TOUCH` (below) can name it or turn touch off.

**On the native screen**, the first touch opens the calibration by itself: press four rings, the
last of which checks the other three. **Line up the stylus** in the menu does it again, which a
change of `rotate=` needs. Everything there works by touch alone, typing and signing in included
([native-ui.md](native-ui.md)). With the text display, **calibrate it once**, with the stylus:

```sh
lantern display --calibrate
```

The display pauses, shows three targets one after another, and you press and hold the centre of
each. Then, for 15 seconds, each tap leaves a mark where the desk thinks it landed, to check.
The result is saved in the desk's settings (`touch_calibration`), and the display starts again.
It works out which way round the touch layer is, so there is no need for the driver's `swapxy`,
`invx` or `invy`; run it again if you change `rotate=`. Until it is done, the display assumes the
touch layer lines up with the picture, which on a turned panel it usually does not, and says
"Touch isn't calibrated yet".

A resistive panel is noisy, so a touch counts only with enough pressure, starts after two steady
readings close together, and ends only once the stylus has been off the glass for 60 ms.

## Without touch

Without the touch links, Lantern reads keys instead, from `/dev/input` like the touch panel. One
button is enough for everything: turning pages, voice messages and approvals. Nothing needs
soldering, and nothing needs setting up beyond, for a button on the header, one more driver
line. Several can be plugged in at once; touch, where there is some, still works beside them.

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
is the power key, and a press would shut the Pi down. The button appears as an input device
(`lantern display --list` shows it as a button). The kernel and Lantern between them ignore a
button's contacts bouncing.

### A keyboard, a mouse or a remote

Plug it in, at any time; the display finds it within a couple of seconds, and a Bluetooth
keyboard (a Logitech K380, say) works once paired with `bluetoothctl`. A **USB numpad**, a
**one- or three-key USB macro pad** or a **presenter remote** makes a tidy desk control. A **USB
mouse** works too: its left button is the button, and the wheel turns pages.

### Typing

With a keyboard plugged in, the dock is a message box, as on the desk's screen:

- **Type** and press **Enter** to send. **Backspace** erases (held, it goes on erasing), **Esc**
  clears what you typed, and **Ctrl+U** does too. With nothing typed, Esc stops Hermes while it
  is answering.
- A message that starts with **`/`** runs one of Hermes's commands (`/help`, say), as `lantern
  chat` does. Start it with `//` to send a message that begins with a slash.
- **Hermes's questions** take a typed answer, or a choice's number (the choices are numbered on
  the screen). A number with words already typed is just typed.
- **With nothing typed, Space is the button**: a tap turns the page, a hold talks. Once you have
  typed something, Space is a space.
- **Approvals take no typing**: ← → choose, Enter or Space answers with the choice shown, which
  starts on Deny every time.
- **Chats:** **Ctrl+O** lists the chats to go back to (↑ ↓ to choose, Enter opens, Esc closes),
  and **Ctrl+N** starts a new one. On a new chat after a quiet spell, **←** goes back to the
  earlier one.

Keys become letters through the keyboard's layout: British or American, taken from the Pi's own
setting (`XKBLAYOUT` in `/etc/default/keyboard`, which Raspberry Pi Imager fills in), or from
`LANTERN_DISPLAY_KEYMAP` (`gb` or `us`). Any other layout is typed as American. With the British
layout, AltGr gives € and the acute vowels.

While a keyboard is plugged in, the display has it to itself: what you type never reaches the
Pi's text console or its login prompt. Nothing logs which keys were pressed or what was typed.

### One key as the button

Any key that never types can be **the button**, everywhere: a key on the keyboard you would not
otherwise use (F13, Pause, Scroll Lock), a one-key USB pad, or a foot switch. It does what the
button on the header does: a tap turns the page and a hold talks, and on an approval **a tap
allows once and a hold denies** (Deny fills as you hold it, and answers when full; let go before
that to answer nothing). The button on the header, a mouse's left button and a small pad's keys
are the button already.

Two of the desk's settings, in `/etc/lantern/settings.toml` ([configuration.md](configuration.md)):

| Setting | Values | What it does |
|---|---|---|
| `button` | `""` (the usual buttons), a name (`f13` to `f24`, `f1` to `f12`, `pause`, `scrolllock`, `insert`, `menu`, `home`, `end`, `printscreen`, `compose`, `playpause`, `mute`, `ok`, `select`, `voice`), or a key's number from `linux/input-event-codes.h` | Which key is the button. A key that types (letters, Space, Enter) cannot be |
| `button_approval` | `hold` (the default), `tap` | What the button does on an approval. `hold`: a tap moves between Deny and Allow once, beginning on Deny, and holding for a second answers with the one shown, so no single tap allows anything. `tap`: a tap allows once and a hold denies |

Change them with `lantern config`, or by editing the file; the display follows within a few
seconds:

```sh
lantern config set button=f13
lantern config set button_approval=tap
```

A value the desk cannot use is refused (or, in the file, left at its default, and
`lantern config check` says why), and the usual buttons are used.

### Nothing at all

The panel shows the conversation, Hermes at work, and the clock. Long replies turn their pages by
themselves at a reading pace, an approval's question goes round its pages until it is answered
on another device, and messages go in with `lantern chat` or `lantern send` over SSH. The
empty screen says to plug in a keyboard or a button to talk.

### What the keys do

| | One button (on the header, a mouse's left button, a remote's spare key, the `button` setting's key) | Keyboard |
|---|---|---|
| Next page | Press (after the last page, back to the first) | → ↓ Page Down, or with nothing typed a tap of Space |
| Page before | | ← ↑ Page Up |
| Send a message | | Type it, then Enter ([Typing](#typing)) |
| Talk | Hold; let go to send | With nothing typed, hold Space; let go to send |
| Throw a recording away | Press while it is transcribing | Esc (while holding, or while transcribing) |
| Stop Hermes answering | | Esc, with nothing typed |
| Approval: allow once | Press to show Allow once, then hold (with `button_approval` `tap`: a tap) | → to Allow once, then Enter or Space |
| Approval: deny | Hold: Deny fills, and answers when full | Enter or Space (it starts on Deny) |
| Approval: the question's pages | They go round by themselves | ↑ ↓ Page Up, Page Down |
| Hermes's question | | Type an answer, or a choice's number |
| Back to the earlier chat, on a new one | Tap | ← |
| Earlier chats | | Ctrl+O, then ↑ ↓ and Enter (Esc closes) |
| A new chat | | Ctrl+N |
| The longer answer, to the newest reply | | Ctrl+L |
| Wake the screen | Any press (it does nothing else) | Any key (it does nothing else) |

A press is anything shorter than 0.4 seconds; a hold records from the moment the key went down,
so the first word is not clipped, and a press's audio never leaves the display. An answer counts
only for the question that was on the screen when the key went down, and not until 0.3 seconds
after it appeared. A keyboard's approvals begin on Deny every time. Numpad keys do the same as their arrows
(8, 2, 4, 6, 9 and 3 for the pages, 0, 5 and Enter for Space), whether Num Lock is on or not.
Other keys do nothing, and which keys were pressed is never logged.

A button's and a mouse's presses also reach the Pi's text console (shown only on an HDMI monitor,
if one is plugged in); that is harmless. A keyboard's never do ([Typing](#typing)). To stop
Lantern reading keys at all, set `LANTERN_DISPLAY_KEYS=off`.

## Installing

1. Flash Raspberry Pi OS Lite (64-bit) and set Wi-Fi, a user and your SSH key in Raspberry Pi
   Imager, as for the Touch Display 2 (the [README](../README.md#set-it-up) has the rest).
2. Wire the panel as above, with the Pi off, and the five touch wires (or three links), or a button
   instead ([Without touch](#without-touch)).
3. Plug the USB microphone into one of the Pi's USB ports.
4. Fetch the installer from the newest release and install with `--small-display`, giving the
   three driver lines with `--overlay`, one each:

   ```sh
   curl -fsSLO https://github.com/j4ckxyz/lantern/releases/latest/download/install.sh
   sudo bash install.sh --latest --small-display \
       --overlay dtparam=spi=on \
       --overlay dtoverlay=fbtft,spi0-0,ili9341,bgr,reset_pin=24,dc_pin=25,led_pin=18,rotate=270 \
       --overlay dtoverlay=ads7846,cs=1,penirq=17,penirq_pull=2,xohms=80,pmax=255
   sudo tailscale up --ssh
   sudo reboot
   ```

   With touch on five wires of its own, make the last line `--overlay dtoverlay=lantern-touch`.
   Without touch, leave it out; for a button on the header, give its line instead:

   ```sh
   sudo bash install.sh --latest --small-display \
       --overlay dtparam=spi=on \
       --overlay dtoverlay=fbtft,spi0-0,ili9341,bgr,reset_pin=24,dc_pin=25,led_pin=18,rotate=270 \
       --overlay dtoverlay=gpio-key,gpio=26,keycode=582,label=lantern
   ```

5. Give the desk your Hermes address over SSH: `lantern setup hermes.<your-tailnet>.ts.net`, and
   sign in when it asks. It then asks for an OpenRouter key for voice messages, which you can
   skip and give later with `lantern stt-key`. Or run `lantern pair` and do it from your phone:
   the address and code appear on the panel.
6. With touch, calibrate it: `lantern display --calibrate`, then press the three targets.
7. Hold the screen (or the button, or Space), say something, and let go. Or over SSH:
   `lantern chat`, or `lantern send "What's on today?"`. The reply appears on the panel as it is
   written.

What `--small-display` changes from the Touch Display 2 install:

- **No cage, Chromium, Plymouth, PipeWire or emoji fonts.** It installs `alsa-utils` instead, for
  the microphone.
- **config.txt** gets your `--overlay` lines in Lantern's marked block instead of the Touch Display
  2's. Run the installer again without `--overlay` and it keeps them; with `--overlay`, the new
  lines replace them.
- **cmdline.txt** gets the same quiet boot, without the splash.
- **`lantern-display.service`** runs instead of the kiosk, as the same `kiosk` account: it can draw,
  read the touch panel and keys, record from the microphone while the screen (or a key) is held,
  and read this boot's screen address, but not the sign-in or the OpenRouter key. The machine boots without a
  graphical session (`multi-user.target`), and as before there is no console login on a screen.
- **`/etc/default/lantern-display`** holds the display's own settings (below).
- Running the installer again keeps the small display. `--touch-display` goes back to the Touch
  Display 2.

## Settings

The display's own settings are the `[display]` section of `/etc/lantern/settings.toml`
([configuration.md](configuration.md#display)), read as it starts:

```sh
lantern config set display_fb=fb_ili9341 display_keymap=gb
sudo systemctl restart lantern-display
```

| In settings.toml | What it does |
|---|---|
| `display_fb` | Which framebuffer: a driver's name such as `fb_ili9341` (steady across boots, where `/dev/fb` numbers can swap), or a device such as `/dev/fb1`. Empty: found by itself, a small panel's own before the HDMI output's |
| `display_rotate` | Turns the picture clockwise in software: 0, 90, 180 or 270. Prefer the driver's `rotate=`, which turns touch too |
| `display_theme` | `dark` (true black, for the panel's black glass), `light`, or `mono` for a one-colour panel. Empty: the desk's `theme` |
| `display_touch` | The touch panel: a device such as `/dev/input/event0`, a name such as `ADS7846 Touchscreen`, or `off`. Empty: found by itself |
| `display_keys` | `off` to read no keyboards, mice or buttons. Empty: every one plugged in ([Without touch](#without-touch)) |
| `display_keymap` | The keyboard's layout for typing: `gb` or `us`. Empty: the Pi's own (`XKBLAYOUT` in `/etc/default/keyboard`), else American ([Typing](#typing)) |
| `display_font` | A folder in `/etc/lantern/fonts/` of PSF console fonts to draw with, each standing in for the size it is ([Typefaces](configuration.md#looks-colours-and-typefaces)). Empty: Terminus |

The display shares the desk's `text_size`, `theme`, look, `accent` and `mic`. Earlier versions kept these
settings in `/etc/default/lantern-display`, as environment variables; that still works, and the
first start of this version carries them into `settings.toml`, which wins wherever it sets the same
thing. The variables, for scripts and development:

| Variable | What it does |
|---|---|
| `LANTERN_DISPLAY_FB` | Which framebuffer: a driver's name such as `fb_ili9341` (steady across boots, where `/dev/fb` numbers can swap), or a device such as `/dev/fb1`. Empty: found by itself, a small panel's own before the HDMI output's |
| `LANTERN_DISPLAY_ROTATE` | Turns the picture clockwise in software: 0, 90, 180 or 270. Prefer the driver's `rotate=`, which turns touch too. `install.sh --small-display --rotate 90` sets it |
| `LANTERN_DISPLAY_THEME` | `dark` (true black, for the panel's black glass), `light`, or `mono` for a one-colour panel. Empty: the desk's theme |
| `LANTERN_DISPLAY_TEXT_SIZE` | `compact` (about 38 columns by 11 lines at 320x240), `comfortable` (30 by 9) or `large`. Empty: the desk's text size |
| `LANTERN_DISPLAY_TOUCH` | The touch panel: a device such as `/dev/input/event0`, a name such as `ADS7846 Touchscreen`, or `off`. Empty: found by itself |
| `LANTERN_DISPLAY_KEYS` | `off` to read no keyboards, mice or buttons. Empty: every one plugged in ([Without touch](#without-touch)) |
| `LANTERN_DISPLAY_KEYMAP` | The keyboard's layout for typing: `gb` or `us`. Empty: the Pi's own (`XKBLAYOUT` in `/etc/default/keyboard`), else American ([Typing](#typing)) |
| `LANTERN_DISPLAY_FONT` | A folder of PSF fonts to draw with (`display_font` sets it to its folder in `/etc/lantern/fonts/`) |
| `LANTERN_DISPLAY_MIC` | The microphone, as an ALSA device such as `plughw:CARD=Device,DEV=0` (`arecord -L` lists them). Empty: the desk's `mic` setting, else the first USB microphone |

## Checking it

```sh
cat /proc/fb                       # the framebuffers: "1 fb_ili9341" is the panel
lantern display --list             # the same, which one it draws on, the touch panel, keys and microphone
dmesg | grep -i -E 'fbtft|ili9341' # the driver starting, or why it did not
systemctl status lantern-display   # the display itself; journalctl -u lantern-display -b for its log
```

To draw a sample screen on the panel by hand, stop the display first so the two do not take
turns:

```sh
sudo systemctl stop lantern-display
lantern display --demo reply       # or long, page, working, approval, listening, setup, rest, button-approval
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
| Upside down | `rotate=90` instead of 270 (or 270 instead of 90), then `lantern display --calibrate` again |
| `lantern display --list` says no framebuffers | The overlay line is missing or misspelt (compare it with the overlays README); `dmesg` may say why |
| The display draws on the HDMI monitor | Set `LANTERN_DISPLAY_FB=fb_ili9341` |
| The console's text shows on the panel | Only happens when the panel is `/dev/fb0`. `lantern-display.service` takes the console off it (`device/console.sh`); check that the service is running |
| "Starting Lantern", then "Lantern isn't running" | The service is down: `systemctl status lantern` |
| "Waiting for an address" | Run `lantern setup <address>` |
| Taps land in the wrong place, or turn the wrong page | `lantern display --calibrate` |
| Touch does nothing | `lantern display --list` should show the touch panel; if not, check the `ads7846` or `lantern-touch` line, T_CS and T_IRQ. If it is listed but taps do nothing, check T_CLK, T_DIN and T_DO. `device/touch.sh status` says whether the pen is felt. `journalctl -u lantern-display -b` says which device it reads |
| The button does nothing | `lantern display --list` should list it, as a button; if not, check the `gpio-key` line. If it is listed, check the wires are on pins 37 and 39 |
| A press of the button shuts the Pi down | The `gpio-key` line is missing `keycode=582`, so the button is the power key |
| A keyboard does nothing | `lantern display --list` should list it as a keyboard. `journalctl -u lantern-display -b` says if it could not be read. A Bluetooth keyboard must be paired and connected (`bluetoothctl devices Connected`) |
| Typing gives the wrong symbols (`@` for `"`) | The layout: `lantern display --list` says which one it types with. Set `LANTERN_DISPLAY_KEYMAP=gb` |
| The `button` setting's key does nothing | A key that types cannot be the button: pick F13 or another from [One key as the button](#one-key-as-the-button). `lantern display --list` lists the device it is on |
| A tap turns two pages, or a hold starts by itself | A noisy panel: shorter wires; the stylus rather than a fingertip; `speed=1000000` on the `ads7846` line |
| "Ready" where you expect "Hold to talk" | No microphone found (`arecord -l`), or no OpenRouter key (`lantern doctor`), or nothing to hold: no touch, button, keyboard or mouse |

The display waits up to a minute after boot for the panel's driver before it settles for HDMI,
and waits for any framebuffer at all for as long as it takes, so a slow driver is not an error.

## Voice messages

Hold the screen (or the button, or Space), say something, and let go. What you said is turned
into text and sent to Hermes
as your message, exactly as if you had typed it, and the reply appears as usual. Voice goes in;
replies stay as text for now.

### What you need

- **A USB microphone.** The first is a RILL USB mini microphone, the kind that sits flush in a
  USB port. Any USB microphone that Linux sees as a sound card works; the display finds the first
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

### Using it

- **Hold** anywhere on the conversation: the dock's pill lights at once, and after a quarter of a
  second the screen says Listening, with a microphone that swells with your voice, the seconds
  so far and the sound as a waveform. A shorter tap turns the page instead, and its audio never
  leaves the display. With a button or Space, the same after 0.4 seconds.
- **Let go** to send. The screen says Transcribing, then your words appear as your message.
- **Slide away** while holding to throw the recording away: the dock fills as you slide, and at
  four tenths of the screen's width the recording is gone. Slide back before that to keep it.
  **Tap** while it is transcribing to cancel. Nothing is sent to Hermes. With a keyboard, Esc
  throws a recording away; with one button, a press while it is transcribing does. With a
  keyboard, Space talks only while nothing is typed.
- A minute is the most; at a minute it sends what it has.
- Voice is off while Hermes is answering, during an approval, before setup, and while the desk is
  offline. A missing microphone, a missing key, an unreachable OpenRouter or a slow answer each
  get a plain sentence on the screen.

### Speed

From letting go to the words appearing is mostly OpenRouter's time. To keep the rest small:

- recording starts the moment a finger lands (or a key goes down), so the first word is not clipped, and the audio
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
  The display, the touch screen, the pairing page and the local API never see it, and it is never
  logged.
- **The audio** is recorded only while the screen (or the button, or Space) is held. It is kept in memory, never written to
  the SD card, and dropped as soon as OpenRouter has answered (or the message is cancelled).
  Neither the audio nor the words are logged.
- **OpenRouter** is asked not to send it to providers that keep or train on data
  (`data_collection: "deny"`). The request goes from the service straight to OpenRouter over
  HTTPS; the address cannot be changed from the local API.
- **Hermes seeing the screen.** Off unless you set `hermes_screenshots = true` in settings.toml.
  Then Hermes's `look_at_screen` gets a PNG of what the panel shows, except while it rests or is
  dark, while you type or record, and while the desk is being set up; the screen says "Hermes
  looked at the screen." each time
  ([configuration.md](configuration.md#letting-hermes-see-the-screen)).
- **The lock.** Lantern has no lock yet. The one planned (a PIN on Settings) leaves chat open,
  and voice only sends chat messages, so it would not get round it; if a lock that closes chat is
  ever added, voice must stop with it ([PLAN.md](../PLAN.md#12-the-small-display)).

Replies are not spoken yet. [PLAN.md](../PLAN.md#12-the-small-display) has the plan for that.
