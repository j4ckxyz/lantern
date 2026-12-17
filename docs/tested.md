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

- The Python suite: 173 tests, 35 to 55 s (65 of them for the small display, its touch and voice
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
  - finding Hermes from what was typed: every likely address probed at once (three 0.5 s probes
    finish in under 1.2 s), the likeliest of several answers winning, an http proxy on port 80
    kept without a port, and nothing answering said plainly;
  - a command Hermes never answers: the desk gives up after its limit (45 s; shortened in the
    test), says so, and the chat and connection carry on;
  - a corrected address connects at once: an attempt hanging on the wrong one is abandoned (the
    test fails, at 14 s, without the fix);
  - an older Hermes's cookie sign-in (0.16 to 0.19.0), its oldest-first history read from the end,
    and a Hermes older than 0.12 refused with a plain message;
  - the desk as an MCP server: added to every profile as soon as it is signed in, tested and
    reloaded once, and left alone (no reload) on reconnecting; the stand-in Hermes connecting to it
    and calling its tools as Hermes's agent would: widgets set, updated and refused with readable
    errors, a theme set and a too-bright one refused, a notice shown, all kept across a restart;
    `desk_status` saying someone is there; the token and the refusal of browsers; widgets that
    fetch their own data (a JSON address and the weather); turning it off removing the desk from
    Hermes and closing the port;
  - older and newer Hermes releases, against the stand-in in two more modes. "Old" has no
    profiles, commands, compaction, speech or heartbeat, takes fewer keys and words refusals
    differently: the desk still connects, chats and turns off what is missing, asking for each
    missing thing only once. "Future" sends unknown events and fields and lists refused keys the
    session-authority way: the desk still works.
- The screen, at scale 2 in Playwright's Chromium, in landscape (640x360 CSS pixels, the panel's
  1280x720 turned, as the desk stands) and portrait (360x640), and at scale 1 at 320x240 and
  240x320 (the web screen's small layout, for a kiosk on a small panel):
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
  - the small `mini` layout: every main screen in both themes and three text sizes, four in
    portrait, plus checks that the header names the activity and the running tool and returns to
    the name afterwards, that an approval's buttons and a question's answer box fit on screen with
    Stop in the header, and that a 5-inch screen keeps its own layouts. Also looked at with every
    colour cut to 16 bits, as the panel's driver does: the state light shows faint steps at its
    edge, nothing else changes;
  - screenshots compare colours tightly (`threshold: 0.05`), so a change between navy and true
    black is caught;
  - 7 tests of the built UI against the real service and the stand-in Hermes. They cover the main
    chat with its avatar, streaming with tool chips, pictures, audio and files from `MEDIA:` tags,
    an approval, a new chat getting its title, slash commands, and reading aloud.
  - 154 Playwright tests against the mock in all.
- A release bundle built with `device/build-bundle.sh` (580 KB). Its checksums verify, and the wheel
  installs into a clean virtualenv. The UI packaged inside it is served with the token check.
- `device/install.sh`'s edits to `config.txt` and `cmdline.txt`, run twice on copies of Raspberry Pi
  OS's files: one marked block, nothing doubled.
- ShellCheck on every script: clean.
- Turning the screen: the kiosk's in-cage step against a stand-in `wlr-randr` (it turns the first
  output, or leaves it for portrait, then starts the browser), and the installer's display step
  run into a scratch directory for 90 and 270 degrees.

## Short replies, reactions and the message menu (19 November 2026, not yet live)

Against the stand-in Hermes and the UI's mock only. The live check against a real Hermes is still
to do (see the end of this page).

| Check | Result |
|---|---|
| A message typed on the desk | Carries the desk's note asking for a short answer; the stand-in answers briefly. The note is never shown on the desk, live or reloaded from Hermes |
| The shared main chat | Resumed with `source: gui`, as Hermes's own apps resume it, so the desk never changes that chat's system prompt for other clients. Side chats only the desk uses keep `lantern` |
| Hold Send, `Ctrl+Enter`, or **Longer answer** on a reply | The full answer, for that message only |
| Short replies turned off in Settings | Messages go as any other client sends them |
| Reactions | Sent with `message.react` to stored messages (by row) and to the newest live one (by role); tapping your own takes it back; reactions from Hermes's side arrive as updates, never mistaken for the end of a reply. **Turn on reactions in Hermes** sets `display.message_reactions` |
| Reply with a quote, edit and send again, copy, read aloud | Flow tests, landscape and portrait |
| Hermes's calls to the desk's own tools | Shown in plain words ("Setting up the lock screen", "Changing the desk's colours"), not as tool names; tested end to end with the stand-in calling the desk's MCP server during a turn |
| The whole real service on Raspberry Pi OS (arm64, under QEMU) | Installed from the checkout into the emulated Pi, signed in to the stand-in Hermes, and driven from a browser on the laptop: a short reply, a reaction, the longer answer, then the stand-in calling the desk's MCP tools and the lock screen filling in, with the weather fetched live from Open-Meteo. When the stand-in restarted, the desk's refresh was refused and it signed in again with the saved password by itself |
| Found and fixed | `LANTERN_MCP_PORT` was read but never used: the MCP server always opened 8771, tests included. It now opens the port it is given |

Demo videos and screenshots of each flow come from `ui/demo/record.mjs` (see `ui/README.md`).

## The desk as Hermes's MCP server, live (19 November 2026)

A laptop on the tailnet stood in for the desk, against Hermes 0.22.5 on a VPS:

| Check | Result |
|---|---|
| Signing in, then the desk adding itself to both profiles' MCP servers | Done by itself; Hermes reached the desk over Tailscale, its own test listed the 8 tools, and it reloaded its MCP servers |
| Asking Hermes (in a throwaway side chat) for weather, a Tokyo clock, a stat and the ocean theme | Hermes found the tools itself (`tool_describe`), called `desk_status`, `put_widget` three times and `set_theme`; the screen changed as each call landed |
| The weather widget | The desk fetched it from Open-Meteo itself: 7.5°C, heavy drizzle |
| Turning the desk's tools off | Removed `lantern-desk` from both profiles |
| Clean-up | The side chat deleted (once the desk had left it: Hermes will not delete a session in use), signed out |

## The desk's MCP server against the real MCP client

The official MCP Python SDK at the version Hermes 0.22.5 pins (`mcp==2.3.0`), connecting with its
Streamable HTTP client and a bearer token as Hermes does: the handshake (with the desk's
instructions), the 8 tools listed, `put_widget`, `set_theme`, a refused widget coming back as a
tool error, `desk_status`, and a ping. The screen heard each change.

## Installed on Raspberry Pi OS, emulated (19 November 2026)

The real Raspberry Pi OS Lite (64-bit, Trixie, 2026-10-06) root filesystem, booted with systemd in
an arm64 container under QEMU on a laptop. No Pi, no display.

| Check | Result |
|---|---|
| `install.sh --bundle ... --yes` (with Tailscale) | Completes. Packages, Tailscale, accounts, the release, `config.txt` and `cmdline.txt`, rotation, splash, units |
| Problems it found and fixed | Restarting the journal could stop the whole install (now a warning). `LANTERN_PASSWORD` did not survive the admin `lantern` command's `sudo` (now passed through without showing in the process list). A scripted sign-in without a terminal crashed (now says what to do). `lantern status \| head` crashed on the broken pipe. A corrected address waited out the old attempt and a back-off (now abandoned at once) |
| `lantern setup` and `signin`, then `lantern status` and `lantern send` | Ready, against a stand-in Hermes in another container |
| The screen served by the service | The page with its token, 403 without it, every asset |
| `lantern pair` | Prints the addresses and a code; the page loads from another machine on the network |
| Container-only failures, not expected on a Pi | Plymouth's initramfs rebuild (no root device), the journal and zram (container), and the service's sandbox (status 226: no mount namespaces under emulation; Raspberry Pi OS's own sandboxed units fail the same way here). The test turned the sandbox off with a drop-in, so **the sandbox itself is still unverified** |
| Chromium | **Not run**: it aborts at start under QEMU's arm64 emulation, so rendering on arm64 waits for the Pi |

The screens themselves were rendered headless at 1280x720 on the laptop's Chromium instead.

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

## The native screen prototype, on a development machine (17 December 2026)

`screen/` (docs/native-ui.md), on an x86-64 laptop, against the stand-in Hermes through the real
service (`lantern run --dev`).

| Check | Result |
|---|---|
| `cargo fmt --check`, `clippy -D warnings` (with and without the window), `cargo test` | Clean; 38 tests: the model and turns, approvals offering only Deny and Allow once, Markdown escaping (HTML stays text, links only http, https and mailto), the button's rules, sleep's rules, the light, the dither, the scaler, the picture cache, the backlight's files |
| The screenshot tour (`screen/shots.sh`), headless | Ran to the end at 320x240 and 240x320 in RGB565 and at 1280x720 and 720x1280 at scale 2, from a fresh home with the stand-in started by the script: a new side chat, tools at work, a reply, an approval, a part-held Allow once that sent nothing, pictures from `/media`, a long reply in Markdown, the lock screen with the stand-in's widgets set over MCP, the light theme |
| Sleep | The tour put the screen off with an approval open (no backlight, so it drew black and stopped drawing), then held the button 1.5 s: the screen woke, nothing was answered, and the card was back on Deny |
| Memory and frame times | Peak 20.9 MB at 320x240 and 37.3 MB at 1280x720; the worst frame 6.5 ms and 29.6 ms (laptop; docs/native-ui.md section 5) |
| The desktop window | Ran under Xvfb at 640x360 against the service and drew the chat |
| The build for the Pi | `cargo zigbuild` for aarch64 with glibc 2.36: 12.4 MB, needing only `libc` and `libm`. Not run on a Pi or under QEMU |
| Looked at by eye | Every tour screen at all four sizes, dark and light |

## Not run yet

- **The native screen on a Pi or on a panel.** Not run: the framebuffer output (written to map
  `/dev/fb1` and copy only dirty rows), the backlight in `/sys/class/backlight` and `FBIOBLANK`,
  touch, keyboards and the GPIO button through evdev (not written yet), voice, frame times and
  memory on a Pi 4, and the aarch64 binary itself.

- **Short replies, reactions and the message menu against a real Hermes.** To check live: a desk
  message gets a short answer while the same question from another client does not, the main
  chat's system prompt is unchanged for other clients, a reaction reaches the agent once
  `display.message_reactions` is on, and **Longer answer** gives the full version.
- **Anything on the Raspberry Pi 4 or the Touch Display 2.** The installer, the units, the splash,
  cage and Chromium, memory, boot time, touch and the speaker have all been written but not run
  on the device.
- **Turning the panel to landscape on the device.** Not run: whether cage accepts `wlr-randr`'s
  transform, which of 90 and 270 is right way up for your stand, whether touch lands in the right
  place with the udev calibration matrix, and how the boot splash looks turned (it is a centred
  dot, so it should not matter).
- A built release bundle installed from scratch.
- **Anything of the small display on a Pi or on the panel.** Not run: the wiring, the `fbtft`
  overlay line and its `rotate` and `bgr`, which framebuffer the panel becomes, writing to it,
  the backlight going off (`FBIOBLANK`), `install.sh --small-display`, `lantern-display.service`
  as the `kiosk` account with its sandboxing (now with `input` and `audio`, `char-input` and
  `char-alsa`), `console.sh`, `lantern display` through the `lantern` wrapper, the frame cost and
  memory on a Pi 4.
- **Touch on the real panel.** Not run: the `ads7846` overlay line, whether the XPT2046 reports
  pressure as expected with `pmax=255` and `xohms=80` (the pressure threshold and debounce are
  guesses until then), `EVIOCGABS` on the device, `lantern display --calibrate` with a stylus,
  how steady taps and holds are on a resistive layer, and the wrapper stopping and restarting the
  display around calibration.
- **Voice on the device.** Not run: the RILL USB microphone, `arecord` from the `kiosk` account
  in the sandboxed unit, how long it takes to start (logged as "microphone open"), its levels at
  arm's length, `lantern talk`, and **any call to the real OpenRouter**: no key was used, so the
  default model and provider order are unmeasured, and the request has only been checked
  against OpenRouter's documentation and a stand-in.
- **The web screen's small layout on a real panel.** Only run in Playwright's Chromium at
  320x240 and 240x320. The installer's small-display mode runs `lantern display`, not Chromium,
  so the kiosk has not been run on the SPI panel at all: not under cage, not at scale 1, and not
  with its touch.
