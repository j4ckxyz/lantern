# Lantern

**A desk device for your own Hermes Agent.** A Raspberry Pi 4 behind a 5-inch touchscreen, turned
landscape, that boots straight into a conversation with your self-hosted
[Hermes](https://github.com/NousResearch/hermes-agent). No desktop, no browser chrome, nothing to
open: power it on and Hermes is there.

Lantern was called Hermlet up to version 0.1, a small SDK and app for personal devices. That
version is still in the history.

<p align="center">
  <img src="docs/images/chat-dark.png" width="400" alt="The desk at rest: a panel on the left with Hermes's avatar, the time and date, and New chat; the conversation fills the rest">
  <img src="docs/images/working-dark.png" width="400" alt="While Hermes works: the panel's avatar has a turning ring, and it lists what Hermes is doing, tool by tool, while the reply is written beside it">
</p>

<p align="center"><sub>Drawn at the panel's real resolution (1280x720) from the UI's screenshot tests.</sub></p>

## What it does

| | |
|---|---|
| **A face for the desk** | Beside the conversation, a panel shows who you are talking to and the time. While Hermes works it lists what it is doing, tool by tool. The screen is true black, so it melts into the display's black glass, and a soft light behind the panel shows Hermes's state: calm when idle, breathing while it works, amber when it needs you |
| **Simple by default** | Just talk to your agent: the desk is one conversation, the same main chat your phone and computer show, so you can carry on where you left off. Profiles, side chats and compaction are one switch away in Settings |
| **A fresh start after a break** | After 4 quiet hours the desk shows a new chat, so each morning, afternoon and evening starts clean and Hermes is not handed the whole day with every message. Your first message starts it; the earlier chat is a tap or a key away, and every earlier one is in **Earlier chats** (`Ctrl+O`). The setting `new_chat_after_s` changes the wait, or turns it off |
| **Replies as they are written** | A soft animation while Hermes thinks (its reasoning stays out of the way), then the reply streams at a steady reading pace, with Markdown, tables and highlighted code |
| **Short answers on a small screen** | Messages typed or spoken on the desk ask Hermes for a short answer with the key point first, still complete; on the small display, in a number of words that fits its screen. Hold Send (or press `Ctrl+Enter`) for a full answer, or ask for the longer version of any reply afterwards. Your phone and computer get their usual answers: only the desk's own messages carry the request |
| **Hold a message for more** | Hold any message, or right-click it with a mouse: react with an emoji (sent back to Hermes), ask for a longer answer, reply with a quote, edit and send yours again, read it aloud or copy it |
| **Hermes's commands** | Type `/` for the commands Hermes's other apps offer, such as `/usage`, `/title`, `/personality` and your skills, with a list that narrows as you type |
| **Pictures, audio and files** | Whatever the agent sends appears inline. Pictures open full screen, and audio has a player. Files get a QR code, so your phone can download them |
| **Links you can take with you** | Links become cards with the page's title and icon. Tap one for a large QR code to scan with your phone |
| **Read aloud** | Any reply can be spoken through Hermes's own text-to-speech, or every reply by choice |
| **Asks before risky things** | When Hermes wants approval for a command, the desk shows exactly what will run. From the desk you can allow it once or deny it, nothing broader |
| **Keyboard, mouse or touch** | Type anywhere to talk to Hermes. Every action has a shortcut (press `?` for the list), a mouse gets hover states, and the pointer hides itself when you are not using it |
| **A lock screen Hermes fills in** | After a while the desk shows a large clock and widgets: the weather, the time somewhere else, your inbox, anything. The desk is one of Hermes's MCP servers as soon as you sign in, so you just ask Hermes for them; it can design new ones itself, and widgets can fetch their own data, or Hermes keeps them up to date. Hermes can also change the desk's colours, lock it, open chats and change its settings for you, and put them back |
| **Set up from your phone** | Scan a QR code on the desk and type your Hermes address and sign-in on your phone, the way you would sign in a games console. Or type them on the desk: a bare name is enough |
| **Built like an appliance** | A quiet boot splash and no console. Logs and swap stay in RAM to spare the SD card. It reconnects by itself and says plainly why when it cannot |

<p align="center">
  <img src="docs/images/approval-dark.png" width="264" alt="An approval card showing the command and the Deny and Allow once buttons, in place of the message box">
  <img src="docs/images/media-dark.png" width="264" alt="A reply with an audio player and a file card">
  <img src="docs/images/qr-light.png" width="264" alt="The light theme: a QR code for a link, beside its title and address">
</p>

## How it works

```
 the desk (Raspberry Pi 4)                                    your Hermes (VPS, home server)
┌────────────────────────────────────────────────────┐        ┌──────────────────────────┐
│ Chromium in a kiosk (cage), no desktop             │        │ hermes dashboard         │
│   the screen: a small web app, holds no secrets    │        │  /api/ws    chat, events │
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
- **Agent output is treated as untrusted.** Markdown is sanitised, and nothing navigates away from
  the chat. Link previews refuse private and tailnet addresses.

## Set it up

You need a Hermes you already run (0.12 or later; 0.20.3 or later for everything), and a way for
the desk to reach it:
[Tailscale](https://tailscale.com) (recommended: the easiest, and encrypted), your home network,
or your own https address behind a reverse proxy. You also need:

- a Raspberry Pi 4 (2 GB is plenty) with the Raspberry Pi Touch Display 2 (5"), or a small SPI
  panel (see [below](#on-a-small-display)), and a microSD card;
- optionally a Bluetooth keyboard and a speaker.

1. **Get Hermes ready** (once). Paste [prompts/setup-hermes.md](prompts/setup-hermes.md) into a chat
   with your Hermes. It checks the dashboard has a username and password, and that it is reachable
   on your tailnet. It also adds a short note so replies suit a small screen.
2. **Flash the card** with Raspberry Pi OS Lite (64-bit) using Raspberry Pi Imager. Set your Wi-Fi,
   a user and your SSH key there.
3. **Install.** On the Pi, fetch the installer from the newest release and run it. It downloads
   that release and checks it against its published checksum:

   ```sh
   curl -fsSLO https://github.com/j4ckxyz/lantern/releases/latest/download/install.sh
   sudo bash install.sh --latest
   sudo tailscale up --ssh
   sudo reboot
   ```

   The screen is turned to landscape. If the picture comes up upside down for the way your
   display stands, run the installer again with `--rotate 270`; `--rotate 0` keeps it portrait.

   A coding agent can do this for you with [prompts/setup-device.md](prompts/setup-device.md).
4. **On the screen**, type your Hermes address and sign in. A bare name is enough: the desk works
   out `https://` or `http://...:9119` itself and tells you what it found. Or tap
   **Use your phone instead**, scan the QR code and type the details on your phone. That's all.

For Hermes to fill in the lock screen it has to reach the desk (port 8771): over Tailscale, or on
your home network. There it can do what you could on the desk's keyboard: widgets, colours,
notices, locking the screen, a new chat or an earlier one, and settings such as text size, theme
and sleep, and putting them back. It cannot unlock the desk, answer an approval, change the lock's
timing or its own reach, or read anything from the desk, unless you let it see a picture of the
screen (`hermes_screenshots`, off unless you turn it on in the file, and never of the lock
screen). [What Hermes may change](docs/configuration.md#what-hermes-may-change) has the full
list. Turn it off in Settings and the desk takes itself out of Hermes.

Without Tailscale, install with `--no-tailscale`. The desk warns you if an address would send
your password across the internet unencrypted.

To build a bundle yourself: `make bundle` (needs Node 20+ and Python 3.11+), then copy it over
and install it with `--bundle lantern-<version>-arm64.tar.zst` instead of `--latest`.

### Updating

```sh
lantern update --check     # what is installed, and what is newer
sudo lantern update        # the newest release; or: sudo lantern update --release v0.3.0
```

The new version is checked, installed beside the running one and started; if it does not start
within a minute, the desk goes back to the version it had and says so. Your settings, looks and
fonts (`/etc/lantern`) and your sign-in (`/var/lib/lantern`) are never touched by an update.
Releases are made by GitHub Actions from a version tag (`git tag v0.3.0 && git push origin
v0.3.0`, matching `pyproject.toml`); [PLAN.md](PLAN.md#6-updates) has the details.

### On a small display

![The small display: a reply being written while Hermes searches the web](docs/images/small-display/working.png)

Lantern also runs on a small panel wired to the Pi's pins, such as a 2.8-inch ILI9341 module
with a resistive touch layer (320x240). There is no browser: the conversation is drawn straight
onto the panel like a small app, your message in a bubble and the reply on a card, with a dock
that says what a touch does. Tap to turn pages and to answer approvals, and with a USB
microphone and an OpenRouter key, hold the screen to talk: what you say is sent to Hermes as
your message. Touch is optional: one push button on the Pi's header, a USB keyboard or a mouse
does the same, with no soldering. `lantern chat` over SSH works too.

```sh
curl -fsSLO https://github.com/j4ckxyz/lantern/releases/latest/download/install.sh
sudo bash install.sh --latest --small-display \
    --overlay dtparam=spi=on \
    --overlay dtoverlay=fbtft,spi0-0,ili9341,bgr,reset_pin=24,dc_pin=25,led_pin=18,rotate=270 \
    --overlay dtoverlay=ads7846,cs=1,penirq=17,penirq_pull=2,xohms=80,pmax=255
```

Those lines are for the wiring in [docs/small-display.md](docs/small-display.md), which also has
the three short solder links touch needs on that board, the button or keys to use instead,
calibrating the touch layer, voice messages and what to check. None of it has run on a Pi yet.

## Developing on a Mac (or any computer)

```sh
make setup           # Python venv with the dev tools, and the UI's packages
make fake &          # a stand-in Hermes on 127.0.0.1:9119 (user ada, password pw)
LANTERN_HOME=/tmp/lantern-dev .venv/bin/lantern setup http://127.0.0.1:9119 --username ada
make dev &           # the service, in development mode
cd ui && npm run dev # then open the address it prints at 640x360, device scale factor 2
```

The stand-in Hermes answers with scripted replies on certain words: `slow`, `media`, `links`,
`voice`, `approve`, `ask`, `error` and `long`. Each one shows a different state. Point the service
at your real Hermes instead with `lantern setup https://...`.

`make test` runs the checks that need no hardware. [AGENTS.md](AGENTS.md) is the guide to the code,
and [PLAN.md](PLAN.md) the plan and its milestones.

## Status

Version 0.2, in development. The service and the screen are built, and both are tested against a
stand-in Hermes. The connection, history, streaming, speech and compaction have been checked against
a real Hermes 0.22.5. **Nothing has run on the Raspberry Pi or the Touch Display 2 yet.** That
includes the installer, the kiosk, the splash, touch, memory and boot time. The small display is
tested on a development machine against a pretend framebuffer, and has not run on a Pi or its
panel either.
[docs/tested.md](docs/tested.md) records exactly what has been run.

Before you rely on it: Hermes has no device-sized credential, so the desk holds a full dashboard
session. If you choose to, it also holds the password, so it can sign in again by itself. Treat
the SD card like a signed-in laptop. If it is lost, change your Hermes dashboard password, which
signs every device out.

## Credits

[Hermes Agent](https://github.com/NousResearch/hermes-agent) by Nous Research is the agent all of
this talks to. This is an unofficial community project, not affiliated with or endorsed by Nous
Research. The screen is built with [Preact](https://preactjs.com),
[markdown-it](https://github.com/markdown-it/markdown-it), [DOMPurify](https://github.com/cure53/DOMPurify)
and [highlight.js](https://highlightjs.org), and runs in [cage](https://github.com/cage-kiosk/cage)
and Chromium.

## Licence

MIT; see [LICENSE](LICENSE) and [NOTICE](NOTICE), with one exception. `screen/`, the native screen
(a prototype, `docs/native-ui.md`), is **GPL-3.0-only** ([screen/LICENSE](screen/LICENSE)), because
it is built with [Slint](https://slint.dev) under Slint's GPLv3 licence. Everything else, the
service, the web screen and the small display among it, stays MIT: the native screen is a
separate program that talks to the service over the local API, and nothing outside `screen/`
includes or links its code.
