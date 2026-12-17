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

F8 stands in for the one button: tap to move between Deny and Allow once on an approval, hold
to answer the one in focus. `--help` lists the options, among them `--fb /dev/fb1` for a Linux
framebuffer and `--headless WxH` for drawing in memory.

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
| `src/platform.rs` | Slint's platform: event loop, frame pacing, dirty regions to memory or a framebuffer |
| `src/light.rs`, `src/dither.rs` | The state light as a picture; ordered dither for 16-bit panels |
| `src/button.rs`, `src/sleep.rs`, `src/backlight.rs` | The one button's rules; dim, off, lock and waking; the backlight |
| `src/shots.rs`, `shots.sh` | The screenshot tour |
| `ui/*.slint` | The screens: header and panel, chat, approval, lock screen |
| `fonts/` | Inter and JetBrains Mono NL (OFL), built in |

## Licence

This directory is GPL-3.0-only, because Slint is used under its GPLv3 licence (the rest of
Lantern stays MIT; see docs/native-ui.md, section 1). The fonts keep their own licence, the SIL
Open Font License, in `fonts/`.
