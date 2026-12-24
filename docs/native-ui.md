# One native screen

Status: **proposal**, with a working prototype in `screen/` (17 December 2026). The prototype has
run on a laptop against the stand-in Hermes, and cross-compiles for the Pi; nothing here has run
on a Pi yet. `docs/tested.md` says what has.

![The prototype at 1280x720: working, a reply, an approval, a hold under way, woken from sleep, pictures, Markdown, the lock screen, the light theme](images/native/1280x720.png)

![The same at 320x240 in 16-bit colour, as the SPI panel shows it](images/native/320x240.png)

Lantern draws its screen twice today:

| | The touch screen | The small display |
|---|---|---|
| Panel | Touch Display 2, DSI, 720x1280 turned to 1280x720 | 2.8-inch ILI9341 on SPI, 320x240, 16-bit |
| Program | `ui/`: Preact in Chromium, under cage | `src/lantern/display/`: Python, a character grid into `/dev/fb1` |
| Cost | 300 to 450 MB of RAM, seconds of boot (PLAN 4.6) | 17 MB, but Terminus bitmap text only: no pictures, no anti-aliasing |

Every feature is built twice and the two look different. This document proposes one program,
`lantern-screen`, written in Rust with [Slint](https://slint.dev), that draws every panel from
320x240 to 1280x720 straight to the display, with no browser. It is one more client of the
local API (`docs/local-api.md`), so the Python service keeps everything it holds now: the
Hermes connection and sign-in, voice and speech to text, the lock screen's widgets and themes,
the MCP server, settings. Security stays in one place.

## Contents

1. [Choosing the toolkit](#1-choosing-the-toolkit)
2. [Architecture](#2-architecture)
3. [Talking to the service](#3-talking-to-the-service)
4. [Drawing on the Pi 4](#4-drawing-on-the-pi-4)
5. [Memory and CPU](#5-memory-and-cpu)
6. [Pictures](#6-pictures)
7. [Animation](#7-animation)
8. [One layout for every size, and input](#8-one-layout-for-every-size-and-input)
9. [Sleep](#9-sleep)
10. [Looks, colours and settings](#10-looks-colours-and-settings)
11. [Building for the Pi and releasing](#11-building-for-the-pi-and-releasing)
12. [Moving over, and what goes](#12-moving-over-and-what-goes)
13. [Testing against a real Hermes](#13-testing-against-a-real-hermes)
14. [Questions, answered](#14-questions-answered)

## 1. Choosing the toolkit

What the desk needs from a toolkit, in order:

1. **Redraw only what changed, and say what that was.** An SPI panel takes about 40 ms for a
   whole 320x240 frame (section 4). Small changes must cost small writes.
2. **Draw 16-bit colour (RGB565) and 32-bit**, without a GPU, at both ends of the size range.
3. **Text that reads well**: shaping, wrapping, fallback fonts, bold and italic runs inside a
   paragraph, at 12 px and at 40 px.
4. **Declared layouts and animation**, so one description adapts from 320x240 to 1280x720 and
   motion is a property, not a hand-written loop.
5. **Our own platform**: we choose how frames reach the panel and where input comes from
   (evdev touch, a Bluetooth keyboard, one GPIO button).
6. **Draw off screen, identically**, for screenshot tests and for Hermes's `look_at_screen`.
7. A desktop window for development, small binaries, Rust, and no C libraries on the device.

| | Slint 1.19 | iced 0.13 | egui | LVGL 9 | Our own (tiny-skia + parley) |
|---|---|---|---|---|---|
| Redraws only what changed, and reports it | Yes: the software renderer tracks dirty regions and returns them | No: whole frames | No: immediate mode, whole frames | Yes | We would write it |
| RGB565 without a GPU | Yes (`Rgb565Pixel`) | No | No | Yes | We would write it |
| Rich text runs, shaping, fallback | Yes (parley; `StyledText`) | Yes (cosmic-text) | Basic | Weak shaping | Yes |
| Declared layout and animation | Yes (`.slint`, `animate`, states) | Elm-style code, animation by hand | Code, by hand | C calls | By hand |
| Custom platform (our event loop, our framebuffer) | Yes, documented (`slint::platform`) | Hard | Hard | Yes | Yes |
| Same pixels off screen | Yes: the same renderer into a buffer | Partly | Partly | Yes | Yes |
| Language | Rust | Rust | Rust | C (Rust bindings lag) | Rust |
| Licence | GPLv3, or royalty-free (not for embedded), or commercial | MIT | MIT or Apache | MIT | MIT or Apache |

**Slint fits best.** It is the only Rust toolkit whose software renderer was built for
microcontrollers driving SPI panels: it keeps a buffer, redraws only the dirty region and hands
it back, which is exactly what fbtft and mipi-dbi need. It still has a real text engine (parley)
and a declared UI language with animation, states and layouts. The repository already removed
an LVGL app once (PLAN section 2); LVGL is excellent on microcontrollers, but its text shaping
and Rust story are weaker. iced and egui are pleasant on a desktop with a GPU and would need the
dirty-region work added before they suited an SPI panel. Writing our own renderer is what the
Python display did, and it is why that display is a character grid.

**The licence is the catch.** Slint is offered under GPLv3, under a royalty-free licence that
covers desktop, mobile and web apps but [excludes embedded systems](https://github.com/slint-ui/slint/blob/master/LICENSE.md),
or commercially. A Pi built into a desk device is an embedded system by Slint's definition, so
the free route for Lantern is GPLv3. In practice:

- `screen/` is `GPL-3.0-only` (its `Cargo.toml` says so). The rest of Lantern stays MIT: the
  service is a separate program that talks to the screen over a socket.
- A release's `lantern-screen` binary is GPLv3, with its source in this repository.
- Anyone who wants to sell a closed desk built on it would need Slint's commercial licence, or
  to swap the toolkit. The UI is kept behind the model and the platform layer (section 2) so a
  swap would replace `ui/*.slint` and `bind.rs`, not the rest.

**Decided (December 2026): GPLv3 for `screen/`, MIT for the rest.** `screen/LICENSE` is the
licence's text, each source file starts with `SPDX-License-Identifier: GPL-3.0-only`, and the
README and NOTICE say which part is which. The Slint layer stays thin (the `.slint` files,
`bind.rs`, `platform.rs`), so moving to iced (MIT) with a dirty-region renderer of our own on
tiny-skia, at roughly twice the work of everything below, stays possible.

## 2. Architecture

```
lantern-screen (Rust, one process, about 20 MB)                 lantern run (Python, as now)
┌────────────────────────────────────────────────────┐          ┌───────────────────────────┐
│ link thread     WebSocket, JSON in and out          │◄────────►│ bridge.py   /ws           │
│ media thread    GET /media, /avatar, /proxy/image;  │◄────────►│             /media ...    │──► Hermes
│                 decode, scale, dither, cache        │  127.0.0.1├───────────────────────────┤
│ model           the protocol's state, plain Rust    │ per-boot │ service.py, conversation, │
│ UI thread       Slint: ui/*.slint, bound in bind.rs │  token   │ voice, MCP, settings.toml │
│   platform      event loop, frame pacing            │          └───────────────────────────┘
│   presenters    DRM | fbdev | window | PNG          │
│   input         evdev: touch, keyboards, one button │
└────────────────────────────────────────────────────┘
```

| Part | What it does | In the prototype |
|---|---|---|
| `main.rs` | Arguments, the platform, the threads | Yes |
| `link.rs` | The WebSocket to the service, the token from `/run/lantern/start-url`, reconnecting, `req` answers | Yes |
| `model.rs` | Everything the events say: link state, profiles, the open chat, the turn, the prompt, settings, theme, widgets. Pure Rust, unit tested, and the third and last copy of this logic (`ui/src/protocol/state.ts` and `display/model.py` go) | Yes |
| `markdown.rs` | Hermes's Markdown into a closed set of blocks (section 3) | Yes |
| `media.rs` | Pictures: fetch, decode, scale once, dither for 16-bit, cache | Yes |
| `bind.rs` | The model into Slint's properties and models; the UI's callbacks into operations | Yes |
| `ui/*.slint` | The screens, declared once: header and state light, chat, approval, lock screen | Yes |
| `platform.rs` | Slint's `Platform`: the event loop, timers, frame pacing, and a presenter per output | Memory (PNG) and the desktop window, run; fbdev written, not yet run on a panel; DRM designed |
| `light.rs`, `dither.rs` | The state light drawn as a picture at the panel's own rate; ordered dither for 16-bit | Yes |
| `button.rs` | The one button's rules (section 8) | Yes, tested; F8 stands in for it |
| `sleep.rs`, `backlight.rs` | Dim, off, lock and what wakes the screen (section 9); the backlight in sysfs | Yes, tested; the backlight not yet on a panel |
| `shots.rs` | A scripted tour against a running service, written as PNGs, with the numbers in section 5 | Yes |
| `input/` | evdev touch (with `touch_calibration`), keyboards (with the gb or us keymap), the GPIO button | Built: `src/touch.rs`, `src/evdev.rs`, `src/button.rs` |
| `wake.rs` | The wake word, off unless `wake_word` is set (docs/configuration.md): the phrase is found on the desk, then a voice message that ends by itself | Not yet |
| `voice.rs` | `arecord` while the button or the screen is held, sent as `voice.*` | Not yet |
| `speech.rs` | Spoken replies (PCM frames) to `aplay` | Not yet |

Threads: the UI thread owns Slint and the model. The link and media threads never touch Slint;
they hand results to the UI thread with `slint::invoke_from_event_loop`. Nothing blocks the UI
thread, so a slow picture or a reconnecting socket never stalls a frame.

## 3. Talking to the service

No protocol change is needed. The screen is exactly what `lantern display` is today: a screen
client of `ws://127.0.0.1:8765/ws`.

- **The token** comes from `/run/lantern/start-url`, which the service writes at every start
  (`LANTERN_URL_FILE` overrides it). The screen runs as the `kiosk` account, which can read it.
  `--url ws://127.0.0.1:8765/ws?t=dev` connects to a development service.
- **Events in, operations out**, as JSON. Operations that need an answer carry `req`, and the
  screen waits for the matching `result`. It sends `alive` every 10 s (the watchdog), and
  `screen` with `chat` or `lock` as it changes.
- **Bytes** come over HTTP on the same port with `?t=<token>`: `/media/<id>`, `/avatar/<profile>`
  and `/proxy/image?url=...`. The screen never reaches the network itself (rule 2): remote
  pictures go through the service's proxy, which already refuses private and tailnet addresses
  and caps size and time.
- **Agent output stays untrusted** (rule 3). There is no web engine, so there is nothing to
  script or navigate. Markdown is parsed with pulldown-cmark into a closed set of blocks
  (paragraph, heading, list item, quote, code, rule, table, picture). Inline HTML is shown as
  the text it is. Each paragraph's runs are rebuilt as escaped Markdown for Slint's `StyledText`,
  which therefore never sees Hermes's own markup (Slint's parser accepts a few HTML tags; this
  keeps them out). Links become a QR code to scan with a phone, as now.
- **Approvals** are answered only with `once` or `deny`, and the service enforces that (rule 4).
  The screen adds its own care, below.

- **Hermes looking at the screen.** The screen says `capture.able` when it connects (not in a
  desktop window, which Slint draws itself), and answers `capture` with a PNG of the frame it
  last sent to the panel, 120 ms after asking so any change in flight is drawn first. It refuses
  while locked, resting, recording or typed into, as the small display does; the service has
  already checked the owner's `hermes_screenshots`.

One addition is worth making later, protocol first (rule 5): `hello` from a screen could say what
it is (`{"op": "screen", "size": [320, 240], "kind": "native"}`), so `desk_status` and a platform
hint can tell Hermes how much room it has.

## 4. Drawing on the Pi 4

The screen implements Slint's `Platform` itself, with the software renderer, and owns the frame
buffer. Each frame Slint redraws only the dirty region into a buffer kept in RAM
(`RepaintBufferType::ReusedBuffer`) and returns that region; a **presenter** copies just that to
the panel.

| Presenter | Panel | How a frame reaches it |
|---|---|---|
| DRM, page flip | Touch Display 2 (`vc4-kms-v3d`) | Two XRGB8888 dumb buffers, flipped at vsync (60 Hz). The dirty region is copied into the back buffer before the flip. The panel is 720x1280 portrait, so the renderer turns the picture (`set_rendering_rotation`), which costs nothing |
| DRM, damage | SPI panel on `mipi-dbi-spi` | One RGB565 dumb buffer, then `DRM_IOCTL_MODE_DIRTYFB` with the dirty rectangle. Only that rectangle crosses the SPI bus |
| fbdev | SPI panel on `fbtft` (what `install.sh --small-display` sets up today; `/dev/fb0` on the desk's kernel 6.18, which has no other framebuffer, so the screen finds it by its driver's name) | `mmap`, and only the dirty rows are written. fbtft's deferred I/O sends the rows whose memory changed, full width. (A `write()` to an fbtft device marks the whole panel dirty, so writes are only the fallback) |
| Window | A development machine | Slint's winit backend, same `.slint` |
| PNG | Tests, screenshots, `look_at_screen` | The same renderer into memory, written as PNG; 16-bit output is quantised exactly as the panel would show it |

**The SPI panel: fbtft or mipi-dbi-spi.** Both work with this design. `fbtft` is what the Pi has
now and needs no new setup, but it lives in the kernel's staging area and fbdev is being wound
down. `mipi-dbi-spi` (`panel-mipi-dbi`) is the maintained DRM driver: it needs a small init file
made with `mipi-dbi-cmd` in `/lib/firmware`, and it flushes by rectangle instead of by row. The
plan is fbdev first (so the Pi on Jack's desk runs it unchanged), then mipi-dbi as the
recommended setup in `docs/small-display.md` once it has been tried on the panel.

**The SPI budget.** A whole 320x240 frame in RGB565 is 153,600 bytes. At the overlay's
`speed=32000000` that is about 38 ms on the wire, so roughly 25 whole frames a second at best;
at 48 MHz, which many ILI9341 modules take, about 35. A 320x40 header strip is 25,600 bytes,
about 6 ms. So:

- Frames are capped at 30 a second on SPI (60 on DSI), and none are drawn when nothing moves.
- Anything that moves for long stays in a small region: the header's state light, the spinner,
  the line being written. Section 7 has the rules.
- A clock at rest redraws once a minute, and only its digits.

**The Touch Display 2** has a GPU, and Slint can use it (its `linuxkms` backend with femtovg on
GLES). The proposal starts with the same software renderer everywhere, because the screenshots
are then the device's pixels and there is one code path. If a whole-screen transition at
1280x720 cannot hold 60 frames a second in software on the Pi, the DSI build switches to
Slint's GPU renderer; the `.slint` files do not change.

## 5. Memory and CPU

| | Chromium kiosk | `lantern display` (Python) | `lantern-screen` |
|---|---|---|---|
| Resident memory | 300 to 450 MB (PLAN 4.6, estimated) | 17 MB at 320x240 (laptop) | Budget 40 MB at 320x240 and 80 MB at 1280x720, with the picture cache. Measured on a laptop: 21 MB and 37 MB (below) |
| On disk | Chromium and its libraries, about 250 MB | Python and the standard library | One 12 MB binary, fonts included, needing only libc |
| Idle CPU | Chromium's timers | One redraw a minute | No frames; one small redraw a minute |
| Boot | cage, then Chromium: seconds | Python start: about a second | A few hundred milliseconds |

Measured from the prototype on an x86-64 laptop (release build), driven against the stand-in
Hermes. These are not Pi numbers; an A72 core is roughly three to five times slower per frame.

<!-- measured -->
| What | 320x240, RGB565 | 1280x720 (640x360 at scale 2), XRGB8888 |
|---|---|---|
| Binary for the Pi (aarch64, release, stripped, `--no-default-features`) | 12.4 MB, of which 1.9 MB is fonts; links only `libc` and `libm` | the same binary |
| Peak resident memory over the tour (including the picture cache) | 20.9 MB | 37.3 MB |
| First frame (the whole screen, an empty chat) | 1.2 ms | 3.3 ms |
| Worst frame in the tour (whole-screen changes: the lock screen fading in, the theme changing) | 6.5 ms | 29.6 ms |
| Mean frame | 0.9 ms (525 frames) | 2.4 ms (666 frames) |
| Frames that touched a tenth of the screen or less (a reply being written, the light, the fill) | 45% of frames, 0.41 ms each | 23% of frames, 0.84 ms each |
<!-- /measured -->

The tour (`screen/src/shots.rs`) opens a new side chat, sends a message that makes the stand-in
use tools, answers nothing on an approval, holds the button part way, puts the screen to sleep
and wakes it with a long press, then shows pictures, a long reply in Markdown, the lock screen
with widgets and the light theme. On a Pi 4 these frame times would be roughly three to five
times longer: comfortably inside 33 ms at 320x240, and inside 16 ms at 1280x720 except for
whole-screen fades (question 5: software first, then measure).

## 6. Pictures

Pictures arrive as `Media` of kind `image` (`/media/<id>`), Markdown images and link previews
(through `/proxy/image`) and avatars (`/avatar/<profile>`).

A reply's pictures can be written several ways, and each is shown in the chat the same way:

| Hermes writes | Where it is turned into a picture |
|---|---|
| `MEDIA:/path/on/the/hermes/host.png` | The service (`media.py`): a `Media` item, its bytes fetched from Hermes |
| `![a fox](/path/on/the/hermes/host.png)` (or `file://`), what image tools save | The service, as a `MEDIA:` tag |
| `![a fox](https://…)` | The screen (`markdown.rs`), through the service's proxy |
| `<img src="https://…">` | The screen, the same way; any other HTML stays text |
| A picture's `https` address alone on a line (ending `.png`, `.jpg`, `.jpeg`, `.gif` or `.webp`, or on an image tool's host such as `fal.media`) | The screen, the same way; an address in a sentence stays text |

These are the forms Hermes's own chat adapters send as pictures (`gateway/platforms/base.py`).
Hermes learns them from `desk_status`'s `pictures`, so "show me a picture of…" needs no tool of
its own. A local path or a page address in the middle of a sentence is never fetched.

1. **Fetched** on the media thread, from the service only, at most two at a time.
2. **Decoded** with the `image` crate (PNG, JPEG, GIF's first frame, WebP) under limits: 8192
   pixels a side and 64 MB of decoding at most. JPEG orientation is honoured. SVG is not drawn;
   it shows as a file card.
3. **Scaled once** to the size it is shown at, in physical pixels, its shape kept: at most the
   chat's text width, and at most about three quarters of the conversation's visible height
   (never under 64 px), so some of the words around it stay in view: a 320x200 picture is 172x108
   at 320x240. Never enlarged past twice its own size, with a Lanczos filter on premultiplied
   alpha. The original is dropped straight after.
4. **Dithered for 16-bit panels**: an ordered (4x4 Bayer) dither as it is scaled, so photos and
   soft shadows do not band; the renderer's own conversion to RGB565 is then exact.
5. **Cached** by source and width in a least-recently-used cache with a byte budget (8 MB at
   320x240, 48 MB at 1280x720). Opening a picture full screen decodes it again at the screen's
   size.

A picture takes a placeholder of the right shape as soon as its size is known, so the
conversation does not jump when it arrives, and it fades in where motion allows.

**Seen whole.** A tap on a picture shows it on its own over the whole screen, as large as the
screen allows with its shape kept, on black, with its description underneath. With a keyboard,
Space or Enter with nothing typed does the same for the newest picture in the last few
messages; Left and Right step through the chat's pictures, and any other key closes it. With
only the button, the menu offers "See the picture"; any gesture closes it.

## 7. Animation

Motion says what is happening; it is never decoration. What moves:

| What | Where | On DSI | On SPI |
|---|---|---|---|
| The state light: calm, breathing while Hermes works, warm when it needs you, grey when away | Behind the avatar, top left | 60 fps, crossfade between states | A pre-dithered picture, stepped at 12 fps, header strip only |
| The avatar's ring while working, the thinking dots | Header | 60 fps | 15 fps |
| A reply being written, at reading pace (the pacer from `ui/src/pacer.ts`) | The last lines of the chat | Each new word | Each new word, its line only |
| A new message: up 8 px and in | The message | 180 ms | Cut |
| The approval card rising, the hold-to-allow fill | Bottom of the screen | 220 ms, 60 fps | 120 ms, 30 fps; the fill at 30 fps (a 160x36 region) |
| Chat to lock screen and back | Whole screen | 300 ms crossfade | Cut |
| A drawer (settings, chats) | Side of the screen | 240 ms slide | Cut, or a 3-frame slide at 48 MHz |

How: a `Motion` global in Slint holds a factor every duration is multiplied by (1 on DSI, 0 for
whole-screen moves on SPI, 0 for everything when the text size is large and motion is turned
down, or the screen is dim). Long-running effects (the light, the ring) are driven by a Rust
timer at the rate the panel affords rather than Slint's every-frame tick, so on SPI they cost
one small strip a few times a second.

On 16-bit colour, wide dark gradients band. The state light stays small and bright near its
centre, as in `mini.css`, and on SPI it is drawn as a picture dithered once per colour instead of
a live gradient.

## 8. One layout for every size, and input

**Sizes.** The panel's size in logical pixels picks a layout; the text size setting picks the
type scale:

| Class | Logical size | Scale | Layout |
|---|---|---|---|
| `mini` | 480 or less on both sides: 320x240, 240x320, 480x320 | 1 | One column. A 40 px header: the avatar with its state light, Hermes's name or what it is doing, the time. Drawers from the right. PR #3's `mini.css` is the reference |
| `wide` | Landscape, wider than 480: 1280x720 at scale 2 is 640x360 | 2 on the Touch Display 2 | The panel beside the chat (`Presence.tsx`): avatar, clock or tools, actions |
| `tall` | Portrait, taller than 480 | 2 | A top bar over the chat |

The `.slint` components are shared; a `Layout` global carries the class and sizes, and the
few places that differ (header or panel, drawer or sheet) switch on it.

**Touch.** evdev, as the Python display reads it now: the Touch Display 2's capacitive panel, or
the ILI9341's resistive layer through `ads7846` with the saved `touch_calibration`. Touches
become Slint pointer events, so scrolling and buttons work as they do on a desktop. Built
(`src/touch.rs`): a press needs enough pressure and two readings that agree, and ends 60 ms after
the pen lifts. The first touch on a panel with no `touch_calibration` opens four rings: three give
the map, the fourth has to land where the map says, or it starts again and nothing is saved.
Holding the bar at the bottom talks (250 ms, so a tap does nothing); letting go sends, sliding up
60 px cancels. Allow once needs its whole hold by touch too, and sliding off it ends the hold.

Nothing needs a keyboard. With none plugged in (or always: `touch_keyboard`), a tap on the bar
opens one on the screen (`src/pad.rs`): letters, two pages of symbols that between them have every
character a password can, and Send. It writes messages, commands, answers and a setting's own
value. A question or an approval that arrives closes it, and what was typed stays in the message
box. On a desk that is not set up, **Set up** takes the address (kept only if a Hermes answers
there, and with a warning if it is not encrypted), then the user name and password, which is shown
as dots until **Show**. The screen locking forgets a half-typed password, and Hermes cannot take a
picture while anything is being typed. **Stop** in the header ends a reply being read aloud;
**Longer answer** is in the menu; the sides of a picture step to the next; lists have a cross.

**Keyboard.** evdev with the gb or us keymap (from `/etc/default/keyboard` or `display_keymap`),
grabbed so keys never reach the console, as in PR #5. The Logitech K380 is a Bluetooth HID
device, so it is one more `/dev/input/event*`, found again when it reconnects. The keys, as the
prototype has them (`screen/src/keys.rs`):

| Key | In a chat |
|---|---|
| Typing, Enter | Into the message box, which keeps the focus; Enter sends |
| Space or Enter with nothing typed | Like the one button, with a tap and a hold of their own: hold to talk, let go to send. A tap shows the newest picture whole (section 6), if there is one |
| Ctrl+, | The menu, and every setting (section 10). Up and Down move, Enter or Right chooses, Esc or Left goes back |
| Esc | Clears what is typed; with nothing typed, stops Hermes. While recording, cancels |
| Up, Down, Page Up, Page Down | Scroll the conversation a page |
| Ctrl+O | Earlier chats: Up and Down move, Enter opens, Esc closes. "Back to the chat" is last |
| Ctrl+N | A new chat |
| Ctrl+L | The longer answer, after a short one |
| Ctrl+U | Clears what is typed |
| Left, on a fresh chat with nothing typed | Back to the earlier chat |

Any key wakes a sleeping screen or opens the lock screen and does nothing else.

**One button** (a `gpio-key` on GPIO 26, a one-key USB pad, or the `button` setting's key) has
three gestures: a press, two quick presses (the second within 0.3 s of letting go of the first),
and a hold (0.4 s). What each does is a setting, `button_press`, `button_double` and
`button_hold` (`[keys]`), which the owner, the menu and Hermes may change; each is one of `ok`,
`next`, `back`, `menu`, `none`, and the hold may also be `talk`. What those mean depends on
where you are (`screen/src/button.rs`):

| | Chat | Lock screen | Menu, a setting's page, earlier chats | Question | Approval |
|---|---|---|---|---|---|
| `ok` | The menu | Opens it | Chooses the row in focus | Answers with the choice in focus | Deny answers; Allow once asks for a hold |
| `next` | The menu | Opens it | The next row, round to the first | The next choice | Moves between Deny and Allow once |
| `back` | Stops the reply; on a fresh chat, back to the earlier one | Opens it | Back a step, or closes | Nothing | Deny |
| `menu` | The menu | Opens it, then the menu | The next row | The next choice | Moves between Deny and Allow once |
| `talk` (the hold) | Push to talk while held; let go to send | Push to talk | Chooses, once: let go before the next | Fills a ring over 1 s, then answers | Fills a ring over 1 s, then answers the one in focus |

A picture seen whole closes with any of them but `none`. As it comes, a press is `next`, two
presses are `none` and the hold is `talk`, which is the button as it was: a tap opens the menu
and moves, a hold talks and chooses. With `button_double` at `none` a press acts at once; with it
set, a press waits 0.3 s to see whether a second follows. The hints on the empty chat, in the menu
and in the chats list follow the settings ("Hold: next. Twice: choose. Tap: back").

Jack's one-key pad, where a press cancels, two presses are OK and a hold is the settings:

```toml
[keys]
button = "f13"          # the key the pad sends, one that never types
button_press = "back"
button_double = "ok"
button_hold = "menu"
```

![At 320x240, with those gestures: a hold moved the focus to Allow once, and two presses chose it, which only asks for the hold that allows](images/native/320x240-approval-confirm.png)

**Allow once is never one gesture.** The card starts on Deny, so something must move the focus
across first, and then a whole hold answers: one second, with the ring filling. When the hold is
`ok` or `talk`, that hold is the hold itself, as before. When `ok` is a press or two presses,
choosing Allow once turns its label to **Hold to allow** and waits five seconds for a whole
hold of the button; a shorter press, a move, or the time running out lets it go, and nothing is
answered. So an accidental press never answers anything but Deny, a stray hold on the first card
can only deny, and a press (or the first of two) that began before the card appeared answers
nothing. `button.rs` tests every setting of the three gestures for that.

**The button cannot be locked out.** One gesture must move through a list (`next` or `menu`)
and one must choose (`ok`, or `talk` on the hold), and every page of the menu has a **Back**
row. The service refuses a change that breaks that, from the menu, `lantern config` or Hermes;
a file edited by hand that breaks it gives the three their defaults, and so does the screen.

Space and Enter with nothing typed keep a tap (the picture just sent, section 6) and a hold
(push to talk), whatever the button's gestures are. A one-key USB pad usually shows up as a
whole keyboard: program it to send a key that never types, such as F13, and set `button` to
that, so its presses are the button and never typing.

The same rule holds for the other inputs:

- **Touch**: Deny is a tap. **Allow once must be held** for 0.6 s while its fill runs; let go
  early and nothing is sent. Neither button listens for 0.3 s after the card appears or the
  screen wakes (the waking touch does nothing else).
- **Keyboard**: focus starts on Deny; Left and Right choose, Tab and the other arrows move, Enter
  or Space answers the one in focus as it is let go (only if it went down on this card once it
  was listening), and Esc denies.

PR #5 made the small display's button **tap = allow once** by default (`button_approval =
"tap"`). That does not meet the rule above, so the native screen has only the hold behaviour,
and the stack's default is `hold` now (PR #14); `tap` stays for the Python display alone. The
small display keeps its own tap and hold for now and does not read the three gesture settings.

## 9. Sleep

The screen sleeps on its own, with the settings the service already has (`brightness`,
`dim_after_s`, `off_after_s`, `lock_after_s`, `quiet_start`, `quiet_end`; PR #6 moves them into
`[sleep]` in `settings.toml`). Today the web screen and the Python display only draw a dark
screen; the native screen switches the backlight off.

| When | The screen | The backlight |
|---|---|---|
| In use | On, drawing | `brightness` |
| `dim_after_s` without a touch, key or press | Dim, still drawing | 30% of `brightness` (at least 5%) |
| `off_after_s` without use, or `dim_after_s` in quiet hours | **Off: no frames drawn at all** | Off |
| `lock_after_s` without use (and not working or asking) | The lock screen | |

- **Going off locks**, when the lock screen is on (`lock_after_s` above 0), so a sleeping desk
  wakes to the clock rather than the conversation. Not while a prompt waits: the card stays
  where it was.
- **While Hermes works or asks**, or a voice message is being recorded, the screen does not go
  to sleep (except in a scheduled off period, below).
- **What switches it off**, in order: the panel's backlight in `/sys/class/backlight/`
  (`bl_power` 4 for off, 0 for on, and `brightness` scaled to `max_brightness`); fbtft makes one
  when the overlay names a backlight pin, and the Touch Display 2 has its own. Otherwise the
  framebuffer's own `FBIOBLANK`, when the driver supports it. Otherwise the screen draws black
  (or a dark veil for dim) and stops drawing. The `--backlight` option, and `display_backlight`
  in `[display]`, choose a device when there are several; `none` turns this off. A udev rule
  (`SUBSYSTEM=="backlight"`, giving the `video` group write access to `bl_power` and
  `brightness`) lets the `kiosk` account switch it without root: `screen/device/` installs it
  for now, and it moves to `device/system/` with step 1.
- **On the desk's ILI9341** (fbtft, kernel 6.18), as found on the Pi: the overlay's `led_pin`
  makes `/sys/class/backlight/fb_ili9341`, with `max_brightness` 0, so it is on or off and
  nothing between; dim is the veil. `bl_power` is root's until the rule above. `FBIOBLANK` fails
  with `EINVAL`, so the Python display's "off" has only ever drawn black, with the backlight on.

**Waking.** Any touch, key or button press wakes the screen, and **the waking input does
nothing else**: while the screen is dim or off, a layer over everything takes the first touch,
keys are caught before anything focused sees them, and the button's waking press is spent until
it is let go, however long it is held (the tour holds it 1.5 s over an open approval and checks
that nothing was answered). A card that was on screen starts again on Deny and ignores answers
for 0.3 s, as when it first appears.

Hermes wakes it when it needs you: a prompt (an approval or a question) at any time except a
scheduled off period, and a new message (`attention`) outside quiet hours.

**A schedule.** Quiet hours already exist (`quiet_start`, `quiet_end`): in them the screen goes
straight from on to off and messages do not wake it. The native screen adds one setting,
`off_during_quiet` in `[sleep]` (in `settings.toml`, `hello.settings` and `docs/configuration.md`
since this PR):

```toml
[sleep]
quiet_start = "23:00"
quiet_end = "07:00"
off_during_quiet = true   # off overnight: nothing from Hermes lights it, and a touch lights it for 30 s
```

With `off_during_quiet`, the screen stays off for the whole quiet period, even with a prompt
waiting (the card is there in the morning; Hermes's own approval timeout still applies), and a
touch, key or press lights it for 30 seconds at a time. An older service that does not send the
key reads as false. The web screen and the Python display keep quiet hours as before.

## 10. Looks, colours and settings

The config work (PRs #6, #7 and #8, and the layers and widget styles after them) makes
`/etc/lantern/settings.toml` and `/etc/lantern/themes/*.toml` the files people and agents edit.
The screen does not read or check those files itself. The service already does, and sends
the result:

| The screen needs | It comes from | Notes |
|---|---|---|
| Colours | `hello.theme` and `theme` events: `{from, preset, accent, on_accent, background, aura: {idle, working, waiting}}` | Already checked for contrast and black edges by `theme.py`. The screen fills in its surfaces and text from these, as `ui/src/app.tsx` does: accent everywhere, background and aura in the dark theme only |
| Dark, light or auto, text size, sleep, lock, quiet hours, the button | `hello.settings` and `settings` events | The same keys the web screen and the display read today, plus `off_during_quiet` (section 9) |
| Typeface | the `font` setting | The screen loads the family's files from `/etc/lantern/fonts/<Family>/` (at most 12 `.ttf` or `.otf` files of 8 MB each, the folder's name being the family's; or a family the system has) into its font collection when `font` changes, with no restart (Chromium needs `fc-cache` and a restart). A family Hermes downloads (`install_font`, PR #18) lands there too. Its own fonts, Inter and JetBrains Mono (OFL), are built in |
| Which panel, rotation, which touch device, keyboards, keymap | `[display]` in `settings.toml`: `display_fb`, `display_rotate`, `display_touch`, `display_keys`, `display_keymap`, `display_theme` | File only, read once at start, exactly as `lantern display` reads them now. This is the only part of the file the screen reads |

So a look file written by hand or by Hermes changes the native screen within the same two
seconds it changes the web screen, with nothing new in the config work. `display_font` stays the
Python display's alone (PSF fonts are for the character grid). The `accent` setting colours the
native screen too, when the look has no accent of its own: amber, green, blue, white or a hex
colour, with the words on it chosen light or dark by its brightness. What the native screen
would add to the schema, through the config work rather than here: `motion` (`auto`, `full`,
`light`, `off`) and `screen_fps`. `off_during_quiet` (section 9) and `display_backlight` are in
the schema already, from this PR.

### What Hermes changes, as it changes it

Everything Hermes can do to the desk through its tools (PR #17's `lock_screen`,
`change_settings`, `restore_defaults`, `new_chat`, `open_chat`, PR #18's fonts, and the widgets
and looks before them) reaches the screen as the events it already reads, and shows at once:

| Hermes | The native screen |
|---|---|
| `lock_screen` | A `lock` event: the lock screen at once, closing the menu, a picture or the chats list and dropping a recording. With `screen_off`, the backlight goes off too, and stays off through Hermes's own events until a person touches the desk or Hermes asks something |
| `change_settings`, `restore_defaults` | A `settings` event: text size, theme, accent, font, sleep and the rest apply where they are, and an open menu shows the new values |
| `set_theme`, `reset_theme` | A `theme` event: colours, the aura and widget colours |
| `set_widgets`, `put_widget`, `update_widget_data`, `remove_widget` | A `widgets` event: the lock screen's cards, each in its own colours when it has a `style` (an accent for its number and title, a darker card), as the web lock screen draws them |
| `new_chat`, `open_chat` | The chat events every screen gets |
| `install_font` with `use` | A `settings` event naming the new family, whose files are in `/etc/lantern/fonts/` by then |

Nothing Hermes has unlocks the desk, answers a question, or changes `lock_after_s`: the service
refuses those (`config.OWNER_ONLY`, `hermes_may_not`). The desk has no PIN; the lock screen is
the clock and the widgets, and a person's touch, key or press opens it.

### The menu, and every setting on the screen

![At 320x240: the menu, a setting's page, a typed value the service refused, a picture in the chat and seen whole, and the lock screen with Hermes's widget colours in the typeface Hermes chose](images/native/320x240-menu.png)

Ctrl+, (or the button: a tap, as it comes, or the gesture set to `ok`, `next` or `menu`; or the
dots in the header) opens a menu over the chat. It starts
with what is done often, then has every setting in `settings.toml`, grouped as the file is:

- **Back to the chat, See the picture** (when there is one near the end), **Earlier chats, New
  chat, Lock the screen**.
- **Each setting**, with its value now. Choosing one opens its page: what it does, who may
  change it ("Hermes may change this too", "Only you can change this. Hermes cannot.", or
  "Changed in settings.toml only: lantern config set ..."), its choices with the one in use
  marked "Now", **Restore default: ...** when it is not the default, and **Type another...** for
  settings that take any text (a colour, a family, a device), with a keyboard. Choosing saves it
  at once; the service writes `settings.toml` and every screen follows.
- **Restore all defaults**, last, which asks first ("Keep them as they are" is in focus). It puts
  back every setting a screen can change and drops Hermes's colours; the touch calibration
  stays, and file-only settings are left alone.

The screen asks the service what to show (`settings.describe`, `docs/local-api.md`, "A settings
screen"): every setting with its label, kind, choices, default and who may change it, so the
menu never has its own list to fall out of step, and a setting added to `config.py` appears in
it. File-only settings (the panel, the keyboards, speech to text) are listed and can be read,
not changed, from the screen. While the menu is open, a question or an approval from Hermes
closes it.

## 11. Building for the Pi and releasing

- **Target**: `aarch64-unknown-linux-gnu`, Raspberry Pi OS Lite 64-bit (Trixie, glibc 2.41; also
  Bookworm, glibc 2.36).
- **No C libraries on the device build.** Slint's software renderer, parley, the `image` crate,
  tungstenite, evdev and DRM through ioctls are all Rust; the window backend (winit) is a
  development feature only. So cross-compiling needs only a linker.
- **How**: `cargo zigbuild --release --target aarch64-unknown-linux-gnu.2.36
  --no-default-features`, from an ordinary x86-64 runner. Zig's linker pins glibc 2.36, so one
  binary runs on Bookworm and Trixie. Tried: 2.5 minutes from clean on an 8-core laptop, 12.4 MB,
  and `readelf` shows it needs only `libc.so.6` and `libm.so.6`. Fontconfig, for the `font`
  setting's system fonts, is opened at run time if present and skipped if not. The repository is public, so GitHub's free
  `ubuntu-24.04-arm` runners are the fallback if zig ever gets in the way (a native build there
  links against glibc 2.39, which Bookworm lacks).
- **CI** (`.github/workflows/screen.yml`, in this PR): `cargo fmt --check`, `clippy`,
  `cargo test` (the model, Markdown, the button's and sleep's rules, the light, the scaler), the
  screenshot tour against the stand-in Hermes (its PNGs kept as an artifact), then the release
  build for aarch64, also kept as an artifact. The screenshots are not compared with saved ones
  yet; that comes once the design settles.
- **Release**: `device/build-bundle.sh` takes the aarch64 binary into the bundle as
  `bin/lantern-screen`; the bundle is signed with minisign as now, so the device's update and
  rollback (PLAN section 6) cover the screen too.
- **On the device**: `lantern-screen.service`, as the `kiosk` account in `video`, `render`,
  `input` and `audio`, after `lantern.service`; `Restart=always`, and a systemd watchdog in place
  of the kiosk's `alive` watchdog. It replaces `lantern-kiosk.service` and
  `lantern-display.service`.

## 12. Moving over, and what goes

| Step | What | Done when |
|---|---|---|
| 0 | This proposal and the prototype in `screen/` (this PR). Nothing on the device changes | Jack agrees the direction and the licence |
| 1 | **The small display first**, the Pi on the desk now: fbdev presenter, evdev touch, keys and the button, voice, setup, sign-in and pairing screens, the fresh chat and earlier chats (PR #7). `install.sh --screen native` next to `--small-display` | Runs on the ILI9341 on fbtft and mipi-dbi, measured; `docs/tested.md` says so |
| 2 | **The Touch Display 2**: the wide layout, sheets (settings, chats, profiles), the message menu, slash command palette, link cards and QR, audio player and spoken replies, an on-screen keyboard (the largest new piece), code highlighting | Everything in the README's feature table works on the native screen |
| 3 | **Native by default** for both panels, the old two kept one release as `--screen web` and `--screen text` | One release with no regressions reported |
| 4 | **Remove the duplicates** (below) | `make test` and CI no longer build or test them |

What step 4 removes:

- `ui/` entirely: the Preact app, its mock, Vitest and Playwright tests, `package.json`.
- `src/lantern/display/` except `talk.py`, `mic.py` and `link.py` (`lantern talk` stays a
  command), and `src/lantern/fonts/` (Terminus).
- `device/kiosk.sh`, `device/console.sh` if nothing else needs it, cage, Chromium and the emoji
  fonts from `install.sh`; `lantern-kiosk.service` and `lantern-display.service`.
- In `bridge.py`, serving the built UI (`/`, `/assets/...` and the cookie); `/ws`, `/media`,
  `/proxy/image` and `/avatar` stay.
- `docs/small-display.md` and the UI parts of the README become `docs/screen.md`; AGENTS.md's
  layout table and rules 3 and 8 are updated.

The service, the local API, `settings.toml`, looks, widgets, voice and the MCP server do not
change.

## 13. Testing against a real Hermes

The stand-in Hermes (`make fake`) covers everyday work. For the real thing, nobody pastes a
password into a chat, and tests never post to the real main chat (rule 6).

**A dedicated test Hermes.** Hermes's dashboard has one sign-in per Hermes (the
`HERMES_DASHBOARD_BASIC_AUTH_*` settings), and its profiles are
[not a security boundary](https://hermes-agent.nousresearch.com/docs/user-guide/features/web-dashboard),
so a test profile on the real Hermes would still hold a key to everything, email included. The
safe version is a second, small Hermes for tests: its own `HERMES_HOME` and port on the same
VPS, its own dashboard password, a cheap model, and no email, messaging or file tools. The
desk's approval tests then cannot reach anything real.

**On a development machine**, the details live in a file only you can read, never in the
repository:

```sh
install -m 600 /dev/null ~/.config/lantern/e2e.env
$EDITOR ~/.config/lantern/e2e.env
#   LANTERN_E2E_URL=https://hermes-test.example.ts.net
#   LANTERN_E2E_USERNAME=desk-test
#   LANTERN_E2E_PASSWORD=...
make screen-e2e-real
```

`make screen-e2e-real` (to be written in step 1; not in this PR) reads that file, signs a throwaway `LANTERN_HOME` in with
`LANTERN_PASSWORD` from the environment (the service already accepts it, and never prints it),
turns on side chats there, opens a new side chat, drives the screen headless through a reply,
an approval it denies and a picture, saves the screenshots, deletes the side chat with
`session.delete`, signs out and removes the throwaway home.

**In GitHub Actions**, the same values are repository secrets, set from a terminal so they never
touch a chat or the shell history:

```sh
gh secret set LANTERN_E2E_URL
gh secret set LANTERN_E2E_USERNAME
gh secret set LANTERN_E2E_PASSWORD   # gh reads it from the prompt
gh secret set TS_OAUTH_CLIENT_ID     # a Tailscale OAuth client with an ephemeral tag:ci key,
gh secret set TS_OAUTH_SECRET        #   allowed only to the test Hermes's port
```

The job runs only by hand (`workflow_dispatch`) and on `main`, never for pull requests (forks
get no secrets anyway), joins the tailnet with `tailscale/github-action` as an ephemeral node,
and does what the local target does.

## 14. Questions, answered

Jack's answers, December 2026:

1. **GPLv3 for `screen/`**: yes. `screen/` is GPL-3.0-only and the rest of Lantern stays MIT
   (section 1). The Slint layer stays thin, so a change of toolkit stays possible.
2. **The button on approvals**: hold, everywhere. The stack's `button_approval` already defaults
   to `hold` (PR #14). The native screen has only that behaviour; `tap` is not offered there.
3. **SPI driver**: stay on fbtft for now. mipi-dbi-spi is a separate experiment, later.
4. **The test Hermes**: yes, a separate, sandboxed Hermes for live tests, never the real one,
   which has email. Until it exists, the tests on the desk use the stand-ins through
   `screen/device/try.sh`.
5. **The Touch Display 2's GPU**: software first, measure on the Pi, then decide.
6. **Sleep's schedule**: yes. `off_during_quiet` (`[sleep]`) and `display_backlight`
   (`[display]`, file only) are in the settings now.
