# Plan: Lantern as a desk appliance

Status: **approved** (19 November 2026); milestones 0 and 1 in progress. What has actually been run is in
`docs/tested.md`.

Lantern becomes a dedicated, appliance-like desk device for chatting with your own Hermes
Agent: a Raspberry Pi 4 (2 GB) on the back of a Raspberry Pi Touch Display 2 (5", 720x1280,
turned to landscape: 1280x720), typed into with a Keychron K8 Pro over Bluetooth or the touchscreen. It boots
straight into a full-screen chat with no visible operating system.

This plan comes from reading the whole repository, the Hermes docs, the Hermes source (`main`
at `ae2a81ccc0`, 16 November 2026) and the protocol notes from Hermes Desktop. The important
claims were checked against a live Hermes on a VPS (Hermes 0.22.5, release 2026.9.24).
What was checked live is marked **(live)**.

## Changes after approval

Asked for on 19 November 2026, after the first build:

- **Simple by default.** The desk is one conversation with your agent, the default profile's main
  chat, like talking to an assistant. Profiles, side chats, New chat and compaction appear only
  when **Profiles and side chats** is turned on in Settings (`conversations`, default off).
- **Hermes's slash commands.** `/` in the message box lists what Hermes offers this profile
  (`commands.catalog`), leaving out what Hermes's own apps keep out of their menus. Commands run
  with `slash.exec`, falling back to `command.dispatch` as the apps do; output appears as a card
  in the conversation, and a command that expands into a prompt is sent as a turn.
- **Thinking.** Reasoning is never shown; a soft three-light wave animates in the reply's place
  and in the panel until the first words arrive.
- **Keyboard and mouse.** Type anywhere, `?` for the shortcuts, `↑` to bring back your last
  message, Tab through every control with focus kept inside sheets, hover states only for a
  mouse, and a pointer that hides itself when resting or when the screen is touched. An approval
  takes keyboard focus on Deny, so a stray Enter is the safe answer.
- **Addresses.** Whatever is typed is repaired (`https//`, a missing scheme, a pasted dashboard
  route, a port) and every likely URL is tried at once; the form says what it found before you
  press Connect, and warns when plain http would cross the internet.
- **Set up from a phone.** Hermes has no device sign-in, so the desk opens a one-time page on
  the local network (`pairing.py`): a QR code and a short code on screen, the details typed on
  the phone. It closes after one use, ten minutes or five wrong codes.
- **Without Tailscale.** Home-network and reverse-proxy Hermes setups are supported
  (`install.sh --no-tailscale`, and `prompts/setup-hermes.md` covers all three); Tailscale stays
  the recommended way.
- **A small display** (asked for on 15 December 2026). The desk can run on a 2.8-inch SPI panel
  instead of the Touch Display 2, with the conversation as text, voice in through a USB
  microphone next and spoken replies later. Section 12.
- **Endpoint audit** against Hermes v0.22.5's source. Fixes for session-authority sockets:
  deleting through `DELETE /api/sessions/{id}`, approvals quoting the generation they came with,
  `source: gui`, and closing a card answered on another device (`approval.settled`). Also speech
  falling back to a whole clip when a voice cannot stream.

- **Works with older and newer Hermes.** Nothing assumes a version. Optional keys a Hermes refuses
  are dropped and retried, however it words the refusal. A method it lacks is remembered for the
  connection and its feature turns off (`features` in the protocol: commands, compaction,
  profiles, speech), so the screen hides it. Native sign-in where `/api/status` offers it,
  cookie sign-in for 0.16 to 0.19.0, the page token for open loopback dashboards; history read
  from the end where `order=latest` is ignored (before 0.20.1); a plain refusal below 0.12.
  0.20.3 or later gives everything. After a command Hermes does not finish, the desk waits three
  minutes before sending another, because each one holds one of Hermes's eight worker threads.

- **The desk as one of Hermes's MCP servers** (19 November 2026). As soon as it is signed in, the
  desk adds itself to each profile's MCP servers through the dashboard (`POST /api/mcp/servers`,
  URL plus a bearer token Hermes keeps in its `.env`), has Hermes test the connection, and asks it
  to reload its MCP servers once (`reload.mcp`, confirmed), so open chats get the tools at once.
  When everything is already in place nothing changes, so reconnecting is instant and costs no
  prompt cache. The server (`mcp.py`) speaks Streamable HTTP with plain JSON answers, tools only,
  and refuses anything with an `Origin` header; it was checked against the MCP Python SDK at the
  version Hermes pins (2.3.0). Tools: `desk_status`, `set_widgets`, `put_widget`,
  `update_widget_data`, `remove_widget`, `set_theme`, `reset_theme`, `show_notice`. Widgets are
  data with a fixed drawing per type (clock, weather, stat, text, list, progress, and custom ones Hermes lays out from fixed parts); a widget can
  fetch its own data from a public https JSON address (same guards as link previews, at most
  every five minutes) or Hermes pushes values. Themes are colours only, checked so text stays
  readable and the edges stay black. The lock screen (clock and widgets) comes after
  `lock_after_s` without use. Hermes must be able to reach the desk (Tailscale or the home
  network); the owner can turn all of it off in Settings, which removes the desk from Hermes.

- **Hermes looking at the screen** (17 December 2026). `look_at_screen` gives Hermes a PNG of the
  screen, so it can check how a look or a widget comes out. It reads something from the desk, so
  it is off unless the owner sets `hermes_screenshots = true` in settings.toml: a file-only
  setting, so neither a screen's Settings nor any tool can turn it on. The service refuses on the
  lock screen, while setting up or pairing, and more than once every 10 s; the screen that draws
  the picture refuses too while resting, dark, half typed or recording. Every picture shows a
  notice and leaves a log line, and none is written to disk. The picture comes from a client that
  says `capture.able`; only the small display does, as it already holds its frame. The touch
  screen would need Chromium to draw itself (DevTools, or drawing the page again into a canvas),
  which is left for later.

- **Short answers on the desk, more when asked** (19 November 2026). Each message typed on the
  desk ends with a short note in brackets asking for a few short lines, key point first; the desk
  hides the note when it shows its own messages. It is per message, not per chat, because the
  main chat is shared: the desk resumes it with `source: gui` like Hermes's own apps, so other
  clients' answers and the chat's system prompt are untouched. Side chats only the desk uses keep
  the `lantern` source. Hold Send or `Ctrl+Enter` sends with a note that a full answer is fine;
  **Longer answer** on a reply (`expand`) asks for the full version of that answer. Settings can
  turn the short note off (`short_replies`).
- **Short answers sized to the screen** (17 December 2026). On the 2.8 inch panel "a few short
  lines" still gave several pages. Hermes 0.14.0 offers a client nothing better: `prompt.submit`
  takes only the text, `session.create` only `cols`, the gateway's platform is `tui` (no hint),
  and personalities change Hermes's global config. A Hermes plugin could register a `lantern`
  platform with a `platform_hint`, but only side chats use that source, and it means installing
  code into Hermes. So the note stays per message and gets a number: a client says how much of a
  reply it shows at once (`screen.size`, the small display's columns and lines), and the note
  asks for at most that many words (a screenful and a quarter), in plain sentences with the
  answer first, as voice assistants' guidance does (lead with the answer, offer more): 55
  words on the panel's 30 by 9.
  `short_reply_words` overrides it. Spoken messages now carry the note too (they did not), and
  **Ctrl+L** on the small display asks for the longer answer to the newest reply.
- **Hermes does what the keyboard can, and no more** (17 December 2026). Asked by voice, Hermes
  can lock the desk, start or open a chat, and change and restore the settings that shape how the
  desk looks, sounds and rests (`config.HERMES_SETTINGS`), through the desk's MCP tools. Since
  Hermes can also read the owner's email, the service enforces a line Hermes cannot cross,
  whatever a tool is sent: it never unlocks the desk, answers an approval, changes the lock's
  timing, its own reach (`hermes_tools`, `hermes_screenshots`), where voice goes, or the hardware
  set-up, and never sees a secret (`config.OWNER_ONLY`, each with its reason). Every setting is
  in one list or the other, which a test checks, so a new one has to be placed. A chat Hermes
  asks for waits for the reply it is writing, and every change shows on the screen.
- **Typefaces from a short list of trusted places** (17 December 2026). Hermes may add a font when
  asked, never from an address it is given: for the small display, a few bitmap families at a
  fixed GitHub address with their SHA-256 in the code (Tamzen, Spleen) or on the desk already;
  for the touch screen and the native screen, any Google Fonts family, from Google's repository,
  each file checked against its listing's git checksum. Only font files and a licence are written,
  into a folder of their own, through `links.py`. The small display follows `display_font` while
  it runs (now a screen setting), and draws any letter a font lacks in Terminus. No dependency:
  TrueType is not drawn on the small display, which stays bitmap until the native screen.
- **A message's menu** (19 November 2026). Hold a message (480 ms) or right-click it: six emoji
  reactions sent to Hermes with `message.react` as the owner (Hermes passes reactions to the agent
  only with `display.message_reactions` on, which Settings can turn on), Longer answer, Reply
  (a quote in the message), Edit and send again, Read aloud and Copy text.
- **The web screen on a small panel** (17 December 2026). Apart from `lantern display` (section
  12), the browser screen now lays out on a small screen too, for a kiosk that runs Chromium on
  one, such as the 2.8-inch panel at scale 1, where a CSS pixel is about the size of one on the
  5-inch panel at scale 2. Type keeps its size and the layout gives way: any screen of 480x480 or
  less gets the `mini` layout (`ui/src/styles/mini.css`). One column; a 40 px header whose avatar
  carries the state light, with what Hermes is doing and the tool it is running in place of its
  name and chat title, and the time at the right; sheets as drawers from the right; an approval
  or question in the message box's place with Stop in the header; the lock screen's clock beside
  its widgets (stacked at 240x320). Body text is 16/22 px (14 and 18 for compact and large), and
  the state light is kept small because wide, dark gradients band in 16-bit colour. The
  installer's `--small-display` mode still runs `lantern display` and no browser; running the
  kiosk on the SPI panel has not been set up or tried.

## 1. Decisions

| Area | Decision | Why |
|---|---|---|
| UI stack | Chromium in kiosk mode under `cage` (a Wayland kiosk compositor), with GPU acceleration | Markdown, code highlighting, images, emoji, font shaping, Web Audio and touch scrolling come for free, and the whole UI can be developed in a browser on a Mac. It costs an estimated 300 to 450 MB of RAM and a few seconds of boot, which 2 GB affords (section 4.6) |
| Existing code | Keep the Python service and its Hermes connection, and rebuild the UI as a local web app. Remove the critter, the shared look, every write the device makes into Hermes, the LVGL app, the plugin route and the third-party app SDK | The service already works against your Hermes **(live)**; the rest does not fit a professional single-purpose device |
| Conversations | Follow Hermes's official clients (Bot Mode): each profile has one **main chat**, its canonical "Bot Chat", shared with your phone and Mac. **New chat** opens an ordinary side session. **Compact** keeps the main chat going with fresh context. After a quiet spell (`new_chat_after_s`, 4 hours) the desk shows a fresh main chat, made by the first message, with the earlier one a key or tap away | The same model as the Hermes apps you showed, so the desk, phone and Mac agree. Hermes Desktop's "long break" offers the same fresh start (its default is to compact after 6 hours); a desk's day breaks into a morning, an afternoon and an evening, so 4 hours |
| Profiles | All profiles, opening on Hermes's main chat; a sheet lists each profile with its main chat and its other sessions | Matches the app you showed; `profiles.list` returns each profile and its main chat **(live)** |
| Text size | "Comfortable": about 3.2 mm body text, about 34 characters a line; Compact and Large in Settings | Readable from 60 to 70 cm without making replies tiresome to scroll |
| OS and boot | Raspberry Pi OS Lite 64-bit (Trixie), cage and Chromium as a systemd unit on tty1, a quiet kernel and a Plymouth splash | No desktop session, about 300 MB lighter than the desktop image, fully under our control |
| SD card | Hardened writable root: logs and temporary files in RAM, no swap file on the card (zram instead), atomic writes, fsck on boot. A read-only overlay is a later option | Most of the robustness for little cost, and updates stay simple |
| Updates | Bundles built by GitHub Actions and signed with minisign. The device verifies a bundle, installs it beside the current version, switches a symlink and rolls back by itself if the new version fails a health check | Nothing compiles on the Pi; installs are atomic and reversible |
| Sleep | Dim after 2 minutes and switch off after 10. Wake on a key, a touch (the waking touch is swallowed) or a new message in a main chat. Quiet hours 23:00 to 07:00. All adjustable | Saves the backlight and the panel, with no surprise taps |
| Thinking sounds | An ambient pad while Hermes works, a completion chime and a low error tone, all synthesised with Web Audio. Off by default | No audio files; lives in the same audio graph as speech, so it can duck under it |
| Speaker | Not decided: the device plays through PipeWire and works with whatever is plugged in (3.5 mm, USB or Bluetooth) | Defers a purchase; section 4.8 lists what each choice means |
| Settings | Everything on screen, including Wi-Fi, Bluetooth pairing, the Hermes address and Tailscale sign-in (the login link is shown as a QR code). The UI reaches the system only through a small root helper | No SSH needed in daily life; the UI and the service never run as root |
| Links | Cards with title and favicon, fetched by the device itself (no third-party preview service). Tapping a card opens a large QR code sheet; nothing navigates away | There is no browser to open them in, and your phone is in your pocket |
| Keyboard | Automatic: no on-screen keyboard while the Keychron is connected; a built-in touch keyboard otherwise | You can switch the K8 Pro's slot to your Mac and still use the desk |
| Look | The visual language of the official Hermes app: deep navy, soft round icon buttons, the profile's avatar in the header. Its artwork and logos are not used | Feels part of the family without imitating it |
| Name | Agent first: the splash and header show the profile's avatar and name. "Lantern" appears only in Settings, About and the docs | Professional, and does not pose as a Nous Research product |
| Sign-in | Hermes's native-app flow (PKCE, bearer tokens) **(live)**, plus a saved password so the desk can sign in again by itself | Your choice for convenience; the risk is spelled out in section 7 |
| Formatting | A `platform_hints.lantern` entry in your Hermes `config.yaml`, applied once. The device never writes to your Hermes | Hermes has no hint for a desk device and a client cannot declare its screen, so this is the supported way |
| Spoken replies | A speaker button on every reply, and a "Read replies aloud" setting (off by default) that uses Hermes's streaming text-to-speech. Audio the agent sends always gets a player | Speech starts as soon as Hermes has the first sentence: 2.5 to 2.7 s with your OpenAI voice **(live)** |
| Approvals | "Allow once" and "Deny" only. Anything broader stays on your phone or Mac | A desk anyone can walk up to should not grant standing permission |
| Card setup | Now: stock Pi OS Lite flashed with Raspberry Pi Imager, then one install script. Later: a CI-built image with an on-screen first-run wizard | Fast iteration first, flash-and-go once things settle |
| Remote access | Tailscale SSH only. OpenSSH is off and there is no console login on the screen. Nothing listens on the network | The smallest attack surface that still allows maintenance |
| Lock | A PIN on Settings only. Chat stays open | Your choice: the desk is at home, but account and network changes need the PIN |
| Hardware testing | Mac only for now; deploy to the Pi together later | Your choice. Milestone 0's hardware measurements wait for that |

## 2. What changes in this repository

**Keep and update**

- `src/lantern/dashboard.py`, `base.py`, `service.py`: the connection, reconnection and local
  socket. Changes are in section 4.2.
- `src/lantern/config.py` and `net.py` (finding Tailscale names without MagicDNS). `audio.py` went:
  all sound plays in the browser, and the service relays streamed speech to it.
- `tests/`: `tests/fakes/dashboard.py` grows to match the current Hermes contracts and becomes a
  development server (`lantern fakehermes`).
- `src/lantern/cli.py`: `setup`, `run`, `status`, `doctor`, `send` and `chat` stay. `critter`,
  `look` and `devserver` go. `update` is added.

**Remove**

- The critter and the shared look: `src/lantern/persona.py`, `look.py`, both `plugin/` copies,
  `app/src/critter.c`, `docs/images/critters.png`, and the `persona.*` and `look.*` ops and
  events.
- Everything the device wrote into Hermes: the `lantern` skill, `plugin-data/lantern/*.json` and
  the line in `MEMORY.md`. The hidden opening note stays only if the platform hint proves not
  to reach the main chat (milestone 0).
- `app/` (the LVGL C app), `plugin/`, `src/lantern/device.py`, `identity.py`, `protocol.py`,
  `devserver.py`, `builtin.py`, `examples/`, `docs/protocol.md`, `docs/two-ways.md` and
  `prompts/setup-plugin.md`. They stay in git history. The local socket stays as an internal
  interface, so a third-party SDK could come back later without redesign.
- `docs/images/` and `docs/pi5/`, replaced by new screenshots.

**Add**

```
ui/                 the web UI (Preact, TypeScript, Vite)
  src/              screens, Markdown and MEDIA parsing, sanitising, audio, keyboard, QR
  tests/            Vitest unit tests and Playwright screenshot and flow tests
src/lantern/
  bridge.py         serves the built UI and a WebSocket for it on 127.0.0.1
  auth.py           native PKCE sign-in, token refresh, saved password
  conversation.py   profiles, main chats, the open chat, turns, prompts, compaction
  media.py          MEDIA: tags, fetching through Hermes, image and audio proxying
  links.py          link previews (title, favicon) with strict fetch limits
  voices.py         the voices Hermes may choose among, for each speech model
  reading.py        what of a reply is read aloud, sentence by sentence
  errors.py         the two errors the service speaks in
  fakehermes.py     the fake dashboard, promoted from tests for development
helper/             lantern-helper: a small root service for Wi-Fi, Bluetooth, backlight,
                    Tailscale, volume, reboot and updates, with a fixed list of operations
device/             install.sh, systemd units, the Plymouth theme, config.txt and cmdline
                    fragments, the Chromium flags, tmpfs and journald drop-ins
.github/workflows/  tests, bundle builds and (later) the image build
```

Python's minimum version rises from 3.9 to 3.11. The device runs Trixie (3.13), and Bullseye
support only existed for older Pis.

## 3. Hermes-side setup (one time, done by you)

1. **The platform hint.** Add this to Hermes's `config.yaml`, or ask Hermes to add it. The
   exact key shape is confirmed in milestone 0:

   ```yaml
   platform_hints:
     lantern: >-
       You are being read on the owner's desk device: a 5-inch landscape touchscreen read from
       about 60 cm. Prefer short, direct answers. Markdown, code blocks, tables, images and
       links all render; links appear as cards with a QR code. Keep code lines under 60
       characters where you can. To send a file, image or audio, use a MEDIA: tag.
   ```

2. **Remove what the old Lantern left behind**, if anything (checked with you first):
   `plugin-data/lantern/`, `skills/lantern/`, and any `Lantern:` entry in `memories/MEMORY.md`.

3. Nothing else: no plugin, no new port, no restart.

## 4. Architecture

```
 Raspberry Pi 4                                                      your Hermes
┌─────────────────────────────────────────────────────────┐        ┌───────────────────────┐
│ cage ─ Chromium (kiosk user)                            │        │ hermes dashboard      │
│   UI: Preact app, Web Audio, on-screen keyboard         │        │  /api/ws   JSON-RPC   │
│        │ ws://127.0.0.1:8765 (UI bridge, token-gated)   │Tailscale│  /api/sessions, media│
│ lantern run (lantern user)                              │◄──────►│  /api/audio/*         │
│   Hermes connection, roster, media, links, speech       │ HTTPS  │  /auth/native/*       │
│        │ Unix socket (fixed operations)                 │  WSS   └───────────────────────┘
│ lantern-helper (root): Wi-Fi, Bluetooth, backlight,     │
│   Tailscale, volume, updates                            │
└─────────────────────────────────────────────────────────┘
```

Three processes, three accounts:

- **Chromium runs as `kiosk`.** It can reach only `127.0.0.1:8765` and has no credentials.
- **The service runs as `lantern`.** It owns the connection to Hermes and the credentials, and
  `kiosk` cannot read them.
- **The helper runs as root.** It does a fixed list of operations, checks every argument and
  never uses a shell.

### 4.1 Talking to Hermes

The service uses the dashboard's `/api/ws` JSON-RPC, as Hermes's own Desktop and mobile apps
do, plus a little REST. The API server (`/v1`) was considered and rejected. Its key is no
narrower than a dashboard sign-in, and it cannot upload files, fetch audio, transcribe or speak,
or continue other surfaces' conversations.

| Need | How |
|---|---|
| Sign in | `GET /auth/native/authorize` (PKCE S256), `POST /auth/password-login`, `POST /auth/native/token`, then `Authorization: Bearer` everywhere. Refreshed through `POST /auth/native/refresh` two minutes before expiry **(live)** |
| WebSocket | A fresh `POST /api/auth/ws-ticket` per connection; `?ticket=` **(live)** |
| Liveness | `gateway.ping` every 15 s when `gateway.ready` says `heartbeat: true` (yours does **(live)**); reconnect after 45 s of silence |
| Socket mode | Read `gateway.ready.session_authority`. Plain mode (yours **(live)**) and authority mode each get their own request shapes, as in Hermes Desktop's `wire.rs`. A refused optional key is dropped and retried; a refused required key is reported as a Lantern bug |
| Profiles and main chats | `profiles.list` gives `canonical_session.resolved_id` **(live)**. A profile with no main chat gets one through `session.create {title: "Bot Chat", hidden: true, ...}` when you first open it |
| Open a chat | `session.resume {session_id, omit_messages: true}`, then `GET /api/sessions/{id}/messages?order=latest&limit=60`, showing `display_content` where present |
| Send | `prompt.submit` (adds `submission_id` and `attachments` in authority mode) |
| Stop | `session.interrupt` (adds `execution_generation` in authority mode) |
| New chat | `session.create` on the current profile, as a normal (not hidden) session |
| A new chat after a quiet spell | Nothing until the first message, then `session.create {title: "Bot Chat", hidden: true, ...}` as for a profile's first main chat, as Hermes Desktop does after a long break. Earlier main chats: `session.list {title: "Bot Chat", include_hidden: true}` |
| Compact | `session.compress`, falling back to `session.mutate {operation: "compress"}` |
| History and search | `GET /api/sessions` and `/api/sessions/search`, leaving out cron, kanban, tool and oneshot sessions |
| Approvals, questions | Server requests `approval` and `clarify` (plain mode), or the `approval.request` and `clarify.request` events (authority mode). Only `once` and `deny` are ever sent |
| Changes elsewhere | `change_events` (`sessions.changed`) **(live)**: re-read the open chat when a routine or another device adds to it |
| Speech | `WS /api/audio/speak-stream` (sentence-by-sentence PCM) for reading aloud; `POST /api/audio/speak` as the fallback **(live)** |
| Never used | `GET /api/audio/voice-config` (it hands out provider API keys) and any `/api/fs` write |

Fixes to the existing client come in the same work:

- **Oldest-first history.** History asks for `order=latest`; without it Hermes returns the
  oldest rows first.
- **Duplicated text.** `message.delta` chunks are de-duplicated by `offset`, so a re-sent chunk
  no longer appears twice.
- **Reclaimed sessions.** `session.reclaimed` (an idle live session that Hermes reaped) is
  handled by resuming again.
- **Missed events.** `approval.cancelled`, `notification.clear`, `tool.progress` and
  `error_surface` are handled.

### 4.2 Media from the agent

Hermes does not pull media out of replies for dashboard clients. `MEDIA:/path` tags arrive in
the reply text itself, and `[[audio_as_voice]]` marks a spoken reply. The service parses them
with the same rules as Hermes's messaging adapters, so tags inside code are left alone. It
strips the tags from the text and attaches media items to the message.

| Kind | Fetched with | Shown as |
|---|---|---|
| Image (`MEDIA:` under Hermes's images, screenshots or cache folders) | `GET /api/media?path=` (images only, 25 MB) | Inline at the full width of the message; tap for a full-screen viewer with pinch zoom |
| Remote image (`![alt](https://...)`) | Fetched by the service: http and https only, 10 MB cap, image types only, private and tailnet addresses refused | Same as above |
| Audio (`MEDIA:...mp3/ogg/wav`, or `[[audio_as_voice]]`) | `GET /api/files/download` with the service's own sign-in (tickets are for browsers); the bridge serves it with Range | A player card: play or pause, a scrubber, elapsed and total time, 1x and 1.5x. A voice reply auto-plays when "Read replies aloud" is on |
| Other files | `GET /api/files/download` (100 MB) | A file card with the name, size and type. A QR code links to the same file on your Hermes dashboard, which your phone opens if it is signed in |
| Images from tools (`tool.complete.image_path`) | `/api/media` | Inline under the tool chip |

The UI never talks to Hermes or the internet. Everything goes through `127.0.0.1:8765`, under a
strict Content Security Policy.

### 4.3 Links

The UI takes the links out of a finished reply. The service then fetches a preview of each
one:
- **What it reads:** the title, description, `og:image` and favicon. No cookies are sent.
- **Limits:** a 5 s timeout, the first 512 KB of HTML, and at most three redirects, each one
  re-checked against the blocked addresses.
- **Blocked addresses:** private, link-local, loopback and tailnet addresses, except your
  Hermes host. This stops a reply from making the device probe your network.

Previews are cached in RAM for 24 hours. A card shows the favicon, title and domain. Tapping it
opens a sheet with a QR code about 60% of the screen wide, the full address and the title; it
closes on swipe down, a tap outside it or Esc. Markdown links in running text are tinted, and a
tap opens the same sheet.

### 4.4 The UI

**Stack**
- **Framework:** Preact and TypeScript, built with Vite.
- **Markdown:** `markdown-it`, with raw HTML switched off and every result passed through
  `DOMPurify`.
- **Code and QR:** `highlight.js` core with a curated set of about 15 languages, and
  `qrcode-generator`.
- **Fonts:** Inter and JetBrains Mono, self-hosted as subset woff2.
- **Budget:** under 250 KB of gzipped JavaScript and CSS, fonts aside.

**Geometry**
- **Viewport:** Chromium runs at `--force-device-scale-factor=2`, and every CSS pixel is two panel
  pixels. The panel is natively portrait, but the desk stands **landscape** (changed after
  approval, 19 November 2026): the kiosk turns the output inside cage with `wlr-randr`, and a udev
  rule turns touch to match (`install.sh --rotate 90|270|0`). The UI lays out at 640x360 CSS pixels.
- **Landscape layout:** a 208 px panel on the left takes the place of the top bar, the status line
  and the tool chips, so the conversation gets the full 360 px of height. The panel shows the
  avatar, name and chat title (tap for profiles), then by state: the time and date when idle;
  the status and each tool while Hermes works (with a turning ring on the avatar); what failed
  and Retry when offline. New chat and the menu sit at its foot. Sheets become a drawer from the
  panel's side, the QR sheet a dialog with the code beside its text, and setup and sign-in put
  the explanation beside the form. An approval or a question takes the message box's place, and
  Stop moves to the panel. Tried and dropped: a 72 px icon rail (lost the chat's title and the
  activity) and a single column with a slimmer top bar (a third less room for the chat).
- **Black glass, flush edges** (19 November 2026): the panel sits behind about 15 mm of black
  glass, so the dark theme is true black and its edges vanish into the glass. Colour lives in a
  soft light behind the panel that follows Hermes's state: dim navy at rest, a slow blue
  breathing while it works, amber when it needs you, grey when it is away (`ui/src/styles/aura.css`).
  The light fades out at least 14 px inside every screen edge. Three directions were tried, each
  checked inside a to-scale picture of the glass: a glow behind the conversation ("halo"), this
  state light ("aura"), and pure black with type only ("ink"). Aura was chosen because the state
  reads from across the desk.
- **Portrait** (`--rotate 0`) keeps the layout below.
- **Comfortable text:** body 18/27 px, code 14 px, meta 13 px. Compact is 16 px and Large 21 px.
- **Chrome:** touch targets at least 48 px (about 8 mm), a 56 px top bar, a composer that grows
  from 56 px to 5 lines, and 16 px gutters.

**Chat screen** (top to bottom)
- **Top bar:** the profile avatar and name with a chevron (opens the profile and session
  sheet), the chat's title (Main chat or the session title), and a menu (New chat, Compact,
  History, Settings).
- **Messages:**
  - Your messages sit in a filled, right-aligned bubble.
  - Hermes's replies are full-width text with no bubble, so code and tables get the width.
  - Date dividers come from timestamps.
  - A "Jump to latest" pill appears when you have scrolled up.
- **Activity line** under the reply being written: a soft pulse and "Thinking", then a chip for
  each tool ("Searching the web: weather in Manchester"), with progress where Hermes gives it.
  Reasoning text is not shown.
- **Composer:** the message box, then a send button that becomes a stop button while Hermes
  works. Enter sends, Shift+Enter adds a new line.

**Streaming.**
- Text deltas are buffered and released at a steady 40 to 80 characters a second, catching up
  quickly when far behind, so output reads like typing without lagging the model.
- Only the message being written is re-rendered, at most once per animation frame. A Markdown
  block that is still open (an unclosed code fence) is drawn as provisional and settles when it
  closes.

**States.** Each one has a distinct, plain-English presentation:

| State | Shown as |
|---|---|
| Starting | The splash with the cached avatar, until the first `ready` |
| Connecting / reconnecting | A thin bar under the top bar: "Connecting to Hermes" or "Reconnecting in 8 s", with a Retry button. The chat stays readable and the composer keeps your draft |
| Offline | The bar names the layer that failed, because the helper reports Wi-Fi and Tailscale state: "No Wi-Fi", "Tailscale is signed out" or "Hermes is not answering" |
| Signed out | A full-screen sign-in (it happens by itself first when a password is saved) |
| Thinking / tools | The activity line, plus the ambient sound if it is on |
| Error in a turn | An inline card in the conversation with Hermes's message and Retry |
| Approval / question | A card pinned above the composer: the exact command, then Allow once or Deny; or the question with its choices or a text box |

**Other screens.**
- **Profile and session sheet:** profiles with main chat previews and "N more sessions", then
  that profile's sessions with search.
- **Settings:** see 4.9.
- **Media viewer, QR sheet, and a PIN pad for Settings.**
- **Setup:** Wi-Fi, then Tailscale (QR of the login link), then the Hermes address, then
  sign-in.

**Keyboard.** The Keychron works everywhere:
- **Sending and stopping:** Enter sends, Esc stops a turn or closes a sheet.
- **Chats and screens:** Ctrl+N starts a new chat; Ctrl+O lists the earlier ones; Ctrl+K opens
  the profile and session sheet; Ctrl+, opens Settings.
- **Scrolling:** Page Up and Page Down scroll the chat; Ctrl+Up and Ctrl+Down jump between
  messages.

The touch keyboard is a British QWERTY layout with £ and a symbols layer, takes the lower 40% of
the screen, and keeps the line being typed visible. The helper reports whether a Bluetooth
keyboard is connected, so the UI knows when to offer it.

**Copy.** All interface text is British English and never uses an em dash. A CI check rejects
U+2014 in `ui/` and `docs/`.

### 4.5 Look

- **Palette:** deep navy background (`#05051f`-ish), raised navy surfaces, white primary text,
  blue-grey secondary text, and a blue accent as in the app's unread dots.
- **Shapes:** round 48 px icon buttons and generous radii.
- **Avatar:** the profile's own avatar, from `profiles.get_asset` (initials on a colour when
  there is none).
- **Themes:** dark by default, with a light theme and "follow the time of day" in Settings.
- **Looks and typefaces as files:** `colours` names one of the desk's looks or a file in
  `/etc/lantern/themes/` (accent, background, aura), checked as Hermes's colours are; Hermes's
  colours go over it and the last one chosen wins. `font` and `display_font` take typefaces
  dropped into `/etc/lantern/fonts/` (any family for the touch screen; PSF console fonts of the
  small display's own sizes, so its layout never changes). No new dependency.
- **Colour tokens:** defined once and checked for WCAG AA contrast in the Playwright tests.

### 4.6 Memory budget (estimates, to be measured in milestone 0)

| | MB |
|---|---|
| Kernel, systemd, NetworkManager, BlueZ, Tailscale, PipeWire | about 220 |
| cage | about 20 |
| Chromium (browser, GPU and one renderer process) | 300 to 450 |
| The service (Python, measured at 37 to 41 on a Pi 5) | about 45 |
| The helper | about 15 |
| **Total** | **about 600 to 750 of 1,900 usable** |

zram swap (512 MB, compressed) covers spikes such as a large image. A watchdog restarts the
kiosk if Chromium passes 900 MB.

### 4.7 Screen sleep

The UI sees every touch and key, so it keeps the idle timer and asks the helper to set the
backlight (`/sys/class/backlight/*`). Brightness is set to a level or switched off with
`bl_power`.
- **Waking by touch:** the first touch only wakes the screen.
- **Waking by key:** the key wakes the screen and is also typed.
- **Waking by message:** a new message in any profile's main chat wakes the screen to a dimmed
  level, outside quiet hours.
- **Chromium:** its own screen-saver behaviour is switched off.

### 4.8 Audio

All sound comes from the browser, through one Web Audio graph, to PipeWire:
- **Sources:** speech, audio players, the ambient pad and the cues.
- **Ducking:** speech and players duck the pad.
- **Volumes:** sound effects and speech each have their own volume.
- **Quiet hours:** they mute effects.

**Streamed speech.** The service relays `speak-stream` PCM to the browser as binary WebSocket
frames, and an AudioWorklet plays them gaplessly. Playback can be stopped at once.

**Sound design** (synthesised, no files):
- **Ambient pad:** two detuned triangle oscillators and a sine sub-octave through a slowly
  moving low-pass filter. It fades in over 1.5 s once a turn has run longer than 1.2 s, so quick
  replies stay silent, and fades out over 0.8 s.
- **Cues:** a quiet filtered tick when a tool starts, a two-note rising chime when a reply
  completes, and a soft falling tone on error.

**Output choices.** PipeWire picks the device. Settings lists the outputs PipeWire sees and
remembers the choice.
- **3.5 mm:** works, with some hiss.
- **USB:** cleanest.
- **Bluetooth:** works, but shares the Pi 4's single radio with Wi-Fi and your keyboard, so
  expect the odd stutter.

### 4.9 Settings (all on screen)

| Section | Settings |
|---|---|
| Display | Brightness, dim after, off after, quiet hours, theme, text size |
| Sound | Thinking sounds on or off, effects volume, speech volume, "Read replies aloud", output device |
| Keyboard | Bluetooth devices: pair (the device becomes discoverable for 2 minutes and shows the passkey), connect, forget; touch keyboard: automatic or always available |
| Network | Wi-Fi networks (scan, join, forget, through NetworkManager); Tailscale status, sign-in by QR and sign-out |
| Hermes | Address, the signed-in account, sign out (also erases the saved password), the default profile |
| Security | Settings PIN: set, change or remove |
| System | Version, check for updates, install, roll back, restart the app, reboot, power off, and a support bundle (redacted logs, saved where Tailscale SSH can collect them) |

Changes take effect at once and are saved in `/etc/lantern/settings.toml`, a commented file people
and agents can edit too (`docs/configuration.md`). The PIN is
stored as a scrypt hash.

## 5. The device image and boot

**Base image.** Raspberry Pi OS Lite 64-bit (Trixie), flashed with Raspberry Pi Imager. Imager
sets your Wi-Fi, a user and your SSH public key. `device/install.sh` then does the rest:

1. **Packages:** `cage`, `chromium`, `plymouth`, `pipewire`, `wireplumber`, `tailscale`,
   `python3-venv`, `fonts-noto-color-emoji` and `zram-tools`.
2. **Accounts:** the `kiosk` and `lantern` users and the release layout (section 6).
3. **`config.txt`:**
   - `dtoverlay=vc4-kms-v3d` and `dtoverlay=vc4-kms-dsi-ili9881-5inch` (the Touch Display 2 5"
     on a Pi 4; confirmed in milestone 0);
   - `disable_splash=1`;
   - `gpu_mem` left at the KMS default.
4. **`cmdline.txt`:**
   - `quiet splash loglevel=3 logo.nologo vt.global_cursor_default=0 consoleblank=0`;
   - `plymouth.ignore-serial-consoles` and `fsck.repair=yes`.
5. **Plymouth:** the `lantern` theme, a navy screen with a soft progress pulse. It has no
   product logo; the avatar appears with the first UI frame.
6. **systemd units:**
   - `lantern-helper.service`;
   - `lantern.service` (with `WatchdogSec`);
   - `lantern-kiosk.service`, which runs `cage -- chromium ...` as `kiosk` on tty1 (`TTYPath`,
     `PAMName=login`), `After=lantern.service`, with `Restart=always`;
   - `getty@tty1` masked, and no other consoles. The hardware watchdog is on
     (`RuntimeWatchdogSec=15`).
7. **Chromium flags:**
   - Mode and scale: `--kiosk --app=http://127.0.0.1:8765/ --ozone-platform=wayland
     --force-device-scale-factor=2`.
   - Quiet startup: `--noerrdialogs --disable-session-crashed-bubble --no-first-run`.
   - Behaviour: `--overscroll-history-navigation=0 --autoplay-policy=no-user-gesture-required
     --disable-features=Translate,MediaRouter`.
   - Profile and cache: a profile in RAM (`/run/kiosk`), so the browser writes nothing to the
     card.
8. **Hardening:**
   - **RAM instead of card:** journald `Storage=volatile` with a 32 MB cap; `/tmp` and
     `/var/tmp` on tmpfs; `dphys-swapfile` removed, with zram in its place.
   - **Fewer writes:** `noatime` on root; `apt-daily` timers off (updates are ours).
9. **Tailscale and SSH:** `tailscale up --ssh` (you approve it once), OpenSSH disabled, and
   password logins off everywhere.

**Boot target:** under 20 s from power to a usable chat. Measured with `systemd-analyze` and a
UI mark the service logs.

**Recovery.**
- **Crashes:** each unit restarts itself.
- **Crash loops:** a service that fails five times in two minutes makes the kiosk show a plain
  "Something went wrong" screen, offering Restart, Roll back to the previous version and
  Reboot.
- **Hung renderer:** if the UI stops answering the service's heartbeat for 30 s, the helper
  restarts the kiosk.

## 6. Updates

**What CI builds.** A release tag builds `lantern-<version>-arm64.tar.zst` in GitHub Actions. It
contains:
- the built UI;
- a wheel of the service and its pure-Python dependencies;
- the helper;
- the device files;
- `SHA256SUMS`, signed with minisign once the repository has a release key (the public key
  ships on the device).

The release carries the bundle, its `.sha256` and `install.sh` itself, so a fresh Pi starts with
`curl -fsSLO .../releases/latest/download/install.sh && sudo bash install.sh --latest`. The tag
must match `pyproject.toml`'s version; a version with a letter (`0.3.0rc1`) is a pre-release,
which `--latest` passes over.

**Install layout.** Each version goes to `/opt/lantern/releases/<version>/` with its own venv;
`/opt/lantern/current` is a symlink.

**Updating** (`sudo lantern update`, which runs `install.sh --update`; built):
1. Download the bundle and check the signature and checksums.
2. Unpack it beside the running version.
3. Swap the symlink atomically and restart the units.
4. If the service (and the small display) are not running steadily within a minute, swap back
   and say so.

**Signing, when wanted:** `minisign -G -W` makes a key pair; the secret goes in the repository's
`MINISIGN_SECRET_KEY` secret and the public key in `device/minisign.pub`. A desk installed from a
bundle with that key keeps it, and from then on refuses bundles not signed with it. Until then a
download is checked only against the checksum published beside it, which catches a damaged
download but not a release replaced by someone with access to the repository.

**Settings survive.** An update never writes to `/etc/lantern` (settings, looks, fonts) or
`/var/lib/lantern` (sign-in, keys, state), and a newer version reads what an older one wrote.

The last two versions are kept. The device checks for updates daily and **never installs
without you**; Settings shows "Version 0.3.1 is available".

## 7. Security and privacy

- **Credentials** are in `/var/lib/lantern/credentials.json`: mode 0600, owned by `lantern`,
  written atomically. The file holds the access and refresh tokens and, by your choice, the
  password.
  - **The password** is used only to sign in again when the refresh token is refused. It is
    deleted if Hermes rejects it, and Sign out erases the whole file.
  - **Plainly:** a Pi 4 has no secure element. Anyone with the SD card has your Hermes
    dashboard password, and the dashboard has full control of Hermes. If the card is lost,
    change the dashboard password, which also signs every device out.
- **The browser** never sees credentials.
  - **Bridge token:** the UI bridge listens only on `127.0.0.1` and requires a per-boot token
    that the kiosk unit passes to Chromium in the start URL.
  - **Sanitising:** agent output is sanitised (no raw HTML or scripts), and the Content
    Security Policy allows only `self`.
  - **No navigation:** link clicks never navigate.
- **No listening ports** besides Tailscale's own. CI checks with `ss -ltnu` in the image tests.
- **Outbound fetches** for link previews and remote images refuse private, loopback,
  link-local and tailnet addresses (except your Hermes host), cap size and time, and send no
  cookies. Only the linked site sees the request; no third party is involved.
- **Approvals** from the desk are Allow once or Deny only.
- **The helper** accepts a fixed set of operations over a root-owned socket that only `lantern`
  can open, checks every argument and never runs a shell.
- **The Settings PIN** guards Settings and account, network and update actions. Chat stays open.
- **Remote access** is Tailscale SSH only, governed by your tailnet ACLs.

## 8. Milestones

Each milestone ends with its tests passing and a short demo.

### M0: Prove the risky parts (1 to 2 days, Mac and VPS; the hardware items wait for the Pi)

- **Platform hint:** confirm `platform_hints.lantern` shapes replies in the main chat when the
  desk sends to it, given that the main chat may be bound to the source of the client that
  created it. If it does not, keep a short hidden opening note in new chats and decide
  together what to do for the main chat.
- **Activity from elsewhere:** confirm what the desk receives when your phone, or a routine,
  adds to a main chat the desk has open (live events or only `sessions.changed`).
- **Hermes calls:** ~~check that `session.compress` and `speak-stream` behave as the source says on
  0.22.5~~ Done: both work (`docs/tested.md`).
- **On the Pi (later):** the Touch Display 2 overlay, cage and Chromium RAM, scrolling
  smoothness, and boot time.

### M1: Boot to chat with streamed text (MVP)

- **Service:**
  - native sign-in with refresh and the saved password; heartbeat; mode detection;
  - the fixes in 4.1;
  - profiles and main chats, and New chat;
  - the UI bridge;
  - critter, look and plugin code removed.
- **UI:**
  - the chat screen with Markdown and code;
  - streaming at a typing pace, Stop, the activity line and tool chips;
  - every connection state;
  - the physical keyboard.
- **Device:**
  - `install.sh`, the units, Chromium flags, the Plymouth splash and hardening;
  - Tailscale SSH.
- **Exit:**
  - on a Mac, the full flow against the fake Hermes and against a live Hermes;
  - on the Pi, power-on to a streamed answer in under 20 s, with idle RAM under 800 MB.

### M2: Every kind of media

- MEDIA tags and Markdown images; the image viewer.
- Audio players; file cards.
- Link cards with favicons and the QR sheet.
- Read aloud: the button, the setting and streamed playback.
- Approval and question cards.
- **Exit:** a scripted reply from the fake containing every kind of media renders correctly,
  and the same set is checked once against a live Hermes.

### M3: The appliance

- The profile and session sheet with search; Compact.
- All of Settings, with the helper (Wi-Fi, Bluetooth, Tailscale, backlight, volume).
- The touch keyboard; sleep, dim, wake and quiet hours.
- The thinking sounds.
- The Settings PIN.
- Signed updates and rollback; crash-loop recovery.
- **Exit:**
  - a 72-hour soak with network chaos (section 9) and no memory growth beyond 5%;
  - 20 random power cuts, every one booting cleanly;
  - an update and a rollback, both done from the screen.

### M4: Polish

- A CI-built image (pi-gen) with an on-screen first-run wizard (Wi-Fi, Tailscale QR, Hermes
  address, sign-in).
- An optional read-only overlay root with a data partition.
- Performance work.
- Accessibility pass.
- New README, AGENTS.md, `docs/local-api.md` and screenshots taken on the Pi.

## 9. Test plan

**Python** (`pytest`, under 30 s, no network beyond 127.0.0.1)

- **The fake Hermes:** `tests/fakes/dashboard.py` is brought up to the current contracts. It
  covers:
  - native PKCE and refresh;
  - `profiles.list`, plain and authority modes, and the heartbeat;
  - `session.reclaimed` and `compress`;
  - media, files and stream tickets;
  - `speak-stream`, approvals and clarify.

  Like Hermes, it rejects any undeclared parameter key.
- **Contract test:** every request the service builds is checked against Hermes's published
  contract (`gateway-contract.openrpc.json`) for 0.22.5 and for current main, so drift shows
  up as a failing test, not a broken desk.
- **Unit tests:**
  - MEDIA tag parsing (the cases from Hermes's own parser, including tags inside code);
  - link-preview limits and private-address blocking;
  - credential handling (a refused password is deleted, Sign out erases everything);
  - update verification (a bad signature or checksum is refused, and rollback works);
  - the helper's argument checks.
- **Live test (opt-in, `LANTERN_LIVE=1`):** against a live Hermes. It signs in, lists profiles,
  runs one turn in a throwaway session and deletes that session with `session.delete`, as was
  done while writing this plan.

**UI**

- **Vitest:**
  - Markdown rendering;
  - the sanitiser, against a set of XSS payloads;
  - streaming pacing;
  - link extraction;
  - keyboard shortcuts.
- **Playwright** at 640x360 (landscape) and 360x640 (portrait) CSS pixels, scale 2, against the fake:
  - screenshots of every screen and state, dark and light, at all three text sizes, compared
    with approved images;
  - flows: send, stop, approve, new chat, compact, switch profile, QR sheet and settings;
  - a contrast check of the colour tokens.

**On the Pi**

- **Measured budgets:**
  - boot to a usable chat under 20 s;
  - idle RAM under 800 MB;
  - no main-thread task over 50 ms while streaming (Chromium tracing);
  - smooth scrolling through a 200-message chat.
- **Soak:** 72 hours with Wi-Fi switched off and on, the Hermes dashboard restarted, the service
  killed and Tailscale bounced.
- **Power cuts:** 20 random pulls during idle, streaming and updates.
- **Manual checklist (you):**
  - touch accuracy and scrolling;
  - switching the K8 Pro between Mac and desk;
  - sleep and wake;
  - speaker quality;
  - readability at your normal distance.

**CI** runs pytest, pyflakes, Vitest, Playwright, the em dash check and the bundle build on
every push. A tag publishes the signed bundle.

## 10. Developing on a Mac

```sh
uv venv .venv && uv pip install --python .venv/bin/python -e ".[dev]"
.venv/bin/lantern fakehermes --port 9119 &                      # or a live Hermes
LANTERN_HOME=/tmp/dev .venv/bin/lantern setup http://127.0.0.1:9119 --no-service
LANTERN_HOME=/tmp/dev .venv/bin/lantern run --dev &             # bridge on 127.0.0.1:8765, fake helper
cd ui && npm install && npm run dev                              # Vite, proxied to the bridge
```

- **The browser:** open the Vite address in Chrome with the device toolbar set to 640x360 at
  DPR 2, or start Chrome with `--app=... --window-size=640,360 --force-device-scale-factor=2`
  to mimic the kiosk.
- **Hardware stand-ins:** `--dev` swaps the root helper for a fake one with simulated Wi-Fi,
  Bluetooth, backlight and updates, so every Settings screen works on the Mac.
- **Sound:** plays through the Mac's speakers.
- **Fake Hermes:** sends scripted replies (slow, tools, every kind of media, an approval, an
  error, a disconnect) on trigger words, so each state can be shown on demand.
- **On real hardware later:** `make deploy PI=<tailnet name>` copies a development bundle over
  Tailscale SSH and restarts the units, with no reflash.

## 11. Risks and open questions

- **Hermes's internal API moves.** `/api/ws` is what Hermes's own apps use, not a frozen public
  API. Mitigations:
  - one module speaks it;
  - mode detection and the drop-and-retry of optional keys;
  - the contract test against two Hermes versions.
- **Formatting in the main chat** depends on M0's finding about the platform hint.
- **The Touch Display 2 on a Pi 4** needs the right overlay and a 15-pin cable (both in the
  box). Touch through Wayland under cage is expected to work but has not been run yet.
- **Bluetooth** carries the keyboard and possibly a speaker, alongside Wi-Fi, on one radio.
- **Chromium memory** on 2 GB is estimated, not yet measured; it is the first thing M0 checks
  on the Pi.
- **The saved password** is a deliberate trade of security for convenience (section 7).

## 12. The small display

Asked for on 15 December 2026: Lantern on a small display attached to the Pi (2 GB, Raspberry Pi
OS Lite 64-bit, headless, reached over SSH and Tailscale), with voice in through a USB microphone,
text out on the screen, and audio out later. The panel is a **2.8-inch ILI9341 SPI module,
240x320, sold by Fasizi**, used on its side at 320x240. On 16 December 2026: it is the touch
version (an XPT2046 resistive layer, with a stylus), the microphone is a RILL USB mini
microphone, and there is no keyboard. Later the same day: the first desk's wiring, inside its
case, puts RESET on GPIO 24 and DC on GPIO 25 with `rotate=270`, and on this board touch needs
three short solder links (T_CLK, T_DIN and T_DO to SCK, SDI and SDO), since a Pi pin takes one
jumper; without them the panel is display-only. On 17 December 2026: those links may not be
made, so the display must also work without touch (below, "Without touch"). Setup notes, wiring
and the driver lines: `docs/small-display.md`.

| Area | Decision | Why |
|---|---|---|
| What draws | `lantern display`, a process of its own and one more client of the local API: the screen's WebSocket with this boot's token, as the `kiosk` account, or the Unix socket from a shell. It draws straight into the Linux framebuffer | No browser on 2 GB (Chromium is the largest cost in section 4.6). No protocol change, and the screen still holds no credential |
| Dependencies | None new. Pixels are packed with the standard library (`array`, slices to turn the picture, `zlib` for PNG previews), and the framebuffer is found and described with `ioctl`s | Rule 8. Pillow, pygame, SDL or LVGL would each be a native dependency for a screen that only shows text |
| Font | Terminus (SIL OFL 1.1): the bitmap PSF files Debian's console uses, bundled unchanged, 68 KB for regular and bold from 6x12 to 16x32 | Crisp at 320x240, where anti-aliased fonts blur. It covers Latin, Greek, Cyrillic, box drawing and the common symbols |
| Layout | The largest size that gives at least 28 columns and 8 lines: 10x20 at 320x240 (30 columns, 9 lines on a full page), between a top bar and a dock in 8x16 (below). The text size setting moves it a step (compact: 8x16, 38 by 11). It lays out from 128x64 to 800x480, either way round | Readable at arm's length on a 2.8-inch panel. The dock costs a line a page, and says what a touch does, which a touch screen with no other controls needs |
| Colour | True black with cards a step lighter, neutral greys and one accent, amber by default, from a new `accent` setting (`amber`, `green`, `blue`, `white`); your own message on a bubble tinted with it. Warnings coral, errors red. `light`: white cards on light grey; `mono`: outlines. The touch screen does not read `accent` yet | Blue and purple read as generic; one warm colour on true black suits the desk, and the cards stay quiet on the panel's black glass |
| What it shows | The latest exchange (your message in a bubble, two lines at most, then the reply on a card), Markdown laid out for a character grid, a bubble of dots while Hermes thinks and the newest lines while it writes. Long replies turn their own pages, ending between blocks or list items, or at least after a sentence, where they can, with arrows at the card's edge and page dots in the dock. The setup, sign-in and phone-pairing steps on a card, a clock when resting, then off, with quiet hours | A reply on a 2.8-inch screen must be readable without touching it |
| Touch | The XPT2046 through the kernel's `ads7846` driver, read from `/dev/input` with `struct` (no `evdev` package). A pressure threshold, two steady readings to start a touch and 60 ms up to end one. A three-point affine calibration (`lantern display --calibrate`), saved as the `touch_calibration` setting, takes care of rotation and mirroring. Tap right or left half: next or previous page; any touch pauses paging | Standard library only (rule 8); three points cover every way the layer can be mounted |
| Approvals | Two buttons in place of the dock, Deny and Allow once, half the width and at least 56 px tall, dimmed until armed, outlined while pressed. A press counts only if released on the same button, and not in the 0.3 s after the buttons appear or the screen wakes (the waking touch does nothing else). A tap beside them turns the question's pages and never records | Rule 4 still holds in the service; a wake tap must never approve anything; a long command must be readable before it is allowed |
| Drawing cost | Only rows that changed are written, at most 12 frames a second, and only while something moves: a page slides in and a new exchange rises over a quarter of a second (three frames), the working dots change a few rows five times a second, the dot breathes while connecting. When nothing happens, one redraw a minute for the clock. Rounded corners are drawn a row at a time with one blended pixel at each edge. On a laptop: 1.4 to 3 ms a frame at 320x240 and 18 MB resident (still to be measured on the Pi) | Kind to the CPU and the SPI bus; motion says something changed, never decoration |
| Driver | The kernel's `fbtft` (`dtoverlay=fbtft,spi0-0,ili9341,...`), given to the installer with `--overlay`. `mipi-dbi-spi`, the newer driver, also makes a framebuffer and works the same way | One config.txt line and no compiled code; any panel with a framebuffer driver works |
| Install | `install.sh --small-display`: no cage, Chromium, Plymouth, PipeWire or emoji fonts; `alsa-utils` for the microphone; `lantern-display.service` instead of the kiosk, booting to `multi-user.target` | The smallest system that does the job. Run again, it keeps the mode and the overlay lines |

**The app layout (decided and built 16 December 2026; not yet run on a Pi).** Asked for: the small
display should feel like a modern app on this exact panel (320x240, resistive touch, no keyboard
or speaker, the USB microphone as the only voice input), with no new dependency.

| Area | Decision | Why |
|---|---|---|
| Top bar | 20 px: a connection dot (the accent, breathing while connecting, coral when not), the agent's name, a short state word (Ready, Thinking, Writing, Working, Asking, Listening, Transcribing, Offline, Not sent) and the clock | The state at a glance, in a word; the detail goes in the dock |
| Dock | 22 px along the bottom, saying what a touch does now: "Hold to talk" on a pill that lights the moment a finger lands (before the 250 ms hold counts), what Hermes is doing and for how long, "Let go to send" and a slide-to-cancel track while recording, "Tap to cancel" while transcribing, why voice is off, the page dots. Approval buttons take its place | With hold-anywhere as the only way to talk, the screen has to say so; the lit pill is the feedback a resistive panel otherwise lacks |
| Voice screens | A microphone drawn from shapes, swelling with the level; the seconds as m:ss; the last four seconds of sound as a waveform, which a light passes over while the words come back. Sliding away tints it towards coral as the track fills; cancelling still happens at 40% of the width, as before | The finger is on the glass and hides part of it: the state must read from any part of the screen |
| Shapes | Rounded rectangles and discs a row at a time, the edge pixel blended with what is under it; outlines for `mono`; pixel icons (microphone, tick, cross, arrows, picture, sound, file) at whole-number scales | Smooth enough at 320x240 without an imaging library |
| Not calibrated | A note above the conversation, with the command, until `touch_calibration` is set; the calibration screen has targets and progress dots | First boot on a turned panel: taps land in the wrong place until then |
| Checked | The tests draw every scene at five sizes, three themes and three text sizes and fail if any text is cut off | Small screens hide overflow easily |

**Without touch (decided and built 17 December 2026; not yet run on a Pi).** Asked for: a UI that
does not need the touchscreen, since the touch links need soldering. Still no speaker, no audio
out and no new dependency, and no protocol change.

| Area | Decision | Why |
|---|---|---|
| Input | Anything Linux sees as keys, read from `/dev/input` with `struct` like the touch panel (`display/keys.py`): one push button on GPIO 26 and ground (pins 37 and 39, free beside the panel's wiring) made a key by the kernel's `gpio-key` overlay with `keycode=582` (`KEY_VOICECOMMAND`), a USB or Bluetooth keyboard, a numpad, a macro pad, a presenter remote, or a mouse (left button and wheel). A keyboard also types (British or American layout, taken from the Pi's own setting), and is grabbed (`EVIOCGRAB`) so typing never reaches the console; any key that never types can be made the button (`button` setting). Found by capability, every 2 s, so they can be plugged in at any time; never the touch panel, a power button or HDMI's remote control | No soldering and no part beyond a button with leads or a spare keyboard. 582 because nothing else on the Pi reacts to it: the overlay's default keycode is the power key |
| One button | A press (under 0.4 s) turns the page, going round to the first after the last; a hold records from the moment it went down and sends on release; a press while transcribing cancels. On an approval a press moves between Deny and Allow once, and a hold of one second answers with the one shown, which fills from the left as it is held | Everything with a single control, and a deliberate, visible second before anything is allowed |
| Keyboard | Space or Enter as the button, and on an approval they answer at once; arrows and Page Up/Down turn pages (on an approval, Left/Right choose and Up/Down page the question); Esc cancels a recording | What a keyboard user would try first |
| Approvals | Slimmer buttons above the dock; the choice a press would give is filled and the other outlined, Deny at the start of every question; the dock says which keys answer. An answer carries the question shown when its press began, and the display drops it if the question changed (this also now covers touch). The 0.3 s arm and the waking press still count | Rule 4 holds in the service as before; a hold must never answer a question that appeared under it |
| Nothing plugged in | The conversation only: long replies page themselves, an approval's question goes round its pages, the dock says to answer on another device, and the empty screen says what to plug in to talk | A glanceable screen is still worth having; `lantern chat` covers input |
| Hints | The dock and the empty screen name the control ("Hold the button to talk", "Hold Space to talk") where there is room. A button wins over a keyboard, and a keyboard over a mouse, when several are plugged in | The screen is the only manual |
| Not done | Keys are not grabbed from the text console (harmless there, and a console on HDMI keeps working). No wake word or always-on listening (since built for the native screen, off by default: "The wake word", below). Touch over the Pi's second SPI bus (separate pins, so no links) looks possible with a custom overlay but is untried | Simple first; nothing listens unless a key is held |

**Voice in (decided and built 16 December 2026; not yet run on a Pi).**

| Area | Decision | Why |
|---|---|---|
| Trigger | Touch push-to-talk: hold the conversation for 250 ms to record, let go to send. A shorter tap turns the page and its audio is thrown away on the display. Slide away to cancel while holding; tap to cancel while transcribing. 60 s at most. Without touch, the same with a button or Space held for 0.4 s ("Without touch", above) | Nothing listens unless the screen or a key is held, or the owner turns the wake word on (below) |
| Capture | Beside the display (the `kiosk` account is in `audio`), with `arecord` at 16 kHz mono S16_LE, started on touch-down so the first word is not clipped, and stopped on release. The first USB card is found in `/proc/asound`; the `mic` setting or `LANTERN_DISPLAY_MIC` overrides it | No new dependency; the device is only open while the screen is held |
| Hand-off | New operations `voice.start`, `voice.audio`, `voice.end`, `voice.cancel` and `voice.check`, and a `voice` event (`docs/local-api.md`). Audio goes to the service as it is recorded, about 100 ms at a time | Rule 5. The service is the only holder of credentials, so it makes the call |
| Transcription | OpenRouter's `POST /api/v1/audio/transcriptions`, called by the service itself with a key only it can read. Hermes has no documented endpoint for it, and rule 1 rules out relying on an undocumented one. The transcript goes to Hermes through the same path as a typed message | A small HTTPS call instead of a local model on 2 GB |
| Model | `openai/whisper-large-v3-turbo`, providers in the order Groq, DeepInfra, with fallbacks on; `language: "en"`. Changeable with `lantern stt-model`, kept in `config.json` so no local API client can change where recordings go | Turbo is Whisper Large v3 with a much smaller decoder, made for speed, and strong on English. OpenRouter serves it through Groq (hardware built for low latency), DeepInfra and Prime Intellect. Smaller models such as NVIDIA's Parakeet TDT 0.6B v3 (Prime Intellect, Together) may be quicker still and are worth trying. Not yet measured: OpenRouter's model list gives no latency for these endpoints, and no key was used in development. The service logs the timings of every message, to measure it on the Pi |
| Latency | WAV with silence trimmed from both ends; one kept-alive HTTPS connection, opened as recording starts; the language given; a 15 s limit with a plain message | Most of the wait is the provider's; the rest is kept off the path |
| Security | The key in `openrouter-key`, mode 0600, set with `lantern setup` or `lantern stt-key` (from the terminal or standard input, never an argument). Never sent to a screen, the pairing page or the local API; never logged, nor the audio or the words. Audio in memory only, dropped when the request ends. `data_collection: "deny"`. The OpenRouter address is not a setting | Hermes can reach email; voice must add as little as possible |
| Lock | There is no lock yet. The lock planned in section 1 is a PIN on Settings only, with chat open, and voice only sends chat, so it gets round nothing. **If a lock that closes chat is ever built, `voice.start` must be refused while it is on**, and `settings.set` from the small display (its calibration) must follow the same rule as other settings | Voice must never be a way past the lock |

**The wake word (decided and built 24 December 2026; not yet run on a Pi).** Asked for: talking
to the desk like an Alexa, since it has no button and a keyboard is a nuisance to keep beside it.

| Area | Decision | Why |
|---|---|---|
| Trigger | `wake_word` in settings.toml, off by default; "Hey Hermes" is Jack's choice of phrase. Push to talk stays as it was, and records from the same open microphone | An open microphone is the owner's choice, so only the file has it: no screen and nothing Hermes can reach |
| Where | In the native screen (`screen/src/wake.rs`), on the desk itself. Audio goes to the service only after the phrase | The room is never sent anywhere |
| Models | openWakeWord's two shared models and its other phrases, downloaded by `screen/device/wake-models.sh` and checked by SHA-256, not shipped: they are CC BY-NC-SA 4.0. "Hey Hermes" is Lantern's own small model on top of them, trained on computer-made voices, British ones first, and shipped in `screen/device/wake/` | Ready made, small and good at this; the licence does not fit the repository's. Nobody publishes a "Hey Hermes" |
| New dependency | `tract-onnx`, which runs the models. Pure Rust, nothing to install on the desk. The binary grows and the process takes about 30 MB in all | ONNX Runtime would be a C++ library to ship; Python with openWakeWord would be far heavier on 2 GB |
| Ending | By loudness, against the room and the phrase: 1.3 s of quiet sends, 5 s of nothing drops it, 25 s is the most | No key is let go to end it |
| The clock | The phrase opens it | Jack's choice: the lock has no PIN and any key opens it. **If a PIN is ever built, the wake word must be refused while it is on** |
| Questions and approvals | A question from Hermes can be answered by voice (`voice.start` with `answer`). An approval never can: the service refuses, and the screen says it takes a press | Asked for: with no keyboard, an open question left the desk stuck. A voice is not proof of who is speaking |
| Heard but not usable | The screen says why each time, and logs it. A recording that never ends is given up after 40 s, a transcription after 60 s | Saying the phrase to a desk that does nothing is worse than any reason |
| A restarting Hermes | Tried at least every 4 to 6 seconds for ten minutes after a working connection is lost, then every 30 to 45. A 5xx no longer drops the sign-in | It is back in a minute or two, and backing off left the desk deaf for as long again |

**Replies read aloud (decided and built 24 December 2026; not yet heard from a Pi).** Asked for: the
desk talking back, on a Sony SRS-XB12 over Bluetooth.

| Area | Decision | Why |
|---|---|---|
| Playing | The native screen (`screen/src/speech.rs`) plays the service's `speech.*` audio with `aplay`, on the `speaker` setting's device. Empty by default, and only the file has it | The service already streamed it; `alsa-utils` is already there. The desk stays silent until its owner says otherwise |
| Bluetooth | BlueALSA (`bluez-alsa-utils`), set up by `screen/device/speaker.sh`: playing only (`a2dp-source`), and a small service that reconnects | PipeWire wants a login session, which the desk has none of, and more memory |
| What is spoken | Only the answer to something asked at this desk, once, and only while the chat shows. Never the phone's messages, routines or approvals, nor anything on the clock | The room hears it, and Hermes can read email |
| When | From the first sentence, while Hermes is still writing (`src/lantern/reading.py`). Code, links and brackets are left out or smoothed on the way to the voice, never on the screen | Waiting for the whole reply cost 4 to 5 seconds on the Pi |
| Hermes's words | The desk's note says that the reply will be heard, only when it will | Hermes cannot tell, said that it couldn't speak, and wrote for a page |
| Talking over it | The wake word stops the reply (and Hermes, if still writing) and records the next question. "Stop" alone is not sent. An answer that says the wake word's name is let finish | As Alexa does |
| Another voice | Hermes can change its own voice when asked (`change_voice`), to one on the desk's short list for the speech model in use (`src/lantern/voices.py`). The desk writes that one value to Hermes's config. The model, address and key stay the owner's | Hermes reads email and web pages, which could try to steer it. The worst they can do here is a different voice |
| Speed | `speech_speed`, done by the screen itself (WSOLA, the pitch stays) | Hermes 0.22.5 does not pass a speed on when it streams speech, and this works with every voice |
| A slow answer | After 10 seconds without a word the header counts. The wake word works meanwhile: the next question replaces the one waited for, once something has been said. A stopped reply that Hermes never ends is given up after 6 seconds | One took 214 seconds to begin (24 December 2026) |
| Hearing itself | While it speaks, and 0.8 s after, nothing is recorded, but the wake word is still listened for | There is no echo cancellation, so the voice has to be louder than the speaker at the microphone. A USB speakerphone with its own would do better |
| New dependency | `symphonia` (MP3 and WAV, pure Rust), for a Hermes voice that cannot stream | Those voices send one MP3, which `aplay` cannot play |

**Open questions.**
- Replies written for a 30-column screen: `prompts/setup-hermes.md` now has a `platform_hints`
  entry for the small display beside the desk's; whether it shapes replies is not yet checked.
- Which OpenRouter model and provider answer fastest from the desk's network: to be measured on
  the Pi with `lantern talk` and the service's log.
- Whether the RILL microphone needs its gain set (`alsamixer`) for speech at arm's length.
- Nothing here has run on a Pi, on the panel or with a real OpenRouter key yet (`docs/tested.md`).
