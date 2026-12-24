# Plan: Lantern as a desk appliance

Status: **approved** (19 November 2026), and changed a good deal since. What has actually been run is
in `docs/tested.md`.

> **The screen changed (24 December 2026).** This plan began with a web page in Chromium on a 5-inch
> Touch Display 2, and later added a text display in Python for a 2.8-inch SPI panel. Both are gone.
> The desk is the 2.8-inch panel, and its only screen is `lantern-screen` (`screen/`), designed in
> [docs/native-ui.md](docs/native-ui.md). The sections that were only about the older screens are cut
> down to a line; their text is in git's history. Elsewhere, "the UI", "the browser" and the Touch
> Display 2 are of their time.

Lantern is a dedicated, appliance-like desk device for chatting with your own Hermes Agent. It boots
straight into a full-screen chat with no visible operating system.

This plan comes from reading the whole repository, the Hermes docs, the Hermes source (`main`
at `ae2a81ccc0`, 16 November 2026) and the protocol notes from Hermes Desktop. The important
claims were checked against a live Hermes on a VPS (Hermes 0.22.5, release 2026.9.24).
What was checked live is marked **(live)**.

## Changes after approval

- **One screen** (24 December 2026). Asked for: keep the native screen and retire the old ones, so that
  an agent writing a widget is never led to the wrong place. Removed: the web screen (`ui/`), the
  text display (`src/lantern/display/`), their fonts, units, installer modes, settings and tests. An
  old setting left in `settings.toml` is passed over, and the bundle now carries the screen, so an
  ordinary update installs and, if it fails, puts back both together. What the old screens could do
  and this one cannot yet is listed in `docs/native-ui.md`, section 12.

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
  says `capture.able`.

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
- **Typefaces from a trusted place** (17 December 2026). Hermes may add a font when asked, never from
  an address it is given: any Google Fonts family, from Google's repository, each file checked
  against its listing's git checksum. Only font files and a licence are written, into a folder of
  their own, through `links.py`.
- **The lock screen is Hermes's to draw** (24 December 2026). Hermes may put anything it can draw on the
  lock screen: pixel art, animation, wallpapers, the cover of what is playing ([scenes](docs/scenes.md)).
  A scene is data the service checks and the screen draws, so nothing in one can run. What data cannot say, a
  program can: a script Hermes writes, off until the owner allows it, in a process that has given up everything
  but drawing. Hermes gets a preview, never the lock screen itself. With more in its reach, its reach is
  narrower: only over Tailscale, by groups of tools the owner picks (`hermes_may`), and every change can be
  undone (`lantern undo`). The line of 17 December stands: the lock, approvals, the microphone, secrets and
  these permissions stay the owner's.
  New on the device, all in the one screen program: `rhai` (the scripts' language; it has no way to reach a file or
  the network, which a Lua or JavaScript engine would need taken out, and it is pure Rust, so nothing to install) and
  `font8x8` (public-domain bitmaps for pixel-art words). The service needed nothing new.
- **As open as a Linux desktop, in files** (24 December 2026). How the desk looks is a handful of TOML files that
  Hermes and the owner both edit ([the desk's files](docs/desk-files.md)): what shows and when (`desk.toml`), scenes,
  looks and pictures. Hermes is refused far less, because it can compose what no tool is named after, and reads a guide
  that says how (`desk_guide`). It writes by name, never by path; a file is checked before it is written and undone with
  its text as it was; and settings, permissions, secrets and the system are not among them. A picture may come from
  Hermes's own machine, by the way the pictures in its replies already do. Refusals are logged with their reasons.
- **Bigger displays through fbdev** (24 December 2026). HDMI and the Touch Display 2 are drawn through the framebuffer
  the kernel keeps for them, by the code that draws the SPI panel, with the picture turned if need be. Driving DRM
  directly would add page flips (no tearing) and several hundred lines; it waits until tearing is seen to matter.
- **A message's menu** (19 November 2026). Hold a message (480 ms) or right-click it: six emoji
  reactions sent to Hermes with `message.react` as the owner (Hermes passes reactions to the agent
  only with `display.message_reactions` on, which Settings can turn on), Longer answer, Reply
  (a quote in the message), Edit and send again, Read aloud and Copy text. The menu itself went
  with the web screen; the service still has the operations.

## 1. Decisions

| Area | Decision | Why |
|---|---|---|
| UI stack | One native program in Rust with Slint, drawing straight to the panel (`docs/native-ui.md`). It replaced Chromium under `cage` | 20 to 40 MB of RAM instead of 300 to 450, and text and pictures drawn for the panel's own pixels |
| Existing code | Keep the Python service and its Hermes connection, and rebuild the UI as a local web app. Remove the critter, the shared look, every write the device makes into Hermes, the LVGL app, the plugin route and the third-party app SDK | The service already works against your Hermes **(live)**; the rest does not fit a professional single-purpose device |
| Conversations | Follow Hermes's official clients (Bot Mode): each profile has one **main chat**, its canonical "Bot Chat", shared with your phone and Mac. **New chat** opens an ordinary side session. **Compact** keeps the main chat going with fresh context. After a quiet spell (`new_chat_after_s`, 4 hours) the desk shows a fresh main chat, made by the first message, with the earlier one a key or tap away | The same model as the Hermes apps you showed, so the desk, phone and Mac agree. Hermes Desktop's "long break" offers the same fresh start (its default is to compact after 6 hours); a desk's day breaks into a morning, an afternoon and an evening, so 4 hours |
| Profiles | All profiles, opening on Hermes's main chat; a sheet lists each profile with its main chat and its other sessions | Matches the app you showed; `profiles.list` returns each profile and its main chat **(live)** |
| Text size | "Comfortable": about 3.2 mm body text, about 34 characters a line; Compact and Large in Settings | Readable from 60 to 70 cm without making replies tiresome to scroll |
| OS and boot | Raspberry Pi OS Lite 64-bit (Trixie), the screen as a systemd unit, a quiet kernel | No desktop session, about 300 MB lighter than the desktop image, fully under our control |
| SD card | Hardened writable root: logs and temporary files in RAM, no swap file on the card (zram instead), atomic writes, fsck on boot. A read-only overlay is a later option | Most of the robustness for little cost, and updates stay simple |
| Updates | Bundles built by GitHub Actions and signed with minisign. The device verifies a bundle, installs it beside the current version, switches a symlink and rolls back by itself if the new version fails a health check | Nothing compiles on the Pi; installs are atomic and reversible |
| Sleep | Dim after 2 minutes and switch off after 10. Wake on a key, a touch (the waking touch is swallowed) or a new message in a main chat. Quiet hours 23:00 to 07:00. All adjustable | Saves the backlight and the panel, with no surprise taps |
| Speaker | A Bluetooth speaker through BlueALSA (section 12) | Replies read aloud |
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
screen/             the screen (Rust, Slint)
src/lantern/
  bridge.py         serves the screen a WebSocket and its pictures on 127.0.0.1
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
device/             install.sh, the systemd units, the panel's and touch's overlays, tmpfs and
                    journald drop-ins
.github/workflows/  tests, bundle builds and (later) the image build
```

Python's minimum version rises from 3.9 to 3.11. The device runs Trixie (3.13), and Bullseye
support only existed for older Pis.

## 3. Hermes-side setup (one time, done by you)

1. **The platform hint.** A `platform_hints` entry in Hermes's `config.yaml`, which
   `prompts/setup-hermes.md` gives.

2. **Remove what the old Lantern left behind**, if anything (checked with you first):
   `plugin-data/lantern/`, `skills/lantern/`, and any `Lantern:` entry in `memories/MEMORY.md`.

3. Nothing else: no plugin, no new port, no restart.

## 4. Architecture

```
 Raspberry Pi 4                                                      your Hermes
┌─────────────────────────────────────────────────────────┐        ┌───────────────────────┐
│ lantern-screen (kiosk user)                             │        │ hermes dashboard      │
│   draws the panel; touch, keys, microphone, speaker     │        │  /api/ws   JSON-RPC   │
│        │ ws://127.0.0.1:8765 (token-gated)              │Tailscale│  /api/sessions, media│
│ lantern run (lantern user)                              │◄──────►│  /api/audio/*         │
│   Hermes connection, roster, media, links, speech       │ HTTPS  │  /auth/native/*       │
│        │ Unix socket (fixed operations)                 │  WSS   └───────────────────────┘
│ lantern-helper (root): Wi-Fi, Bluetooth, backlight,     │
│   Tailscale, volume, updates                            │
└─────────────────────────────────────────────────────────┘
```

Three processes, three accounts:

- **The screen runs as `kiosk`.** It talks only to `127.0.0.1:8765` and has no credentials.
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

### 4.4 The screen

[docs/native-ui.md](docs/native-ui.md): the toolkit, the layouts, touch, the keyboard, the one
button, sleep, pictures and motion.

### 4.5 Look

- **Palette:** deep navy background (`#05051f`-ish), raised navy surfaces, white primary text,
  blue-grey secondary text, and a blue accent as in the app's unread dots.
- **Shapes:** round 48 px icon buttons and generous radii.
- **Avatar:** the profile's own avatar, from `profiles.get_asset` (initials on a colour when
  there is none).
- **Themes:** dark by default, with a light theme and "follow the time of day" in Settings.
- **Looks and typefaces as files:** `colours` names one of the desk's looks or a file in
  `/etc/lantern/themes/` (accent, background, aura), checked as Hermes's colours are; Hermes's
  colours go over it and the last one chosen wins. `font` takes a family dropped into
  `/etc/lantern/fonts/`. No new dependency.
- **Colours:** defined once, in `screen/ui/theme.slint`, and set from the service's `theme`.

### 4.6 Memory

[docs/native-ui.md](docs/native-ui.md), section 5, has the screen's; `docs/tested.md` has what was
measured on the Pi.

### 4.7 Screen sleep

[docs/native-ui.md](docs/native-ui.md), section 9.

### 4.8 Audio

Replies read aloud, on a Bluetooth speaker: section 12. The ambient sounds first planned here were
never built.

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
sets your Wi-Fi, a user and your SSH public key. `device/install.sh` does the rest; its header lists
the steps, and `docs/small-display.md` the panel's.

**Recovery.** `lantern.service` and `lantern-screen.service` each restart themselves, the screen with
no limit since nothing else draws on the panel. Neither SSH nor Tailscale depends on them. An update
whose service or screen is not running steadily within a minute is undone.

## 6. Updates

**What CI builds.** A release tag builds `lantern-<version>-arm64.tar.zst` in GitHub Actions. It
contains:
- the screen, built for 64-bit ARM (`lantern-screen`), with its unit and installer;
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
4. If the service and the screen are not running steadily within a minute, swap back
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
- **The screen** never sees credentials.
  - **Token:** the bridge listens only on `127.0.0.1` and requires a per-boot token, which only the
    screen's account can read.
  - **Agent output** becomes a closed set of blocks, HTML shown as text, and links open nothing.
- **Listening ports:** the desk's tools for Hermes (8771), on its Tailscale address only, for callers on the tailnet
  with the desk's token, unless the owner sets `hermes_from = "anywhere"`. Nothing else but Tailscale's own and SSH.
- **Outbound fetches** for link previews and remote images refuse private, loopback,
  link-local and tailnet addresses (except your Hermes host), cap size and time, and send no
  cookies. Only the linked site sees the request; no third party is involved.
- **Approvals** from the desk are Allow once or Deny only.
- **The helper** accepts a fixed set of operations over a root-owned socket that only `lantern`
  can open, checks every argument and never runs a shell.
- **The Settings PIN** guards Settings and account, network and update actions. Chat stays open.
- **Remote access** is Tailscale SSH only, governed by your tailnet ACLs.

## 8. Milestones

The milestones were the web screen's, and are done or dropped. `docs/tested.md` says what has run.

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

**The screen.** `cargo test` for its rules, and a screenshot tour against the fake Hermes at four sizes
(`make screen-shots`).

**On the Pi**

- **Measured budgets:**
  - boot to a usable chat under 20 s;
  - idle RAM under 800 MB;
  - no main-thread task over 50 ms while streaming ;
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

**CI** runs pytest, pyflakes, the em dash check, the screen's checks and tour, and the bundle build on
every push. A tag publishes the signed bundle.

## 10. Developing on a Mac

The [README](README.md#developing-on-a-mac-or-any-computer) has the commands. `make deploy PI=<tailnet
name>` copies a development bundle over Tailscale SSH and installs it.

## 11. Risks and open questions

- **Hermes's internal API moves.** `/api/ws` is what Hermes's own apps use, not a frozen public
  API. Mitigations:
  - one module speaks it;
  - mode detection and the drop-and-retry of optional keys;
  - the contract test against two Hermes versions.
- **Formatting in the main chat** depends on M0's finding about the platform hint.
- **Bluetooth** carries the keyboard and possibly a speaker, alongside Wi-Fi, on one radio.
- **The saved password** is a deliberate trade of security for convenience (section 7).

## 12. The small panel

The desk's panel is a **2.8-inch ILI9341 SPI module, 240x320, sold by Fasizi**, used on its side at
320x240, with an XPT2046 resistive touch layer. `docs/small-display.md` has the wiring, the driver
lines and the installing; `docs/native-ui.md` how the screen uses it.

**Voice in (decided and built 16 December 2026; not yet run on a Pi).**

| Area | Decision | Why |
|---|---|---|
| Trigger | Push to talk: hold the bar at the bottom for 250 ms to record, let go to send, slide up to cancel. 60 s at most. Without touch, the same with a button or Space held | Nothing listens unless the screen or a key is held, or the owner turns the wake word on (below) |
| Capture | In the screen (the `kiosk` account is in `audio`), with `arecord` at 16 kHz mono S16_LE, started on touch-down so the first word is not clipped, and stopped on release. The first USB card is found in `/proc/asound`; the `mic` setting overrides it | No new dependency; the device is only open while the screen is held |
| Hand-off | New operations `voice.start`, `voice.audio`, `voice.end`, `voice.cancel` and `voice.check`, and a `voice` event (`docs/local-api.md`). Audio goes to the service as it is recorded, about 100 ms at a time | Rule 5. The service is the only holder of credentials, so it makes the call |
| Transcription | OpenRouter's `POST /api/v1/audio/transcriptions`, called by the service itself with a key only it can read. Hermes has no documented endpoint for it, and rule 1 rules out relying on an undocumented one. The transcript goes to Hermes through the same path as a typed message | A small HTTPS call instead of a local model on 2 GB |
| Model | `openai/whisper-large-v3-turbo`, providers in the order Groq, DeepInfra, with fallbacks on; `language: "en"`. Changeable with `lantern stt-model`, kept in `config.json` so no local API client can change where recordings go | Turbo is Whisper Large v3 with a much smaller decoder, made for speed, and strong on English. OpenRouter serves it through Groq (hardware built for low latency), DeepInfra and Prime Intellect. Smaller models such as NVIDIA's Parakeet TDT 0.6B v3 (Prime Intellect, Together) may be quicker still and are worth trying. Not yet measured: OpenRouter's model list gives no latency for these endpoints, and no key was used in development. The service logs the timings of every message, to measure it on the Pi |
| Latency | WAV with silence trimmed from both ends; one kept-alive HTTPS connection, opened as recording starts; the language given; a 15 s limit with a plain message | Most of the wait is the provider's; the rest is kept off the path |
| Security | The key in `openrouter-key`, mode 0600, set with `lantern setup` or `lantern stt-key` (from the terminal or standard input, never an argument). Never sent to a screen, the pairing page or the local API; never logged, nor the audio or the words. Audio in memory only, dropped when the request ends. `data_collection: "deny"`. The OpenRouter address is not a setting | Hermes can reach email; voice must add as little as possible |
| Lock | There is no lock yet. The lock planned in section 1 is a PIN on Settings only, with chat open, and voice only sends chat, so it gets round nothing. **If a lock that closes chat is ever built, `voice.start` must be refused while it is on**, and `settings.set` from the screen must follow the same rule | Voice must never be a way past the lock |

**The wake word (decided and built 24 December 2026; not yet run on a Pi).** Asked for: talking
to the desk like an Alexa, since it has no button and a keyboard is a nuisance to keep beside it.

| Area | Decision | Why |
|---|---|---|
| Trigger | `wake_word` in settings.toml, off by default; "Hey Hermes" is Jack's choice of phrase. Push to talk stays as it was, and records from the same open microphone | An open microphone is the owner's choice, so only the file has it: no screen and nothing Hermes can reach |
| Where | In the screen (`screen/src/wake.rs`), on the desk itself. Audio goes to the service only after the phrase | The room is never sent anywhere |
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
| Playing | The screen (`screen/src/speech.rs`) plays the service's `speech.*` audio with `aplay`, on the `speaker` setting's device. Empty by default, and only the file has it | The service already streamed it; `alsa-utils` is already there. The desk stays silent until its owner says otherwise |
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
- Whether the `platform_hints` entry in `prompts/setup-hermes.md` shapes replies is not yet checked.
- Which OpenRouter model and provider answer fastest from the desk's network: to be measured on
  the Pi with `lantern talk` and the service's log.
- Whether the RILL microphone needs its gain set (`alsamixer`) for speech at arm's length.
