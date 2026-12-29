# What has been run, and on what

Written down so you know what you are standing on. Anything not listed here has not been run.

Lantern had two older screens until 24 December 2026: a web page in Chromium ("the touch screen", for
the Touch Display 2) and a text display in Python ("the small display"). What was run only on them is
taken out below. Where a section from before that day still names one, or gives a count of Vitest or
Playwright tests, it is a record of that day, not of anything in the repository now.

## The home screen and mini apps (29 December 2026)

The desk begins on a home screen now: widgets, then apps, of which Hermes is one ([apps.md](apps.md)). Sections
below this one call it the lock screen, as it was, and say a tap there opened the chat; it goes to the apps now.

**On a laptop**, the stand-in Hermes, the real service, a stand-in Home Assistant and the screen drawing to memory,
with touches and the pad's keys written to it as it ran, and the pictures looked at:

| Check | Result |
|---|---|
| At 320x240 with a page for each widget, and at 240x320 with cards | Begins on the widgets. Swipes go on to the apps and stop there. Hermes, a lamp, a counter, three questions for Hermes and Settings each open and go back |
| The lamp, with the stand-in Home Assistant | The button switched it, three clicks of the knob set its brightness, and the knob's press switched it back |
| The counter, by knob | Two presses made it 2, on the screen at once |
| A question's button | Sent the message, and opened Hermes with it |
| An approval | Came to the front. The whole hold allowed; a tap, a short hold and a turn while pressed did not; the middle key did not put it away |
| Resting | Left alone, the desk goes back to the widget it was on, from the apps and from Hermes. From dim a swipe turns the page and a tap only wakes; from off both only wake |
| The screenshot tour, with the apps and a lamp that keeps its own values | Looked at: 320x240, 240x320, 1280x720 and 720x1280 |
| `tests/test_apps.py` | Broken files, what a control may do, values kept, a file edited while its app is open, Home Assistant answering slowly, refusing the token, redirecting (not followed) or not there, the token never reaching a screen |

**On the Pi** (the one below, with the pad), installed with `install.sh --update --bundle`. Touches and keys were
written into the devices' event files and the pictures read back from the panel's memory: nobody was pressing.

| Check | Result |
|---|---|
| The home screen, in the light theme | Drawn: the widgets, then Hermes, Quick asks, Counter and Settings. Swipes, taps, the knob and the pad's left and middle keys all moved as they should |
| The counter, by touch | Counted to 2, and `apps.json` had it, 0600 and the service's own |
| Opening an app, timed from the key | The first change after 53 ms, 12 frames in 213 ms, the longest gap 38 ms |
| Memory | 32 MB for the screen |

Not run: a real Home Assistant (so no real lamp), a mini app's question to the real Hermes, the one button and
a keyboard on the home screen outside the unit tests, and a mini app that fetches from the web on the desk.

## The desk itself: pages, a keypad with a knob, and movement (29 December 2026)

**On the Pi.** A Raspberry Pi 4 (2 GB) with the 2.8-inch ILI9341 panel, its resistive touch and a USB pad
with three keys and a knob (`1189:8890`), connected to the real Hermes. Installed with `install.sh --update
--bundle` from bundles built on a laptop. Touches and key presses were written into the devices' own event
files, and the pictures read back from the panel's memory, except where a person is named.

| Check | Result |
|---|---|
| Pages from the three example files, with real figures from Bluesky and the US Geological Survey | Drawn. A swipe turns them both ways and stops at the ends; a tap on the dimmed screen only wakes it, and the next opens the chat |
| The pad as it was sold | Every key, and the knob both ways, sent the same letter, C, which typed into the message box. Pressed by a person |
| `lantern keypad`'s messages, sent from the same code before it was in a release | Pressed by a person afterwards: left, middle, right, both ways round and the knob's press each sent the key it should |
| `lantern keypad --lights press`, run from a copy of the code beside the release | The pad took all three messages and stayed connected. What its lights then did has not been written down here: nobody has said yet |
| The pad on the desk | Read as a pad, not a keyboard. The knob turns pages and moves in the menu, its press opens the menu, the left key goes back, the middle key goes to the lock screen and back |
| Movement, at the panel's usual 32 MHz | 6 or 7 frames in a page's 240 ms |
| Movement at 50 MHz (`dtparam=speed=50000000,fps=60` on a line of its own in `config.txt`: on the overlay's line it ran past the 98 characters the Pi reads, and `fps` became 20), drawn in 24-bit colour and timed from the start of each frame | 12 or 13 frames in a page's 240 ms, the longest gap 44 ms. These are changes in the panel's memory, not a film of the glass |

On a laptop, with the stand-in Hermes, the pad's keys written to a running screen: 20 checks, among them that
an approval starts on Deny, that a tap or a short hold on Allow once allows nothing, that turning the knob
while it is pressed moves nothing, that the middle key does not put an approval away, and that a whole
hold allows. `tests/test_keypad.py` has the settings and the messages to the pad.

Not run: an approval answered with the pad on the desk, talking with its right key there, a pad that sends other
keys (`keypad`), one that scrolls, `sudo lantern keypad` itself on the desk, a real press of the pad after
it has lost power, `motion = "reduced"` on the
desk, and whether every panel of this kind takes 50 MHz.

## Widget files and the lock screen's pages, on a development machine (29 December 2026)

**None of this section was on the Pi** (what was is above). An x86_64 Linux laptop, the stand-in Hermes, the
real service, and the screen drawing to memory.

| Check | Result |
|---|---|
| The example widgets' real requests, through the desk's own code and `links.py` | Work: Bluesky's `getProfile` gave `followersCount` for `bsky.app` with no sign-in, and the US Geological Survey's feed gave the list of earthquakes |
| Swiping and tapping at 320x240, as touch readings fed to the running screen | A swipe turns a page each way and stops at the ends. 24 px across, and a drag down, do nothing. On a dimmed screen a swipe turns the page and a tap only wakes it. On a screen that is off, both only wake it. Otherwise a tap opens the chat, and the desk locks again on the same page |
| The pages in the screenshot tour | Looked at in both themes at 320x240, 240x320, 1280x720 and 720x1280 |
| Pages the tour does not reach | Looked at in 320x240 (both themes) and 1280x720 (light): no widgets, ten of them, too much on one, a broken file, a refused address, columns and bars, a long list, a real Bluesky count. A song with no artwork: 320x240, dark |
| Widget files, numbers by day, the setting | `tests/test_widget_files.py`: broken and oversized files, private addresses refused, edits picked up, days kept over a restart, a damaged `widget-days.json`, a clock that is behind |

Not run: a finger on the real touch layer, reading a page from across a desk,
a page of artwork with the music really playing, a day passing with the desk on (the days in the tests and
pictures are made up), Hermes turning the pages on for real, and the installer making `/etc/lantern/widgets`.

## Retiring the older screens, on a simulated desk (24 December 2026)

**Not a Pi, and not Raspberry Pi OS.** An Ubuntu 24.04 container on x86_64 with a real systemd (255),
Python 3.12, bundles built for it, and the screen drawing 320x240 to memory in place of a panel. The
desk first had the version before, set up as Jack's Pi is, with settings of the older screens saved.

| Check | Result |
|---|---|
| Updating with the new `install.sh --bundle ... --small-display` | Works. `/etc/lantern` and `config.txt` byte for byte the same; theme, accent and touch calibration kept; retired settings passed over; the older screens' units gone |
| Restarting the machine afterwards | The service and the screen start by themselves |
| Killing the screen 12 times in a row | Back after 2.0 to 2.2 s each time |
| A screen that cannot start (no framebuffer) | It goes on trying. SSH answers, the service runs and `lantern status` works. `lantern-screen-use native --boot` starts it at once when the panel is back |
| Undoing: the version before's own bundle and installer over the new one | Works. Its settings, `display_font` among them, are as they were |
| `install.sh --update` to a good version | Works, settings the same |
| `install.sh --update` to one whose screen cannot run, from the version before and from this one | Noticed, and undone: the earlier service, screen, units and settings are back and running |
| `install.sh --update` to one whose service cannot run | The same |
| A fresh install | Works: both units enabled and running, the overlay lines in `config.txt` |

The update tests found three faults, now fixed: a broken screen passed for a healthy one, the version
to go back to could be cleared away, and systemd could refuse to start a service that had just failed
several times.

Not run: any of this on the Pi, with a panel, on Trixie, or with the arm64 bundle (which is built and
checked to be for 64-bit ARM, but not started).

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
- A release bundle built with `device/build-bundle.sh` (580 KB). Its checksums verify, and the wheel
  installs into a clean virtualenv.
- `device/install.sh`'s edits to `config.txt` and `cmdline.txt`, run twice on copies of Raspberry Pi
  OS's files: one marked block, nothing doubled.
- ShellCheck on every script: clean.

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
| `lantern pair` | Prints the addresses and a code; the page loads from another machine on the network |
| Container-only failures, not expected on a Pi | Plymouth's initramfs rebuild (no root device), the journal and zram (container), and the service's sandbox (status 226: no mount namespaces under emulation; Raspberry Pi OS's own sandboxed units fail the same way here). The test turned the sandbox off with a drop-in, so **the sandbox itself is still unverified** |

## Settings in a file, on a development machine (17 December 2026, later still)

Linux (x86_64), Python 3.12, against the stand-in Hermes. Not run on a Pi or under systemd.

- **The file** (`settings.toml`): written with every setting under its section, commented
  out at its default and described; a value set by hand, or by the screen, changes only its own
  line, and every comment and blank line stays; a value over several lines is rewritten rather
  than broken; a setting set twice, one that does not exist, a wrong type or a value out of range
  each said plainly, and a file that is not TOML left alone (nothing in it used, the screen's
  changes refused) until it is fixed.
- **Carrying a desk over**: `settings.json` (renamed `settings.json.old`), the speech-to-text
  choices in `config.json` (taken out of it), and the small display's
  `/etc/default/lantern-display` all carried into a new `settings.toml` once; deleting the file
  later gives the defaults, not the old values again. `/etc/lantern` used only once the file is
  there or the folder may be written, so a desk that has not run the new installer keeps working.
- **The service**: a line changed in the file reaches the screen within the 2 s it polls; a change
  from the screen lands in the file; a broken file sends the screen a notice and changes nothing;
  `default_profile` changed in the file or with `lantern bot` moves the desk to that bot's main
  chat when it has one chat.
- **`lantern config`** by hand: `list`, `get`, `set` (several at once, refusing a value it cannot
  use, with what it takes), `unset`, `check` and `path`, and `--json`; `lantern bot` listing and
  choosing by name or display name; `lantern stt-model` writing the file.
- **The small display** takes its `[display]` settings from the file before
  `/etc/default/lantern-display` (`lantern display` and `lantern talk`), so the file wins.
- `docs/configuration.md` describes every setting and section (a test keeps it so).
- `install.sh`: ShellCheck clean, but not run. It now makes `/etc/lantern` the service's own folder,
  the unit may write it (`ReadWritePaths`), and `--rotate` on a small display also changes
  `display_rotate` in the file. None of this was tried under systemd.
- The Python suite (238), Vitest (31) and Playwright (154) pass.

## A new chat after a quiet spell, on a development machine (17 December 2026, last)

Linux (x86_64), Python 3.12, against the stand-in Hermes. Not run against a real Hermes, or on the
Pi.

- **The service**: a desk that connects after 5 quiet hours shows a fresh chat at once, in its
  first `hello`, with the earlier one (`earlier`, its last words as plain text) and nothing made in
  Hermes; the first message then makes a hidden "Bot Chat" (`session.create`), the `view` comes
  before the `message`, and the turn runs in the new chat, which the stand-in then names the main
  chat. Going back before writing makes nothing; the phone carrying on with the main chat brings
  the desk back to it; a reconnect keeps the fresh chat; a waiting prompt holds it off;
  `new_chat_after_s` at 0 never starts one, and a changed value applies within the 30 s it looks.
  `chat.new` with `main`, `/new` without side chats, and a command as the first message work.
  `sessions.list` with `main` lists both main chats, the earlier one titled "Earlier chat", and
  the usual list calls only the current one the main chat.
- **The touch screen**, against its mock: the fresh chat with its way back in landscape,
  portrait and the small layout (320x240 and 240x320, large text too), both themes; the Earlier
  chats sheet (Ctrl+O, and the menu); New chat (Ctrl+N) without side chats; the header naming a
  new or earlier chat. Looked at by eye. The flow test goes back, starts one by hand, sends, and
  opens an earlier chat from the sheet.
- **The small display**: the fresh chat with a keyboard and with the one button, and the list of
  chats, at 320x240 and 240x320 in dark, light and mono, looked at by eye; no text cut off at any
  size, theme or text size. End to end through a pipe, against the service and the stand-in
  Hermes: ← back to the earlier chat, Ctrl+N for a new one, Ctrl+O and Esc, a typed first message
  making the new chat, and the list opening the earlier one with ↓ and Enter. A tap of the one
  button (and of the screen) going back is covered by unit tests only.
- **The command line**, against the service and the stand-in Hermes: `lantern chats` listing the
  main chats with the fresh one noted and `*` on the open one, `--json`, `open N` going back (and a
  number out of range refused), and `new`; `lantern setup`'s question about the bot, kept with
  Enter, chosen by number or name, an unknown name refused, and not asked with one bot. The
  question as part of a whole `lantern setup` in a terminal has not been run.
- **Not tried against a real Hermes:** that its `profiles.list` then gives the new "Bot Chat" as
  the profile's main chat (Hermes Desktop's "New session" after a long break relies on the same,
  and the stand-in does it), and so that the phone's app follows it.
- The Python suite (252), Vitest (31) and Playwright (167) pass.

## Looks, colours and typefaces as files, on a development machine (17 December 2026, at the end)

- **Looks:** `colours` naming one of the desk's own or a file in `themes/`; a file starting from a
  preset, and one replacing a look of the desk's own; files that would not read (a dark accent, a
  bright background), are not TOML, or have unknown keys, refused with the file and the reason,
  leaving the desk's own look; `lantern config set` refusing a look that is not there, and
  `lantern config check` finding one that broke.
- **Against the service and the stand-in Hermes:** the look in the first `hello` (`from:
  "settings"`); Hermes's colours over it (`from: "hermes"`), `theme.reset` putting the look back;
  an edit to the look's file going over Hermes's colours (and clearing `theme.json`); another look
  chosen in the file; one that can't be used showing a notice.
- **The small display:** the look's accent over `accent`, a `#rrggbb` accent, and either darkened
  until it reads on the light theme; `--accent` to preview one; a dark one refused. A folder of
  PSF fonts (`display_font`, `--font`) standing in for the sizes it has, bold by name, Terminus for
  the rest; drawn with two of Debian's VGA console fonts and looked at by eye.
- **The touch screen**, against its mock: the `font` setting changing the typeface, and a name
  that is not one changing nothing; a look from the file colouring the screen with Reset colours
  disabled, and Hermes's colours still resettable.
- **Not run on a Pi:** the installer's `/etc/lantern/themes`, `/etc/lantern/fonts` and the
  fontconfig file for it (ShellCheck is clean); a typeface dropped into `/etc/lantern/fonts`
  reaching Chromium; `display_font` under the `lantern-display` unit.
- The Python suite (257), Vitest (31) and Playwright (169) pass.

## Releases and updates, on a development machine (17 December 2026, at the end)

- **The download:** `install.sh`'s `fetch_release` against a stand-in for GitHub on this machine:
  the newest release found through the API and fetched, a tag asked for by name, and refusals for
  a checksum that does not match, a release without one, a tag that is not one and a release that
  is not there. `--check` saying what is newer. ShellCheck is clean.
- **Not run:** the GitHub Actions release job (it runs on a version tag); `install.sh --latest`
  and `sudo lantern update` on a Pi, including the health check and going back to the old
  version; signature checking, since the repository has no release key yet.
- The Python suite (260) and Vitest (31) pass. One older test (the small display's approval
  buttons) tapped "too soon" by assuming it saw the buttons within 0.3 s, and on a busy machine
  it did not; it now widens that moment for itself.

## Your files over the desk's own, on a development machine (17 December 2026, at the end)

- **Looks as files:** the six that ship read from `looks/*.toml` and offered to Hermes the same;
  a file of yours replacing one; a look for a newer Lantern not used; `lantern config looks` and
  `look NAME`.
- **The layout:** a file from a newer Lantern read as far as this one understands it; a made-up
  layout 2 moving a renamed setting across once, keeping the old file and every comment; a key
  or token pasted into the file refused.
- **Export and import:** a round trip onto a fresh folder carrying only `settings.toml`, looks
  and fonts (never `credentials.json`); a pack refused whole, with nothing written, for a path
  outside, a link, a file of another kind, a look that would not read, a key in the settings, or
  settings that are not TOML.
- **What can change what:** Hermes's tools are the eight listed, refuse or drop anything else,
  and leave `settings.toml` alone. The installer writes under `/etc/lantern` only to make its
  folders, to turn `display_rotate` when told `--rotate`, and the touch screen's `display` file,
  which now keeps its way round from last time instead of going back to 90 on a second run.
- **Not run on a Pi:** an update with your files in place (the installer's tests above cover
  what it may write).
- The Python suite (275) and Vitest (31) pass. The keyboard's approval test had the same "too
  soon" timing as the touch one, and now widens that moment for itself too.

## Widgets of their own colour, on a development machine (17 December 2026, at the end)

- **Checks:** an accent that would not read on its card, a background too light for the words, a
  key that is not a colour, and a look's `[widgets]` with a bad name or too many entries, refused.
- **Against the service and the stand-in Hermes:** a look's colours for a widget's type and for
  its id, and Hermes's for one widget going over them; Reset colours taking Hermes's away (the
  look's stay); editing the look going over what Hermes chose since.
- **The touch screen**, against its mock: the lock screen with a red weather card, a blue inbox
  and a tinted email list, in landscape, dark and light, looked at by eye. The small display has
  no widgets.
- The Python suite (277), Vitest (31) and Playwright (171) pass.

## Hermes looking at the screen, on a development machine (17 December 2026, at the end)

- **Against the service, the stand-in Hermes and the small display** (in memory, 320x240,
  RGB565): `look_at_screen` refused while `hermes_screenshots` is off, then a 320x240 PNG once it
  is on, with "Hermes looked at the screen." on both screens and a line in the log; a second
  picture within 10 s refused; refused with something half typed, while resting, while dark, and
  on the lock screen; refused again once the file turns it off.
- **The service on its own:** nobody asked when no client said `capture.able` (the touch screen
  cannot); something that is not a PNG, a refusal from the screen, and no answer within the wait
  all come back to Hermes as errors. A screen's `settings.set` and Hermes's tools cannot turn it
  on.
- **The official MCP SDK client** (`mcp==2.3.0`, as before) reads the answer as a sentence and
  an image (`TextContent`, `ImageContent`) with the PNG intact.
- **Hermes's side, read and not run:** in Hermes's source on this machine (0.14.0,
  `tools/mcp_tool.py`), an MCP image is saved to its image cache and given to the model as a
  `MEDIA:` path, which its `vision_analyze` tool can open; the cache is cleared after 24 hours.
- The Python suite (280), Vitest (31) and Playwright (171) pass.

## Typefaces from Hermes, on a development machine (17 December 2026, night)

- Run here: `install_font` and `list_fonts` through the desk's MCP server; a small display font
  checked against its SHA-256 and written whole (and refused when a byte differs, leaving the old
  folder), never over a folder the owner made; `terminus-heavy` and `vga` from the desk itself;
  a Google Fonts family checked file by file against its listing's git checksum, and refused for
  a wrong checksum, a file that is not TrueType, or a file outside Google's repository; fetches
  refused for any host but GitHub's; a running small display switching to the new lettering and
  back within seconds; a letter a font lacks drawn in Terminus.
- Tamzen and Spleen were fetched once from their fixed addresses to take their checksums, and
  drawn on the sample screens (Tamzen draws the 2.8 inch panel's 10x20 text; Spleen has no 10x20,
  so that size stays Terminus). The tests use stand-ins, not the network.
- Not run against Google's live listing from the desk, and not yet on the Pi. The touch screen
  needs a restart to see a new family; the native screen is to read the folder itself.

## Hermes doing what the keyboard can, on a development machine (17 December 2026, night)

- Run here, against the fake Hermes through the desk's real MCP server: `lock_screen` (the event
  reaches the screen; on the small display it rests through Hermes's own reply, goes dark when
  asked, still shows an approval, and only a person's wake ends it), `change_settings` (written
  to `settings.toml`, applied, shown on the screen, the value before given back), every owner-only
  setting refused with nothing in the same call changed, a look by name, `restore_defaults` for
  one setting and for all (lines commented out, Hermes's colours dropped), `new_chat` waiting
  for a reply being written, `list_chats` and `open_chat`, and `desk_status` describing the small
  display with no secret in it.
- The touch screen locks on the `lock` event through the lock it already had (`lantern:lock`),
  and a Playwright flow checks it in the browser against the mock: Hermes locks it, its reply
  arriving underneath does not wake it, a touch does.
- Not yet run against a real Hermes: whether Hermes picks these tools when asked by voice.

## Widgets on the small display's lock screen, on a development machine (17 December 2026, night)

- Found on the Pi: Hermes's widgets never showed on the 2.8 inch panel, because the small display
  did not draw widgets at all; its resting screen was a clock alone. It now rests on a lock screen
  with Hermes's widgets below a smaller clock, and tells the service (`screen`, `lock`) while it
  rests or is off, so `desk_status` says so and `look_at_screen` refuses.
- Also from the Pi's log: a slash command Hermes refuses (`unsupported_command`) crashed the
  `command` op with an AttributeError. It now answers "/name is not available from the desk".
- Run here: the Python suite, with new tests for the lock screen (every widget type, turns when
  they do not fit, the sooner of `lock_after_s` and `dim_after_s`) and end to end: a widget set
  through the desk's MCP tool reaches a running display, which then rests, shows it and tells the
  service. The overflow test covers the new `lock` scene at every size, theme and text size.
- Not yet seen on the panel itself.

## Short answers sized to the screen, on a development machine (17 December 2026, late)

- **Against the stand-in Hermes:** a screen that says `screen.size` 30 by 8 sends the note "Its
  screen shows 30 characters by 8 lines. Answer in at most 50 words", hidden again when the desk
  shows the message; `short_reply_words` 30 asks for 30; Longer answer (`expand`) carries no
  budget; nonsense sizes are refused. A screen that never says its size keeps the old note.
- **Voice:** a spoken message now carries the note (it did not before), and the small display's
  hold-Space message asks for its own screen's 30 by 9 (55 words).
- **Ctrl+L** on the small display asks for the full version of the newest reply, and says so when
  there is none.
- **Not run against a real Hermes:** whether the model keeps to its budget. The stand-in only reads
  the note. Hermes 0.14.0's source (read, on this machine) has no per-client length setting.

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
| The build for the Pi | `cargo zigbuild` for aarch64 with glibc 2.36: 12.4 MB (12.8 MB with keys and voice), needing only `libc` and `libm`. Not run on a Pi or under QEMU |
| Looked at by eye | Every tour screen at all four sizes, dark and light |

## The native screen with keys and voice, on a development machine (17 December 2026, night)

`screen/` again, on the laptop, headless at 320x240 in RGB565, against the stand-in Hermes and a
stand-in OpenRouter through the real service. Keys were written into `--keys-from` (a named pipe,
in the kernel's `input_event` format, through the same decoder as a keyboard, gb layout), and a
stand-in `arecord` played a tone in bursts. Pictures from `--snapshot`, looked at by eye.

| Check | Result |
|---|---|
| `make screen-test` | Clean; 66 tests, now with the key rules, the evdev decoder (US and GB, AltGr, held keys, a keyboard's and a button's capabilities from the desk's own K380 and USB microphone), recording and sending voice (with stand-in `arecord` scripts), the settings file reader, finding the framebuffer and the backlight |
| Typing, Enter | "What is on today?" typed, sent on Enter, the reply drawn, the box empty again |
| Hold Space to talk | 2.0 s held with nothing typed: "Listening 0:01, Let go to send. Esc to cancel", then "Transcribing", then the transcript as your message and the reply. The microphone opened 17 ms after the press; the stand-in OpenRouter got 2.00 s at -18 dBFS |
| Esc while recording | The recording cancelled, nothing sent, the message box back |
| An approval | The card began on Deny; Right moved to Allow once; Left and Enter answered deny, as the key was let go |
| Esc | Cleared a typed draft; with nothing typed during a reply, stopped it (the service ended the turn as `cancelled`) |
| Ctrl+N, then Left | A fresh chat with the earlier one as a card; Left went back to it |
| Ctrl+O | The earlier chats as a sheet; Down and Esc worked; the stand-in has only one main chat, so opening another was not tried |
| Ctrl+L | After a short answer, the longer one came |
| Settings | `off_during_quiet` and `display_backlight` in `settings.toml`, checked, documented and tested (`make test`) |

## The native screen's menu, pictures and what Hermes changes, on a development machine (17 December 2026, late night)

`screen/` again, on the laptop, headless at 320x240 and 240x320 in RGB565, against the stand-in
Hermes through the real service. Keys went in through `--keys-from` as before, and the one button
through the new `--button-from`; Hermes's side was the desk's own MCP server, called as Hermes
calls it. Pictures from `--snapshot`, looked at by eye.

| Check | Result |
|---|---|
| `make screen-test` | Clean, with and without the window feature; 79 tests, now with the menu (its rows, a setting's page, its default, what only you or only the file can change, restoring all, a refused value), the button in a list, the keys for the menu and a picture, and the sleep Hermes holds off |
| The menu | Ctrl+, opened it on "Back to the chat"; Down, Page Down, Home and End moved, skipping the section names; Esc went back a step at a time and closed it. With a picture near the end, "See the picture" is the second row |
| A setting's page | Text size: its choices with the one in use marked "Now". Large chosen: written to `settings.toml` and the text changed at once. "Restore default: Comfortable" put it back, its line commented out again |
| A value of one's own | Highlight colour, "Type another...": the old value chosen, so typing replaced it; "#3fa7d6" saved and the highlight changed at once. "purple": the service refused it, and the page came back with its reason in red and the text still there to put right; "#c38fff" then saved |
| Restore all | Asked first, with "Keep them as they are" in focus. Confirmed: `settings.toml` back to its layout number alone, and the theme back to dark at once |
| Pictures | The stand-in's 320x200 picture drew at 172x108 in the chat at 320x240, its shape kept. Enter with nothing typed showed it whole; Esc closed it |
| Hermes locking the desk | `lock_screen`: the lock screen at once |
| Widgets in their colours | `set_widgets` with a stat in its own colours, then `set_theme` with `forest` and a clock accent: the cards changed at once on the lock screen, as the web lock screen draws them |
| A typeface | Lato's files put in `fonts/Lato/`, then `change_settings` with `font: Lato`: the lock screen in Lato at once, and still locked |
| Hermes and the lock | `change_settings` with `lock_after_s: 0` refused: "The lock is the owner's" |
| Only a button | No keyboard: the message box no longer takes the focus. A tap opened the menu, taps moved round, a hold chose. Earlier chats: taps moved round to "Back to the chat", which a hold chose. "See the picture" showed it whole, and a press closed it |
| The screenshot tour | `screen/shots.sh` at 320x240, 240x320, 1280x720 and 720x1280, now with a picture seen whole, the menu and a setting's page. Looked at; long values are cut before the setting's name |
| `make test` | 300 Python tests and 31 Vitest pass. A test from #16 (the small display's lock screen) failed between 23:00 and 07:00: it used the real clock, and the default quiet hours switch the screen off instead. It no longer depends on the time |
| Playwright | 172 run, 170 passed. The landscape QR dialog differed once in both themes (the link's title had not arrived when the picture was taken, with Rust building alongside); both passed twice when run again alone |

Not tried here: tapping the menu, a picture or the header's dots with a mouse or a finger (the
panel has no touch input in the native screen yet); `install_font` fetching from Google Fonts
(the family was put in the folder by hand); and reading aloud, which the native screen does not
do yet.

## The one button's gestures, on a development machine (18 December 2026)

`screen/` and the service, on the laptop, for a one-key pad: a press, two presses and a hold,
each set in `settings.toml` (`button_press`, `button_double`, `button_hold`). Headless at 320x240
and 240x320 in RGB565, against the stand-in Hermes through the real service; the button came in
through `--button-from` (as a pad sending F13 would), Hermes's side through the desk's own MCP
server. Pictures from `--snapshot`, looked at by eye. No pad was plugged in: none has arrived yet.

| Check | Result |
|---|---|
| `make screen-test` | Clean, with and without the window feature; 87 tests. The button's: every setting of the three gestures, from a fresh approval, with a press, two presses and holds of 0.1 to 3 s, never answers Allow once; two presses on Deny deny; Allow once chosen by OK waits for a whole hold, and a short press, a move, the keyboard or five seconds let it go; a press waiting for a second never acts on a card that appeared meanwhile; the waking press does nothing else, whatever the gestures. And a keyboard that has only sent the button's key counts as the button |
| Pad gestures from Hermes | `change_settings` with a press = back, two presses = ok, a hold = the menu: saved, and the screen said "Hermes changed button press, button double, button hold" |
| In the chat and the menu | Two presses opened the menu; a hold moved down a row; a press went back to the chat. The hint said "Hold: next. Twice: choose. Tap: back", and the chats list "Twice: open" |
| An approval | A hold moved to Allow once; two presses turned it into "Hold to allow"; a press then let it go, with nothing answered. Two presses and a whole hold: the ring filled and the stand-in said "You chose once". A hold let go at 0.6 s answered nothing |
| Stuck gestures | Hermes's `restore_defaults` of the hold alone, and the menu's "Restore default: Talk", were refused ("The button would be stuck, with nothing to move through a list..."); the menu came back to the setting's page with the reason in red. All three restored together: accepted, and back to a tap and a hold |
| The defaults | A tap moved between Deny and Allow once, and a hold on Deny filled the ring in red. A hold in the chat began a recording |
| The ring | It did not show on Allow once before (its fill was the pill's own colour), for the button or a finger. It is drawn in the label's colour now, and Deny's in red; seen in the tour at all four sizes |
| Narrow screens | At 240x320 the menu's and the chats list's hints went under their titles, whole |
| The screenshot tour | `screen/shots.sh` at all four sizes, now with "Hold to allow" (`approval-confirm`). 320x240: 21 MB, frames 0.8 ms on average, 6.4 ms at worst; 1280x720: 39 MB, 2.1 ms and 29.6 ms |
| `make test` | 301 Python tests and 31 Vitest pass; on Python 3.11, pyflakes and the settings tests too |

Not tried: a real one-key pad (none has arrived), so not whether it shows up as a keyboard, what
it sends, or how two presses feel at 0.3 s; recording audio after a hold (the laptop's sound card
was not there at the time, so the screen said it could not open the microphone, which shows the
hold reached the recording); and the small display, which keeps its own tap and hold.

## Pictures in every form, and Hermes seeing the native screen, on a development machine (19 December 2026)

x86-64 laptop, release build without the window, headless at 320x240 in RGB565, against the
stand-in Hermes and the real service. Nothing here has run on a Pi.

- **A picture written as Markdown with a path on the Hermes host:** `lantern send "Please draw me
  a fox"` made the stand-in answer `![a fox at dusk](<its home>/cache/images/fox.png)`. The
  service took it out of the text as it does a `MEDIA:` tag, fetched it from the stand-in, and the
  screen drew it under the words at 108x108, its shape kept.
- **`look_at_screen` with the native screen:** with `hermes_screenshots = true`, a `tools/call` on
  the desk's MCP endpoint answered with a 320x240 PNG of the chat showing that picture, and the
  screen showed "Hermes looked at the screen."; `desk_status` carried the new `pictures` help.
- **Tests:** `make test` (303) and `make screen-test` (90: bare picture addresses on a line of
  their own become pictures but not in a sentence or in code; `<img src="https://...">` becomes a
  picture and any other HTML stays text; base64). Not run: a picture's address on the web through
  the proxy (the sandbox had no outside network), the refusals while locked, resting, recording or
  typed into on a real panel, and the 120 ms wait before the picture on a Pi's slower frames.

## Touch on the native screen, on a development machine (24 December 2026)

`screen/` headless at 320x240 and 240x320, against the stand-in Hermes and OpenRouter through the
real service. The stylus was a pipe of `input_event`s (`--touch-from`), turned and noisy as a real
layer is; pictures from `--snapshot`, looked at by eye.

| Check | Result |
|---|---|
| Calibration | The first touch opened the rings; a missed fourth ring started again and saved nothing; four good ones saved `touch_calibration` |
| Hold to talk | A tap on the bar sent nothing; a hold was transcribed and sent; sliding up cancelled |
| Approvals | A tap on Allow once did nothing, a whole hold answered `once`, and Deny denied. A hold that slid off the button still allowed the command, which was a fault; it now ends the hold |
| The rest | The chat and the menu scrolled; the touch that woke the screen did nothing else; the lock screen locked and opened by touch |
| The overlay | `lantern-touch.dtbo` merged into the Pi 4's device tree with the Raspberry Pi's own `dtmerge`, and put SPI1, its pins, the chip select and the interrupt where the wiring table has them |
| `device/touch.sh` | Against a boot folder, a `/sys` and a `dtoverlay` of the test's own (`tests/test_touch_setup.py`): on, off, a refused overlay and a panel that never appears |

**Everything by touch alone**, later the same day, the same way at both sizes: from a desk with no
address to signed in (an address where nothing answers was refused and not kept, and so was a wrong
password; neither password was in a log), messages, closing the keyboard and going on, a question
with choices and one without, an approval arriving part way through typing, a setting's own value
refused and then saved, stopping speech (a stand-in `aplay`), a longer answer, stepping through
pictures, and the lists' crosses. The keyboard was also looked at on 640x360.

**Not run on a Pi or with a real touch layer yet**: the wiring, the overlay in a running kernel,
and how the stylus feels are all untried.

## Not run yet

- **Hermes looking at the screen with a real Hermes.** Not run: a live Hermes calling
  `look_at_screen`, what its newer MCP client does with the picture, and its vision model reading
  a 320x240 picture.

- **Short replies, reactions and the message menu against a real Hermes.** To check live: a desk
  message gets a short answer while the same question from another client does not, the main
  chat's system prompt is unchanged for other clients, a reaction reaches the agent once
  `display.message_reactions` is on, and **Longer answer** gives the full version.
- **Larger panels.** The screen lays out for 1280x720 and 720x1280 off screen only; no panel of that
  size, and no DRM output, has been driven.
- **Voice on the device.** Not run: the RILL USB microphone, `arecord` from the `kiosk` account
  in the sandboxed unit, how long it takes to start (logged as "microphone open"), its levels at
  arm's length, `lantern talk`, and **any call to the real OpenRouter**: no key was used, so the
  default model and provider order are unmeasured, and the request has only been checked
  against OpenRouter's documentation and a stand-in.
- **The wake word on the device.** Not run: the RILL microphone's levels across a room, real
  people's voices, how often it wakes by itself over a day, and its processor use on a Pi 4. Run
  on a development machine (24 December 2026), with `arecord` replaced by a program playing
  computer-made speech in real time: "Hey Jarvis" was heard in 48 of 48 clips over 24 voices, and
  once in 4.6 minutes of other speech, which had been written to include near misses. End to end
  against the stand-ins, headless at 320x240: it opened the clock, recorded the question and sent it
  when it ended; the phrase alone sent nothing; an approval on screen stayed unanswered; Space still
  recorded; and clearing `wake_word` closed the microphone.
- **"Hey Hermes" on the device, or with a real voice.** Not run: only computer-made voices have said
  it. On a development machine (24 December 2026), at the default sensitivity, on 525 clips in
  voices kept out of its training: heard in 99.2% of the British clips and all the American ones
  when clear, and in 98.9% and 99.6% with noise and echo added. In 3.2 hours of other computer-made
  speech it woke 2 times when clear and 7 with noise and echo ("Hey Jarvis": 3 and 5), and to 1 and 4
  of 63 phrases written to sound like it.
- **The wake word when Hermes asks, or restarts, on the device.** Not run. On a development machine
  (24 December 2026), headless and with the stand-ins: a question was answered by voice; an approval
  was not, stayed open, and the screen said why; a Hermes stopped, replaced by a web server that is
  not Hermes and then started again was reached within seconds, and the phrase then worked; and
  three recordings in a row that came to nothing left the phrase working.
- **Spotify's artwork alone on the lock screen, on the device.** Not run: this layout has not been
  seen on the panel. The one before it has, with a real sign-in and real artwork (24 December 2026,
  as its owner reports). Run on a development machine (24 December 2026) against a stand-in for
  Spotify written from its documentation: signing in (one permission; a refusal, a wrong address and
  an address from another sign-in turned away), the refresh token replaced each time and kept, asking
  only while a lock screen shows, the setting stopping it, Spotify asking for quiet, and an ended
  sign-in dropped. The artwork was drawn headless with a made-up picture at 320x240 and 240x320 in
  16-bit colour and at 1280x720, in both themes, with and without widgets; and the words, with no
  artwork and with artwork that would not load.
- **Replies read aloud on the device.** Not run: BlueALSA and the Sony SRS-XB12 on a Pi, how long
  the sound takes to start, whether it stutters beside Wi-Fi and a Bluetooth keyboard, whether 0.8
  seconds is long enough for the desk not to hear its own last word, and `speaker.sh` for real (it
  was run with stand-ins for `apt-get`, `systemctl` and `bluetoothctl`). Run on a development
  machine (24 December 2026), headless at 320x240 against the stand-in Hermes, with `aplay`
  replaced by a program taking the sound in real time: a reply to something typed there was played
  to its end; one to another screen's message was not, in the chat or on the clock; Esc stopped
  one part way.
  Speaking from the first sentence and the wake word over a reply: not run on a Pi with a microphone.
  The wake word's models were run on computer-made speech (Kokoro's voices, 24 December 2026) with a
  reply playing underneath and a made-up room. "Alexa" was heard 11 times in 12 when 10 dB louder than
  the reply at the microphone, 9 in 12 at 5 dB and 6 in 12 when level with it. Of 32 readings of replies
  written to sound like it ("lecture", "relax", "Alaska"; just under 4 minutes), 3 set it off.
  End to end against the stand-ins, headless at 320x240 with stand-ins for `aplay` and `arecord`: a
  reply was heard while it was still being written, "Alexa" over it stopped both the speaking and
  Hermes, and the question that followed was recorded without the reply in it, sent and answered aloud.
  Speed, changing voice and slow answers, against the stand-ins only: a test tone at 0.7 to 1.6 times
  its pace kept its pitch without clicks, but no voice has been heard through it.
  That nothing is recorded while it speaks is tested in `screen/src/speech.rs`.
- **Widgets Hermes designs, with the real Hermes or on the device.** Not run: whether the model in use lays out a
  good one from the tool's description alone, and how one looks on the panel. Run on a development machine
  (24 December 2026), headless at 320x240 and 240x320 in 16-bit colour and at 1280x720, against the stand-in Hermes:
  layouts set through the desk's tools with bars, charts, columns, lists, icons and a countdown, in both themes; one
  too tall for the screen shortened, and the tool's answer saying so; a picture widget drawn. Refused layouts, values
  that look like templates, and lists out of a fetched answer are in `tests/test_desk_mcp.py`.
