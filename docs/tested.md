# What has been run, and on what

Written down so you know what you are standing on. Anything not listed here has not been run.

## Against a live Hermes (19 November 2026)

Hermes Agent 0.22.5 (release 2026.9.24) on a VPS, reached over Tailscale through `hermes dashboard`
with a username and password. Run from a Linux laptop with the service's own code. Every test
turn happened in a throwaway side chat that was deleted afterwards with `session.delete`; the
main chat was only read.

| Check | Result |
|---|---|
| Native sign-in (PKCE: authorize, password-login, token) | Works; tokens last 12 hours |
| WebSocket ticket with a bearer token | Works |
| Socket mode | Plain gateway (no session authority), `heartbeat: true`, `change_events: true` |
| `gateway.ping` | Answered |
| `profiles.list` | Both profiles; the default one has its main chat ("Bot Chat"), the other has none yet |
| `profiles.get_asset` (avatar) | The default profile's avatar, a 93 KB PNG |
| History (`/api/sessions/{id}/messages?order=latest`) | Works. The newest rows of a busy main chat are mostly tool calls, hence pages of 120 rows |
| A side chat (`session.create`, source `lantern`) | Created; `idempotency_key` was accepted |
| A streamed turn | `turn.delta` is cumulative and its last value equals the finished reply exactly |
| Streaming speech (`/api/audio/speak-stream`) | Works: 24 kHz PCM. **First audio after 2.5 to 2.7 s** (OpenAI voice, one sentence at a time) |
| One-shot speech (`/api/audio/speak`) | Works: MP3, 24 kHz, about 2.4 s for a short line |
| Compaction (`session.compress`) | Works on a side chat |
| Deleting a session | `session.delete` over the WebSocket works; `DELETE /api/sessions/{id}` answers 409 `client_upgrade_required` |

Slash commands against the live Hermes (19 November 2026), in a throwaway side chat (Hermes does
not store an empty side chat, so nothing was left behind):

| Check | Result |
|---|---|
| `commands.catalog` | 215 commands (115 of them skills); 38 carry a `desktop` flag (`advanced`, `composer-voice`, `hidden`, `settings`, `terminal`) and are left out on the desk |
| `/usage`, `/status`, `/context` through `slash.exec` | Answered in 0.0 to 0.3 s |
| `/help` through `slash.exec` | **Never answered**: Hermes hands it to its command worker, which did not start on this host, and other calls on the session waited behind it. The desk now answers `/help` itself from the catalogue (as Hermes's desktop app does) and gives up on any command after 45 s with a plain message |
| Sending `"/usage"` with its leading slash | Stalled once; the desk now sends it without, as the desktop app does |

Checked against Hermes v0.22.5's source (tag `v0.22.5`, commit `bf0203a7`), not run live: the
slash-command calls (`commands.catalog`, `slash.exec`, `command.dispatch`), the
session-authority fixes, `approval.settled`, the speech fallback and `thinking.delta`.

Not yet run live:
- Approvals and questions from the agent.
- Media the agent sends (`MEDIA:` tags) and link previews of real pages.
- Opening the main chat from the desk.
- Commands that need Hermes's command worker, and a session-authority socket at all.
- Setting up from a real phone over a real home network.
- Whether a `platform_hints.lantern` entry shapes replies there (milestone 0, needs the hint added to
  your `config.yaml` first).

## On a development machine

Linux (x86_64), Python 3.12, Node 22, against `lantern fakehermes`:

- The Python suite: 138 tests, 35 to 55 s (65 of them for the small display, its touch and voice
  messages, below). It covers:
  - sign-in, refresh and the saved password;
  - every operation in `docs/local-api.md`;
  - re-sent chunks dropped, media served with Range, approvals limited to "once" and "deny";
  - questions, activity from another device, paging, compaction, streaming speech;
  - reconnecting after a drop, and the bridge's token;
  - a message sent while a chat is being switched lands in the new chat;
  - addresses as people type them (25 cases: typos, missing schemes, pasted routes, ports, IPv6,
    credentials refused) and `setup.check` finding the stand-in Hermes;
  - slash commands: the catalogue without terminal-only commands, output as a card, a command
    that expands into a prompt, `/new` only with conversations on;
  - setting up from a phone: the page, a wrong code refused, the right one (any case or spacing)
    signing the desk in, and the page closing afterwards.
- The screen, at scale 2 in Playwright's Chromium, in landscape (640x360 CSS pixels, the panel's
  1280x720 turned, as the desk stands) and portrait (360x640):
  - 31 unit tests: Markdown and sanitising, including XSS payloads; the typing pace; protocol state;
  - portrait screenshot and flow tests against the UI's own mock, in both themes and three text
    sizes, including the keyboard (shortcuts, bringing back your last message, focus staying in
    sheets, an approval focusing Deny), the mouse (the pointer showing and hiding), the command
    palette, simple mode, address checking and setting up from a phone;
  - landscape tests: every main screen in both themes and large text (the thinking animation, the
    command palette and the phone setup included), plus checks that the
    panel lists the tools once, that an approval replaces the message box and moves Stop to the
    panel, that sign-in fits without scrolling, and that turning the screen swaps the panel for
    the top bar;
  - screenshots compare colours tightly (`threshold: 0.05`), so a change between navy and true
    black is caught;
  - 7 tests of the built UI against the real service and the stand-in Hermes. They cover the main
    chat with its avatar, streaming with tool chips, pictures, audio and files from `MEDIA:` tags,
    an approval, a new chat getting its title, slash commands, and reading aloud.
  - 106 Playwright tests against the mock in all, stable over repeated runs.
- A release bundle built with `device/build-bundle.sh` (580 KB). Its checksums verify, and the wheel
  installs into a clean virtualenv. The UI packaged inside it is served with the token check.
- `device/install.sh`'s edits to `config.txt` and `cmdline.txt`, run twice on copies of Raspberry Pi
  OS's files: one marked block, nothing doubled.
- ShellCheck on every script: clean.
- Turning the screen: the kiosk's in-cage step against a stand-in `wlr-randr` (it turns the first
  output, or leaves it for portrait, then starts the browser), and the installer's display step
  run into a scratch directory for 90 and 270 degrees.

## The small display, on a development machine (15 December 2026)

Linux (x86_64), Python 3.12. `lantern display` drew into a pretend framebuffer (a plain file of
the right size), into memory and into PNG pictures; there was no panel.

- **Following the service end to end:** against `lantern run` and the stand-in Hermes, over the
  screen's WebSocket with this boot's token (read from a start URL file, as on the device) and
  over the Unix socket. A message sent by another client appeared, with Hermes's reply. A wrong
  token is refused, and the display then says "Starting Lantern".
- **Drawing:** the bundled Terminus fonts load (both PSF versions); text in RGB565 matches pixel
  for pixel; turning the picture by 90, 180 and 270 degrees puts every pixel where it belongs; the
  framebuffer gets only the rows that changed (a whole first frame, then 3 rows, then none).
- **Every sample screen** (13 scenes) at 320x240, 240x320, 480x320, 800x480 and 128x64, in the
  dark, light and mono themes, without errors. The 320x240 and 240x320 screens, compact text,
  480x320, 800x480 and 128x64 were looked at by eye.
- **Behaviour:** the 2.8-inch layout (10x20 text, 30 columns by 9 lines; 8x16 for the header
  and status line); a long reply turning its own pages and stopping on the last; the newest lines
  in view while a reply is written; resting, then off, then woken by a new turn; quiet hours;
  an approval shown but not answerable; the panel chosen over HDMI from a pretend
  `/sys/class/graphics`, and waiting early in a boot for a panel's driver.
- **The command:** `lantern display --demo code --png ...` writes a valid PNG.
- **Cost:** 1.5 to 2.3 ms to draw a 320x240 frame and 2.3 to 3.3 ms with turning it and writing it
  out; 1 to 14 rows written a frame while the status line animates; 17 MB resident. A Pi 4 will be
  slower; not yet measured there.
- **Packaging:** the wheel carries `lantern/display/` and the fonts, and `lantern display --demo`
  works from a clean virtualenv with the wheel installed.
- **The installer's `--small-display` edits** to `config.txt` and `cmdline.txt`, on copies of
  Raspberry Pi OS's files: the `--overlay` lines in the marked block, run twice with nothing
  doubled; run again without `--overlay`, the lines kept; switched back to the Touch Display 2 and
  then to the small display again; the splash tokens removed. `--overlay` refuses anything but
  one `dtoverlay=` or `dtparam=` line.
- ShellCheck on `install.sh`, `console.sh` and `lantern-admin`: clean.
- The `fbtft` and `ads7846` overlay parameters in `docs/small-display.md` were checked against
  the Raspberry Pi kernel's overlays README (`rpi-6.12.y`), not on a Pi.

## Touch and voice on the small display, on a development machine (16 December 2026)

Linux (x86_64), Python 3.12. No panel, touch layer, microphone or OpenRouter key: touches were
raw input events written into a pipe, the microphone a stand-in that plays a recorded tone, and
OpenRouter a stand-in HTTP server on 127.0.0.1 (`tests/test_voice.py`).

- **Touch reports:** `input_event` records parsed with `struct`, also when split across reads; a
  touch starting after two steady readings and ending 60 ms after the pen lifts, with a flicker of
  contact in between kept as one touch; light pressure ignored; the panel found by name in a
  pretend `/sys/class/input`.
- **Calibration:** three taps on a turned and mirrored layer give a matrix that maps any point
  back to within a millionth of a pixel; taps in a line are refused. `Display.calibrate` read
  three taps from the pipe and the matrix was saved through `settings.set`.
- **What a touch means:** taps on either half turn pages; a hold of 250 ms records and letting go
  sends; a tap or a swipe throws its audio away on the display; sliding away cancels; a tap while
  transcribing cancels; the touch that wakes the screen does nothing else, nor does one in the
  0.3 s after; a button answers only when pressed and released on it, not in the 0.3 s after it
  appears.
- **End to end with the service and the stand-in Hermes:** holding the display (touch through the
  pipe) recorded, showed Listening, sent the audio as it came, and the transcript appeared as the
  user's message, with Hermes's reply; a quick tap sent nothing anywhere; the display's Allow once
  button answered an approval, and a press in its first 0.3 s did not.
- **The service's voice operations:** the request to OpenRouter carries the model, `language`,
  `data_collection: "deny"`, the provider order and a valid 16 kHz mono WAV with the silence
  trimmed; a second message reuses the kept-alive connection; refused without a key, while Hermes
  answers, and for oversized parts; cancelling while listening or transcribing sends nothing to
  Hermes; silence gives "I didn't catch that." without calling OpenRouter; a slow answer gives up
  with a plain message; a refused key and an unreachable OpenRouter say so; `voice.check` sends a
  fresh `hello` once a key is saved. **The key appeared in no event, result or log line, and
  neither did the transcript**, with every logger at DEBUG.
- **The key on the command line:** `lantern stt-key` reads standard input, writes the file at mode
  0600, prints nothing of the key, refuses the key as an argument, and `--clear` removes it.
- **The microphone:** the USB card found from a copy of a Pi's `/proc/asound` (by its card name,
  ahead of HDMI audio), the setting taking precedence; a missing `arecord` says what to install.
  `arecord` itself was not run.
- **The screens** (20 sample scenes, among them approval buttons, pressed, listening,
  transcribing, a voice error and calibration) at every size and theme without errors; 320x240
  and 240x320 looked at by eye at 2x in the dark and light themes.
- ShellCheck on `install.sh`, `console.sh` and `lantern-admin`: clean.

## The small display's app layout, on a development machine (16 December 2026, later)

Linux (x86_64), Python 3.12, Node 22. Still no Pi, panel, touch layer, microphone or OpenRouter
key.

- **Every sample screen** (27 scenes) drawn at 320x240, 240x320, 480x320, 800x480 and 128x64, in
  the dark, light and mono themes, at compact, comfortable and large text: no errors, and **no
  text cut off** anywhere (the tests now fail if any is, `Painter.overflow`). Looked at by eye at
  2x: every scene at 320x240 dark; the main ones at 320x240 light and mono, at 240x320, compact
  and large; and 800x480 and 128x64.
- **Layout:** 10x20 replies, 30 columns and 9 lines on a full page at 320x240 between a 20 px
  bar and a 22 px dock (compact: 38 by 11; portrait: 28 by 16); pages break between blocks,
  never after a heading, and not a third empty to keep a heading with its text.
- **Motion:** a page turn is three frames of about 190 rows, then nothing until the next page is
  due; a new exchange rises for three frames; the working dots change 5 rows five times a
  second; a still screen asks for no frame until the clock's minute.
- **Cost:** 1.4 to 3 ms to draw a 320x240 frame in RGB565 (0.4 ms resting), 18 MB resident. A
  Pi 4 will be slower; not yet measured there.
- **End to end:** `lantern display --png` following `lantern run` and the stand-in Hermes over
  the screen's WebSocket with the boot token: the last exchange, then a new message as a bubble,
  the bubble of dots while Hermes worked, the tool in the dock, and the reply on its card. The
  Python suite covers the rest against the service (a conversation, a hold sent as a voice
  message, a quick tap sending nothing, the Allow once button, calibration saved).
- **Behaviour:** the hold-to-talk pill lights as a finger lands and goes out at the hold; the
  slide-to-cancel fraction follows the finger and back; a tap beside an approval's buttons turns
  its pages without recording; the typing bubble, the "not calibrated" note with a conversation
  on screen, the dock's offline countdown and elapsed time.
- **Fixes from reviewing the touch and voice code** (each with a test): a lost service connection
  no longer leaves Listening or Transcribing on screen; a voice message whose connection closes
  says so instead of failing silently; two readings must now agree to start a touch; calibration
  stops with a sentence if the touch device goes away.
- **ShellCheck 0.12.0**, as CI installs it, on every device script: clean after the SC2337 fix
  (CI installs the newest ShellCheck, which flagged three lines after the merge although earlier
  runs here were clean). The installer's `config.txt` edit run twice on copies of Raspberry Pi
  OS's files with the three new lines: one marked block, the lines kept on a run without
  `--overlay`.
- The Python suite: 151 tests, about 40 s. The UI (not changed here): Vitest 31, the build, and
  Playwright 106, all passing.

## The small display without touch, on a development machine (17 December 2026)

Linux (x86_64), Python 3.12, Node 22. Still no Pi, panel, button, microphone or OpenRouter key.

- **Every sample screen** (now 36 scenes, the nine new ones without touch: a button, a keyboard,
  nothing plugged in) drawn at the five sizes, three themes and three text sizes: no text cut
  off. Looked at by eye at 2x: the new scenes at 320x240 dark, the approvals in light and mono,
  and five of them at 240x320. The screens with touch came out pixel for pixel as before.
- **What a press means** (`keys.Keys`, 10 tests): a press of the button turns the page and goes
  round after the last; a hold records and letting go sends; a press's audio is dropped; a
  bouncing button is one press; Esc cancels while recording or transcribing; the waking press
  does nothing else, nor does one in the 0.3 s after; on an approval a press switches, a hold
  shorter than a second does nothing, a full second answers once; a keyboard chooses with the
  arrows and Tab and answers with Enter; an answer for a question no longer on screen is not
  sent.
- **Reading devices:** reports split across reads, key repeats and keys without a use dropped,
  the mouse's wheel and other buttons, a presenter's keys. Finding them in a made-up
  `/sys/class/input` (keyboard, consumer keys, mouse, a `gpio-key` button, a presenter; not a
  power button, HDMI's remote or the touch panel), and in this laptop's real one: its keyboard,
  its media keys (as extra), its mouse, and none of the power buttons, the video bus or the
  sound card's jack sensors. Opening them was not tried here (this account is not in `input`).
- **End to end**, the display with keys written into a pipe as a driver would, against the
  service and the stand-in Hermes and OpenRouter: holding Space sends a voice message (the hint
  reads "Hold Space to talk", then "Let go to send. Esc to cancel"); Esc throws a recording away
  with nothing sent; the one button answers an approval (a press to show Allow once, a hold let
  go too soon answering nothing, then a full second answering "once").
- **The installer:** ShellCheck 0.12.0 clean on every device script; the `gpio-key` line passes
  `--overlay`'s check. Its parameters were read from the Raspberry Pi firmware's overlays README
  (`gpio`, `active_low`, `gpio_pull` with pull-up as the default, `label`, `keycode`), and
  `KEY_VOICECOMMAND` is 582 in the kernel's `input-event-codes.h`.
- The Python suite: 172 tests, about 50 s. The UI (not changed): Vitest 31, the build and
  Playwright, all passing.

## Typing on the small display, on a development machine (17 December 2026, later)

Linux (x86_64), Python 3.12. Still no Pi, panel, keyboard on the display, button or microphone.

- **Reading a keyboard** (`keys.Reader`): British and American layouts, Shift, Caps Lock (letters
  only), AltGr for € on the British one; a sentence with £, quotes, # and % typed through the
  reports a keyboard sends and read back the same; a held letter typed once, a held Backspace
  erasing on; Ctrl with a letter typing nothing and Ctrl+U clearing; the layout taken from a
  made-up `/etc/default/keyboard`, from the setting, and American for one it does not know.
- **What a key means** (`keys.Keys`): typing, Enter sending, Backspace, Esc clearing and, with
  nothing typed, stopping Hermes; nothing typed while an approval is on screen, nor by the key
  that woke the screen; with nothing typed, Space and Enter working as the button did (a tap
  turns the page, a hold talks, on an approval they answer with the choice shown); a question's
  choice by its number, and a number typed when there is no such choice or words come first.
- **The `button` setting**: only keys that never type are taken; on an approval a tap allows
  once, a hold past 0.4 s fills Deny and answers deny at a further second, and letting go before
  that answers nothing; `button_approval` `hold` keeps the press-to-switch, hold-to-answer way.
- **End to end**, keys written into a pipe as a driver would, against the service and the stand-in
  Hermes: a typed message with £ and quotes sent with Enter after a Backspace, `/help` run as a
  command, an approval answered with → and Enter (keys in its first 0.3 s ignored), Hermes's two
  questions answered with "2" and typed words, F13 as the button on a keyboard allowing with a
  tap, the one button allowing with a tap and denying with a hold, and an unplugged keyboard let
  go. This found and fixed a real fault: keys arriving together (fast typing) were all judged by
  the screen as it was before the first, so a space after a word could start a recording.
- **Screens**: the typing scenes (message box, a draft scrolled to its end with the cursor, the
  empty screen, a question with numbered answers) and the changed approval hints, looked at by
  eye at 320x240 dark and 240x320 light; no text cut off at any size, theme or text size.
- Grabbing the keyboard (`EVIOCGRAB`) so typing never reaches the text console was not tried:
  this account cannot open input devices.
- ShellCheck clean on the device scripts. The Python suite and Vitest pass.

## Not run yet

- **Anything on the Raspberry Pi 4 or the Touch Display 2.** The installer, the units, the splash,
  cage and Chromium, memory, boot time, touch and the speaker have all been written but not run
  on the device.
- **Turning the panel to landscape on the device.** Not run: whether cage accepts `wlr-randr`'s
  transform, which of 90 and 270 is right way up for your stand, whether touch lands in the right
  place with the udev calibration matrix, and how the boot splash looks turned (it is a centred
  dot, so it should not matter).
- A built release bundle installed from scratch.
- **Anything of the small display on a Pi or on the panel.** Not run: the wiring (RESET on GPIO
  24, DC on GPIO 25) and the three touch links, the `fbtft` overlay line and its `rotate=270` and
  `bgr`, which framebuffer the panel becomes, writing to it, how the cards, the amber bubble and
  the 8x16 text look on the real ILI9341 at arm's length (its viewing angles flatten dark greys),
  whether a page sliding in looks smooth over SPI, the backlight going off (`FBIOBLANK`: the
  `fbtft` ILI9341 driver may not support blanking, in which case the off screen is black but
  still lit), `install.sh --small-display`, `lantern-display.service`
  as the `kiosk` account with its sandboxing (now with `input` and `audio`, `char-input` and
  `char-alsa`), `console.sh`, `lantern display` through the `lantern` wrapper, the frame cost and
  memory on a Pi 4.
- **Touch on the real panel.** Not run: the `ads7846` overlay line, whether the XPT2046 reports
  pressure as expected with `pmax=255` and `xohms=80` (the pressure threshold and debounce are
  guesses until then), `EVIOCGABS` on the device, `lantern display --calibrate` with a stylus,
  how steady taps and holds are on a resistive layer, and the wrapper stopping and restarting the
  display around calibration.
- **A button or keys on the device.** Not run: the `gpio-key` overlay on GPIO 26 and the name
  its device gets, the button's bounce on real contacts (the kernel's own debounce plus 30 ms
  here), a USB keyboard, numpad, macro pad, presenter or mouse read by the `kiosk` account in the
  sandboxed unit (`char-input` is allowed, and the account is in `input`), plugging one in after
  boot, and how a press and a hold feel at 0.4 seconds. Nor typing on a real keyboard (a
  Bluetooth K380 paired with `bluetoothctl`), its layout from the Pi's `/etc/default/keyboard`,
  or `EVIOCGRAB` keeping what is typed off the console.
- **Voice on the device.** Not run: the RILL USB microphone, `arecord` from the `kiosk` account
  in the sandboxed unit, how long it takes to start (logged as "microphone open"), its levels at
  arm's length, `lantern talk`, and **any call to the real OpenRouter**: no key was used, so the
  default model and provider order are unmeasured, and the request has only been checked
  against OpenRouter's documentation and a stand-in.
