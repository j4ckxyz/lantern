# Lantern

**A desk device for your own Hermes Agent.** A Raspberry Pi 4 with a small touchscreen that boots
straight into a conversation with your self-hosted
[Hermes](https://github.com/NousResearch/hermes-agent). No desktop, no browser, nothing to open: power
it on and Hermes is there.

Lantern was called Hermlet up to version 0.1, a small SDK and app for personal devices. That
version is still in the history.

![The screen at 320x240: Hermes working, a reply, an approval, holding to allow, pictures, the home screen and the light theme](docs/images/native/320x240.png)

<p align="center"><sub>Drawn at the 2.8-inch panel's real size and 16-bit colour, by the screen's own screenshot tour.</sub></p>

## What it does

| | |
|---|---|
| **A face for the desk** | The bar along the top shows who you are talking to and the time, and while Hermes works, what it is doing, tool by tool. A soft light behind the picture shows Hermes's state: calm when idle, breathing while it works, amber when it needs you |
| **Simple by default** | Just talk to your agent: the desk is one conversation, the same main chat your phone and computer show, so you can carry on where you left off. `lantern bot` chooses another of Hermes's bots |
| **A fresh start after a break** | After 4 quiet hours the desk shows a new chat, so each morning, afternoon and evening starts clean and Hermes is not handed the whole day with every message. Your first message starts it; the earlier chat is a tap or a key away, and every earlier one is in **Earlier chats** (`Ctrl+O`). The setting `new_chat_after_s` changes the wait, or turns it off |
| **Replies as they are written** | A soft animation while Hermes thinks (its reasoning stays out of the way), then the reply streams at a steady reading pace, with Markdown, tables and code |
| **Short answers on a small screen** | Messages typed or spoken on the desk ask Hermes for a short answer with the key point first, still complete, in a number of words that fits the screen. **Longer answer** (`Ctrl+L`) asks for the full version. Your phone and computer get their usual answers: only the desk's own messages carry the request |
| **Talk to it** | Hold the bar at the bottom of the screen, a button or Space, say something and let go. Or turn on a wake word, "Hey Hermes", recognised on the desk itself |
| **Hermes's commands** | Type a slash command, such as `/usage`, `/title` or one of your skills |
| **Pictures** | Whatever pictures the agent sends appear in the chat; tap one to see it whole |
| **Read aloud** | Answers to what you ask at the desk can be spoken on a Bluetooth speaker, through Hermes's own text-to-speech |
| **Asks before risky things** | When Hermes wants approval for a command, the desk shows exactly what will run. From the desk you can allow it once or deny it, nothing broader |
| **Touch, a keyboard or one button** | Everything works by touch alone or with a keyboard, setting up included; with no keyboard, a tap opens one on the screen. One button does everything but typing, and so does a USB keypad with a knob (`sudo lantern keypad`) |
| **A home screen Hermes fills in** | After a while the desk shows a large clock and widgets: the weather, the desk's own load, the time somewhere else, your inbox, anything. The desk is one of Hermes's MCP servers as soon as you sign in, so you just ask Hermes for them; it can design new ones itself, and widgets can fetch their own data, or Hermes keeps them up to date. Hermes can also change the desk's colours, lock it, open chats and change its settings for you, and put them back |
| **A home screen, and mini apps** | The desk begins on your widgets; swipe along, or turn the knob, for your apps. Hermes is one, Settings is another, and you can write your own as one short JSON file: a counter, a page of quick questions for Hermes, a bedside light through Home Assistant with the knob for its brightness. No programming, and nothing runs on the desk: [docs/apps.md](docs/apps.md) |
| **Widgets of your own** | A short JSON file puts a number from the web on the home screen, such as your Bluesky followers, with how it changes day by day. No Hermes and no programming needed: [docs/widgets.md](docs/widgets.md). Show widgets as small cards, or one at a time to swipe between |
| **Set up in a minute** | Type your Hermes address and sign-in on the desk (a bare name is enough), over SSH, or from your phone with `lantern pair` |
| **Built like an appliance** | A quiet boot and no console. Logs and swap stay in RAM to spare the SD card. It reconnects by itself and says plainly why when it cannot |

## How it works

```
 the desk (Raspberry Pi 4)                                    your Hermes (VPS, home server)
┌────────────────────────────────────────────────────┐        ┌──────────────────────────┐
│ lantern-screen: draws the panel, holds no secrets  │        │ hermes dashboard         │
│        │                                           │        │  /api/ws    chat, events │
│        │ 127.0.0.1 only, per-boot token            │Tailscale│  /api/sessions  history │
│ lantern run: the one connection to Hermes          │◄──────►│  /api/audio  speech      │
│   sign-in, history, media, link previews, speech   │        │                          │
└────────────────────────────────────────────────────┘        └──────────────────────────┘
```

- **It speaks the API Hermes's own apps use.** Nothing is installed on Hermes: no plugin, no
  restart, no new port.
- **One small service holds the connection and the sign-in.** The screen talks only to it, over
  127.0.0.1, and never sees a credential. `docs/local-api.md` is the contract between them.
- **Every setting is in one plain file**, `/etc/lantern/settings.toml`, that you or a coding agent
  can edit (or change with `lantern config`); the desk follows within seconds. Its colours are a
  look you can write as a file too (`/etc/lantern/themes/`), and its typeface one you drop in.
  [docs/configuration.md](docs/configuration.md) is the reference, written for an agent to follow.
- **Agent output is treated as untrusted.** Markdown is parsed into a fixed set of blocks, and nothing
  opens or runs. Remote pictures refuse private and tailnet addresses.

## Set it up

You need a Hermes you already run (0.12 or later; 0.20.3 or later for everything), and a way for
the desk to reach it:
[Tailscale](https://tailscale.com) (recommended: the easiest, and encrypted), your home network,
or your own https address behind a reverse proxy. You also need:

- a Raspberry Pi 4 (2 GB is plenty), a 2.8-inch ILI9341 SPI panel with touch, wired to the Pi's
  pins ([docs/small-display.md](docs/small-display.md) has the wiring, with no soldering needed), and
  a microSD card;
- optionally a USB microphone to talk to it, a keyboard, and a Bluetooth speaker.

1. **Get Hermes ready** (once). Paste [prompts/setup-hermes.md](prompts/setup-hermes.md) into a chat
   with your Hermes. It checks the dashboard has a username and password, and that it is reachable
   on your tailnet. It also adds a short note so replies suit a small screen.
2. **Flash the card** with Raspberry Pi OS Lite (64-bit) using Raspberry Pi Imager. Set your Wi-Fi,
   a user and your SSH key there.
3. **Install.** On the Pi, fetch the installer from the newest release and run it with the panel's
   driver lines. It downloads that release and checks it against its published checksum:

   ```sh
   curl -fsSLO https://github.com/j4ckxyz/lantern/releases/latest/download/install.sh
   sudo bash install.sh --latest \
       --overlay dtparam=spi=on \
       --overlay dtoverlay=fbtft,spi0-0,ili9341,bgr,reset_pin=24,dc_pin=25,led_pin=18,rotate=270 \
       --overlay dtoverlay=lantern-touch
   sudo tailscale up --ssh
   sudo reboot
   ```

   Those lines are for the wiring in [docs/small-display.md](docs/small-display.md), which also has the
   other ways to wire touch, and a button instead. If the picture is upside down for the way your
   desk stands, use `rotate=90`.

   A coding agent can do this for you with [prompts/setup-device.md](prompts/setup-device.md).
4. **On the screen**, tap **Set up**, type your Hermes address and sign in. A bare name is enough: the
   desk works out `https://` or `http://...:9119` itself and tells you what it found. That's all.

For Hermes to fill in the home screen it has to reach the desk (port 8771): over Tailscale, or on
your home network. There it can do what you could on the desk's keyboard: widgets, colours,
notices, locking the screen, a new chat or an earlier one, and settings such as text size, theme
and sleep, and putting them back. It cannot open your apps, answer an approval, change the lock's
timing or its own reach, or read anything from the desk, unless you let it see a picture of the
screen (`hermes_screenshots`, off unless you turn it on in the file, and never of the home
screen or your apps). [What Hermes may change](docs/configuration.md#what-hermes-may-change) has the full
list. Turn it off in the menu and the desk takes itself out of Hermes.

Without Tailscale, install with `--no-tailscale`. The desk warns you if an address would send
your password across the internet unencrypted.

To build a bundle yourself: `make bundle` (needs Python 3.11+, and Rust with cargo-zigbuild), then copy it over
and install it with `--bundle lantern-<version>-arm64.tar.zst` instead of `--latest`.

### Updating

```sh
lantern update --check     # what is installed, and what is newer
sudo lantern update        # the newest release; or: sudo lantern update --release v0.3.0
```

The new version is checked, installed beside the running one and started; if it or its screen does not start
within a minute, the desk goes back to the version it had and says so. Your settings, looks and
fonts (`/etc/lantern`) and your sign-in (`/var/lib/lantern`) are never touched by an update.
Releases are made by GitHub Actions from a version tag (`git tag v0.3.0 && git push origin
v0.3.0`, matching `pyproject.toml`); [PLAN.md](PLAN.md#6-updates) has the details.

## Developing on a Mac (or any computer)

```sh
make setup           # Python venv with the dev tools
make fake &          # a stand-in Hermes on 127.0.0.1:9119 (user ada, password pw)
LANTERN_HOME=/tmp/lantern-dev .venv/bin/lantern setup http://127.0.0.1:9119 --username ada
make dev &           # the service, in development mode
cd screen && cargo run --release -- --url 'ws://127.0.0.1:8765/ws?t=dev' --window 320x240
```

The stand-in Hermes answers with scripted replies on certain words: `slow`, `media`, `links`,
`voice`, `approve`, `ask`, `error` and `long`. Each one shows a different state. Point the service
at your real Hermes instead with `lantern setup https://...`.

`make test` runs the checks that need no hardware. [AGENTS.md](AGENTS.md) is the guide to the code,
and [PLAN.md](PLAN.md) the plan and its milestones.

## Status

Version 0.3, in development. It runs on one desk: a Raspberry Pi 4 with the 2.8-inch panel. The
connection, history, streaming, speech and compaction have been checked against a real Hermes 0.22.5,
and the rest against a stand-in. [docs/tested.md](docs/tested.md) records exactly what has been run,
and where.

Before you rely on it: Hermes has no device-sized credential, so the desk holds a full dashboard
session. If you choose to, it also holds the password, so it can sign in again by itself. Treat
the SD card like a signed-in laptop. If it is lost, change your Hermes dashboard password, which
signs every device out.

## Credits

[Hermes Agent](https://github.com/NousResearch/hermes-agent) by Nous Research is the agent all of
this talks to. This is an unofficial community project, not affiliated with or endorsed by Nous
Research. The screen is built with [Slint](https://slint.dev).

## Licence

MIT; see [LICENSE](LICENSE) and [NOTICE](NOTICE), with one exception. `screen/`, the desk's
screen, is **GPL-3.0-only** ([screen/LICENSE](screen/LICENSE)), because
it is built with [Slint](https://slint.dev) under Slint's GPLv3 licence. Everything else, the
service among it, is MIT: the screen is a
separate program that talks to the service over the local API, and nothing outside `screen/`
includes or links its code.
