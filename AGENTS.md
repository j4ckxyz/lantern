# AGENTS.md

How to work on Lantern. `README.md` is the overview for people; `PLAN.md` is the plan and its
milestones; `docs/local-api.md` is the contract between the screen and the service;
`docs/configuration.md` is every setting, for a person or an agent setting a desk up; `docs/widgets.md` is
how to make a widget from a file, and `docs/apps.md` a mini app; `docs/plugins.md` is a proposal for plugins, not built; `docs/cards.md` is a design for cards Hermes lays out in a reply, not built.

## What this is

Lantern is a desk device for your own Hermes Agent: a Raspberry Pi 4 with a 2.8-inch touchscreen that
boots straight into a chat with Hermes. Three parts:

```
lantern-screen (Rust, Slint)  ──ws://127.0.0.1:8765──►  lantern run (Python)  ──Tailscale──►  Hermes
screen/                          bridge.py               the only holder of the sign-in       /api/ws, REST
```

- **`screen/`**: the screen, **the only one there is**. One native program that draws straight into the
  panel's framebuffer. It talks only to the service, never to Hermes or the internet.
  `docs/native-ui.md` is its design. GPL-3.0-only, unlike the rest.
- **`src/lantern/`**: the service. It holds the connection to Hermes and the credentials, and serves
  the protocol in `docs/local-api.md` to the screen (WebSocket) and to the `lantern` command
  (Unix socket).
- **`device/`**: what turns Raspberry Pi OS Lite into the appliance: the installer, the service's
  systemd unit, the touch overlay, the SD-card hardening and the bundle build.

Earlier versions had a web screen (`ui/`, Preact in Chromium) and a text display in Python
(`src/lantern/display/`). Both were removed on 24 December 2026. Anything new for the screen, a widget
type included, is drawn in `screen/` and nowhere else.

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
| `src/lantern/widgets.py` | Home-screen widgets as checked JSON, Hermes's and the owner's (`widgets/*.json`, `docs/widgets.md`), fetching the ones that get their own data, and the numbers kept by day |
| `src/lantern/parts.py` | The parts of a `custom` widget, which Hermes lays out itself: the fields each takes, its limits, the values it may name (`DESK_VALUES` is all it may say about this computer) and the help Hermes reads. Drawn by `screen/src/parts.rs`; a test keeps the icons in step |
| `src/lantern/apps.py` | Mini apps, the owner's (`apps/*.json`, `docs/apps.md`): data, never programs. The open one kept up to date, and what its buttons and sliders do, checked here. The screen only says which control was worked; Hermes never hears of them |
| `src/lantern/homeassistant.py` | The owner's Home Assistant for mini apps: its address and token (`home-assistant.json`, 0600), one state read, one service called, never for a lock or an alarm (`refusal` checks the service, what it is for and its data) |
| `src/lantern/music.py` | What is playing on Spotify, for the home screen: `lantern spotify`'s sign-in (`spotify.json`, 0600, one read-only permission) and asking Spotify, only while the home screen shows |
| `src/lantern/theme.py` | Looks (the desk's own, and files in `/etc/lantern/themes/`) and the colours Hermes may choose over them, all checked for contrast and for black edges |
| `src/lantern/links.py` | Link previews and remote pictures, fetched with strict limits |
| `src/lantern/stt.py` | Voice messages to text through OpenRouter: silence trimmed, WAV, one kept-alive HTTPS connection. Only the service calls it, with the key in `openrouter-key` (0600); nothing here logs the key, the audio or the words |
| `src/lantern/bridge.py` | HTTP and WebSocket on 127.0.0.1 for the screen, token-gated |
| `src/lantern/service.py` | `lantern run`: the connection loop, clients, operations, settings, reading aloud |
| `src/lantern/fakehermes.py` | A stand-in Hermes for tests and development (needs `aiohttp`, in the dev extra) |
| `src/lantern/net.py` | Finds a Tailscale name when the machine does not use Tailscale's DNS |
| `src/lantern/talk.py`, `mic.py`, `link.py` | `lantern talk`: finding the USB microphone, recording with `arecord`, and a small client of the local API |
| `src/lantern/keypad.py` | `sudo lantern keypad`: gives a USB pad with three keys and a knob (1189:8890) keys of its own. `screen/src/evdev.rs` reads it, and `keypad*` in settings.toml says what its keys do |
| `src/lantern/fontstore.py` | Typefaces Hermes may add: Google Fonts families, checked |
| `screen/` | The screen, in Rust with Slint. It begins on the home screen (`home.rs`: widgets, then apps), and Hermes is one of its apps. The protocol calls that view `lock`, its older name. `screen/README.md` lists its parts; `make screen-test` checks it and `make screen-shots` runs its screenshot tour; `screen/device/` is its installer, unit and helpers |
| `device/` | `install.sh`, `build-bundle.sh`, `touch.sh` and `overlays/` (the touch layer), `console.sh` (keeps the text console off the panel), `systemd/`, `system/` |
| `tests/` | The Python suite, against the fake Hermes and a pretend screen on the bridge |

## Running it

```sh
make setup                   # .venv with the dev extra
make fake &                  # a stand-in Hermes on 127.0.0.1:9119 (user ada, password pw)
LANTERN_HOME=/tmp/lantern-dev .venv/bin/lantern setup http://127.0.0.1:9119 --username ada
make dev &                   # the service, token "dev"
cd screen && cargo run --release -- --url 'ws://127.0.0.1:8765/ws?t=dev' --window 320x240
```

## Tests

```sh
make test                    # pyflakes, the em dash check, pytest (about 75 s)
make screen-test             # cargo fmt, clippy and the screen's tests
make screen-shots            # its screenshot tour: 320x240 and 240x320, and 1280x720 and 720x1280 at scale 2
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
   addresses. The one exception is `homeassistant.py`: the address its owner typed over SSH, with no
   redirects, and never one from a file or from Hermes.
3. **Agent output is untrusted.** The screen turns Markdown into a closed set of blocks and
   shows HTML as text; nothing opens or runs.
4. **Approvals from the desk are "once" or "deny"**, enforced in the service, not only the screen.
5. **The protocol is a contract.** Change `docs/local-api.md` first, then the service and the
   screen together.
6. **Never post to someone's real main chat in a test.** Live tests use a throwaway side chat and
   delete it with `session.delete`.
7. **British English, and no em dashes**, in the screen's words, docs and messages a person reads
   (`make copy-check`).
8. **Keep it light.** The device has 2 GB. A new dependency on the device needs a reason in
   `PLAN.md`. Python 3.11 is the floor.

## Before you hand back work

1. `make test` passes, and `make screen-test` if you touched `screen/`.
2. If you touched the screen, look at its screenshots (`make screen-shots`) at 320x240, the desk's
   panel, and at the other sizes, in both themes.
3. If you touched `device/`, ShellCheck is clean, and you said plainly what has not been run on a
   Pi.
4. `docs/tested.md` says what is true now. Do not mark something as working that you did not run.
