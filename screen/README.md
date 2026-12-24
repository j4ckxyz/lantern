# lantern-screen

Lantern's screen as one native program, for every panel from the 2.8-inch SPI display to the
Touch Display 2. A **prototype**: `docs/native-ui.md` is the design, the reasons and the plan;
`docs/tested.md` says what has run.

It is a client of the service's local API (`docs/local-api.md`), like the web screen: the
service keeps the Hermes connection, the sign-in, voice, settings and the MCP server.

## Running it

```sh
make setup && make fake &          # the stand-in Hermes
LANTERN_HOME=/tmp/lantern-dev LANTERN_PASSWORD=pw .venv/bin/lantern setup http://127.0.0.1:9119 --username ada
make dev &                         # the service, token "dev"
cd screen
cargo run --release -- --url 'ws://127.0.0.1:8765/ws?t=dev' --window 320x240    # the small panel's layout
cargo run --release -- --url 'ws://127.0.0.1:8765/ws?t=dev' --window 640x360    # the Touch Display 2's, at scale 1
```

F8 stands in for the one button. As it comes, a tap moves (between Deny and Allow once on an
approval) and a hold talks or answers the one in focus; what a press, two presses and a hold do
are settings (`button_press`, `button_double`, `button_hold`). With nothing typed, Space and Enter
are the button too, with a tap and a hold of their own, so holding Space talks; Ctrl+, opens the
menu and every setting. `docs/native-ui.md` section 8 lists the
keys. `--help` lists the options, among them `--fb auto` for the panel's framebuffer,
`--headless WxH` for drawing in memory, `--keys-from PATH` for keys from a named pipe, and
`--button-from PATH` for a pipe read as the one button alone (to try a desk with no keyboard), and
`--touch-from PATH` for a pipe read as the touch layer.
`device/README.md` covers a desk.

`make screen-shots` (with `make fake` and `make dev` stopped) runs a scripted conversation at
320x240 and 240x320 in 16-bit colour and at 1280x720 and 720x1280 at scale 2, and writes the
screenshots and the render times and memory in `*-numbers.json`.

## Checks

```sh
make screen-test                   # cargo fmt --check, clippy, cargo test
```

For the Pi: `cargo zigbuild --release --target aarch64-unknown-linux-gnu.2.36 --no-default-features`
(with `pip install ziglang` and `cargo install cargo-zigbuild`); CI does the same.

## Layout

| Path | What it is |
|---|---|
| `src/main.rs` | Arguments, the platform, the threads |
| `src/link.rs` | The WebSocket and HTTP to the service |
| `src/model.rs` | What the events say, and the reading-pace pacer |
| `src/markdown.rs` | Hermes's Markdown into a closed set of blocks, escaped for Slint |
| `src/media.rs` | Pictures: fetch through the service, decode with limits, scale once, dither, cache |
| `src/bind.rs` | The model into the `.slint` properties; the screen's actions into operations |
| `src/menu.rs` | The menu and the settings screen: its rows, a setting's page, what choosing does (from the service's `settings.describe`) |
| `src/fonts.rs` | A family from the fonts folder (`font`), loaded into the font collection while running |
| `src/platform.rs` | Slint's platform: event loop, frame pacing, dirty regions to memory or a framebuffer |
| `src/light.rs`, `src/dither.rs` | The state light as a picture; ordered dither for 16-bit panels |
| `src/button.rs`, `src/sleep.rs`, `src/backlight.rs` | The one button's gestures and rules (Allow once only with a whole hold); dim, off, lock and waking; the backlight |
| `src/keys.rs` | What each key does where: typing, the button (Space or Enter with nothing typed), approvals, the chats sheet, the menu, a picture, shortcuts |
| `src/evdev.rs` | Keyboards and buttons from `/dev/input`, grabbed, in the gb or us layout; found again when they reconnect |
| `src/wake.rs` | The wake word: listens for the phrase on the desk itself with openWakeWord's models (`device/wake-models.sh`), then makes a voice message that ends when the talking does |
| `src/speech.rs` | Replies read aloud through `aplay` (`speaker`): which ones, stopping, and not hearing itself |
| `src/touch.rs` | A resistive touch layer from `/dev/input`: steady presses out of noisy readings, finding the panel, and the four rings that line it up with the picture |
| `src/parts.rs`, `ui/widget-parts.slint` | Custom widgets: the parts Hermes lays one out from, their icons, their sizes and what is dropped when they do not fit |
| `src/pad.rs` | The on-screen keyboard: its keys and pages, and what is being typed on it (a message, an answer, a setting, the address and sign-in) |
| `src/voice.rs` | The microphone: `arecord` while the button is held, sent to the service as `voice.audio` |
| `src/config.rs` | The few `[display]` settings read from `settings.toml` as it starts |
| `device/` | Installing it on a desk beside the text display, switching between them, and trying it against the stand-ins (`device/README.md`) |
| `src/shots.rs`, `shots.sh` | The screenshot tour |
| `ui/*.slint` | The screens: header and panel, chat, approval, lock screen, the menu and a picture seen whole |
| `fonts/` | Inter and JetBrains Mono NL (OFL), built in |

## Licence

Copyright (c) 2026 Lantern contributors.

**This directory is GPL-3.0-only**, unlike the rest of Lantern, which is MIT. It is free software:
you can redistribute it and change it under the terms of the GNU General Public License as
published by the Free Software Foundation, version 3. It comes with no warranty; see
[LICENSE](LICENSE), the licence's full text. Each source file says so in its first line
(`SPDX-License-Identifier: GPL-3.0-only`), and `Cargo.toml` says it too.

Why: the screen is built with [Slint](https://slint.dev), whose free licence for an embedded
device such as the desk is GPLv3 (`docs/native-ui.md`, section 1). The service, the web screen
and the small display stay MIT: this program talks to the service over the local API, a socket,
and nothing outside `screen/` includes or links its code. A `lantern-screen` binary is GPLv3 and
its source is this directory. To keep a change of toolkit cheap, Slint stays at the edge: the
`.slint` files and `bind.rs` and `platform.rs`; the model, the link, the key and button rules,
voice, sleep and the backlight are plain Rust.

The fonts keep their own licence, the SIL Open Font License 1.1, in `fonts/`.
