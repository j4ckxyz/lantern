# AGENTS.md

How to work on Lantern. `README.md` is the overview for people; `PLAN.md` is the plan and its
milestones; `docs/local-api.md` is the contract between the screen and the service;
`docs/configuration.md` is every setting, for a person or an agent setting a desk up; `docs/plugins.md` is a proposal for plugins, not built; `docs/cards.md` is a design for cards Hermes lays out in a reply, not built.

## What this is

Lantern is a desk device for your own Hermes Agent: a Raspberry Pi 4 behind a 5-inch touchscreen,
turned landscape, that boots straight into a chat with Hermes. Three parts:

```
Chromium (kiosk, cage)  ──ws://127.0.0.1:8765──►  lantern run (Python)  ──Tailscale──►  Hermes
ui/: Preact, TypeScript          bridge.py           the only holder of the sign-in       /api/ws, REST
```

- **`ui/`**: the screen. A web app, built with Vite, shown full-screen by Chromium under cage. It
  talks only to the service, never to Hermes or the internet.
- **`src/lantern/`**: the service. It holds the connection to Hermes and the credentials, and serves
  the protocol in `docs/local-api.md` to the screen (WebSocket) and to the `lantern` command
  (Unix socket).
- **`device/`**: what turns Raspberry Pi OS Lite into the appliance. It covers the installer, the
  systemd units, the kiosk launcher, the boot splash, the SD-card hardening and the bundle build.

The desk can also run on a small SPI panel instead (`install.sh --small-display`): then
`lantern display` (`src/lantern/display/`) takes Chromium's place, as one more client of the same
protocol, drawing text straight into the framebuffer. `docs/small-display.md` covers the
hardware.

## Layout

| Path | What it is |
|---|---|
| `src/lantern/dashboard.py` | **The only file that speaks Hermes's dashboard API**. It covers the WebSocket (mode detection, refused-key retry, heartbeat), the per-mode request shapes, history, speech |
| `src/lantern/config.py` | Where things are kept; every setting (`SETTINGS_INFO`), how each is checked, and `settings.toml`: written with comments, edited line by line, read again when it changes. `docs/configuration.md` is the reference, and a test keeps it in step; its layout number (`SCHEMA`) and the `MIGRATIONS` that move an older file across |
| `src/lantern/looks/` | The looks that ship, as files; `/etc/lantern/themes/` goes over them |
| `src/lantern/auth.py` | Native sign-in (PKCE, bearer tokens), refresh, the saved password, a tiny HTTP client |
| `src/lantern/conversation.py` | Profiles, main chats, the open chat, turn assembly from Hermes's events, prompts |
| `src/lantern/media.py` | `MEDIA:` tags (Hermes's own rules), media ids, fetching and caching the bytes |
| `src/lantern/address.py` | What someone types as their Hermes address: typos repaired, the likely URLs ranked (Tailscale, home network, https proxy) |
| `src/lantern/pairing.py` | Setting the desk up from a phone: a one-time page on the local network with a QR code and a short code |
| `src/lantern/mcp.py` | The desk as an MCP server for Hermes (Streamable HTTP, tools only, bearer token). `look_at_screen` answers with a picture, and only when settings.toml allows it |
| `src/lantern/deskhost.py` | Adding the desk to Hermes's MCP servers as soon as it is signed in, and what the tools do |
| `src/lantern/widgets.py` | Lock-screen widgets as checked JSON, and fetching the ones that get their own data |
| `src/lantern/parts.py` | The parts of a `custom` widget, which Hermes lays out itself: the fields each takes, its limits, the values it may name (`DESK_VALUES` is all it may say about this computer) and the help Hermes reads. Drawn by `screen/src/parts.rs`; a test keeps the icons in step |
| `src/lantern/music.py` | What is playing on Spotify, for the lock screen: `lantern spotify`'s sign-in (`spotify.json`, 0600, one read-only permission) and asking Spotify, only while the lock screen shows |
| `src/lantern/theme.py` | Looks (the desk's own, and files in `/etc/lantern/themes/`) and the colours Hermes may choose over them, all checked for contrast and for black edges |
| `src/lantern/links.py` | Link previews and remote pictures, fetched with strict limits |
| `src/lantern/stt.py` | Voice messages to text through OpenRouter: silence trimmed, WAV, one kept-alive HTTPS connection. Only the service calls it, with the key in `openrouter-key` (0600); nothing here logs the key, the audio or the words |
| `src/lantern/bridge.py` | HTTP and WebSocket on 127.0.0.1 for the screen, token-gated |
| `src/lantern/service.py` | `lantern run`: the connection loop, clients, operations, settings, reading aloud |
| `src/lantern/fakehermes.py` | A stand-in Hermes for tests and development (needs `aiohttp`, in the dev extra) |
| `src/lantern/net.py` | Finds a Tailscale name when the machine does not use Tailscale's DNS |
| `ui/src/components/Palette.tsx` | Hermes's slash commands in the message box |
| `ui/src/input.ts` | Touch, mouse or keyboard: hover states for a mouse, and a pointer that hides itself |
| `ui/` | The screen; `ui/README.md` says how to run it, its mock, and its screenshot tests. Landscape puts a panel (`Presence.tsx`) beside the chat; portrait has a top bar. The dark theme is true black so it meets the display's black glass; `styles/aura.css` is the state light behind the panel |
| `src/lantern/display/` | `lantern display`, the small display. `app.py` runs the loop and turns touches into actions (pages, approval buttons, voice capture, calibration), and answers when Hermes asks to see the screen; `link.py` is its connection to the service (WebSocket or Unix socket); `model.py` keeps what the events say; `painter.py` lays out and draws each screen (the top bar, cards and bubbles, the dock, approval buttons, the voice screens, motion only while something moves); `touch.py` reads the touch panel from `/dev/input`, calibrates it and says what a touch means; `keys.py` does the same for a keyboard, a mouse or a button on the header, for a panel without touch; `mic.py` finds the USB microphone and records with `arecord`; `talk.py` is `lantern talk`; `text.py` turns Markdown into lines for a character grid; `canvas.py` packs pixels, draws rounded rectangles and discs, turns the picture and writes PNGs; `icons.py` has its small pixel pictures; `fonts.py` reads PSF fonts; `outputs.py` writes to a framebuffer or a picture; `demo.py` has sample scenes. Pure Python, standard library only |
| `src/lantern/fonts/` | Terminus PSF fonts for the small display, unchanged copies (OFL; `LICENSE.txt`) |
| `screen/` | **A prototype**: one native screen for every panel, in Rust with Slint (`docs/native-ui.md`), as one more client of the local API. `screen/README.md` lists its parts; `make screen-test` checks it and `make screen-shots` runs its screenshot tour; `screen/device/` puts it on a desk beside the text display. GPL-3.0-only, unlike the rest |
| `device/` | `install.sh`, `build-bundle.sh`, `kiosk.sh`, `console.sh` (keeps the text console off a small panel), `systemd/`, `plymouth/`, `system/` |
| `tests/` | The Python suite, against the fake Hermes and a pretend screen on the bridge |

## Running it

```sh
make setup                   # .venv with the dev extra, and the UI's packages
make fake &                  # a stand-in Hermes on 127.0.0.1:9119 (user ada, password pw)
LANTERN_HOME=/tmp/lantern-dev .venv/bin/lantern setup http://127.0.0.1:9119 --username ada
make dev &                   # the service, token "dev"
cd ui && npm run dev         # open the Vite address at 640x360, device scale factor 2
```

`ui/` also has its own mock of the service (`npm run mock`), for UI work without Python.

## Tests

```sh
make test                    # pyflakes, the em dash check, pytest (35 to 55 s), Vitest
cd ui && npm run e2e         # Playwright screenshots and flows: 640x360 and 360x640 at scale 2; 320x240 and 240x320 at scale 1
```

Unix socket paths are limited to about 100 characters, so tests that start the service use the
`short_tmp` fixture, not `tmp_path`. A test that hangs is usually an event that never arrived; run
it with `-o faulthandler_timeout=20`.

## Rules

1. **Only `dashboard.py` speaks Hermes's protocol.** Read the method's contract in the Hermes source
   (`tui_gateway/contracts/`) before using one, send only declared keys, and keep `fakehermes.py`
   in the same shape. Plain and session-authority sockets take different shapes; see the module
   docstring.
2. **The screen never holds a credential** and never reaches the network except through the
   service. Every remote fetch goes through `links.py`, which refuses private and tailnet
   addresses.
3. **Agent output is untrusted.** The UI renders Markdown with raw HTML off and sanitises the
   result; nothing navigates away from the page.
4. **Approvals from the desk are "once" or "deny"**, enforced in the service, not only the UI.
5. **The protocol is a contract.** Change `docs/local-api.md` first, then the service and the UI
   (and the UI's mock) together.
6. **Never post to someone's real main chat in a test.** Live tests use a throwaway side chat and
   delete it with `session.delete`.
7. **British English, and no em dashes**, in UI copy, docs and messages a person reads
   (`make copy-check`).
8. **Keep it light.** The device has 2 GB. A new dependency on the device needs a reason in
   `PLAN.md`. Python 3.11 is the floor.

## Before you hand back work

1. `make test` passes, and `cd ui && npm run build && npm run e2e` pass.
2. If you touched the UI, look at the screenshots in both themes and at comfortable and large text,
   in landscape (the desk's normal way round) and portrait, and at 320x240 and 240x320 at scale 1
   (the web screen's small layout, `styles/mini.css`). If you touched the small display,
   look at its screens: `lantern display --demo <scene> --png x.png --size 320x240` (and
   240x320, and `--theme light`), or `make display-shots`. The tests fail if any text is cut off
   at any size, theme or text size (`Painter.overflow`).
3. If you touched `device/`, ShellCheck is clean, and you said plainly what has not been run on a
   Pi.
4. `docs/tested.md` says what is true now. Do not mark something as working that you did not run.
