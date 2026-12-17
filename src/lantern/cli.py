"""The ``lantern`` command."""

from __future__ import annotations

import argparse
from pathlib import Path
import asyncio
import contextlib
import getpass
import json
import logging
import os
import shutil
import sys
from typing import List, Optional

from . import __version__, config
from .client import connect
from .errors import LanternError


def say(text: str = "") -> None:
    print(text, flush=True)


def fail(text: str) -> int:
    print(f"lantern: {text}", file=sys.stderr, flush=True)
    return 1


def _service_running() -> bool:
    try:
        connect(timeout=3).close()
        return True
    except LanternError:
        return False


def cmd_run(args: argparse.Namespace) -> int:
    from .service import Service

    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(name)s %(levelname)s %(message)s")
    logging.getLogger("websockets").setLevel(logging.WARNING)

    url_file = os.environ.get("LANTERN_URL_FILE")
    token = ""
    if url_file and Path(url_file).is_file():  # restarted this boot: keep the token the open page has
        token = Path(url_file).read_text().strip().partition("?t=")[2]

    async def main() -> None:
        service = Service(port=args.port, dev=args.dev, token=token)
        task = asyncio.ensure_future(service.run())
        while not service.bridge._server and not task.done():
            await asyncio.sleep(0.05)
        if service.bridge._server:
            say(f"screen: {service.bridge.start_url}")
            if url_file:  # the kiosk reads the start URL (with this boot's token) from here
                path = Path(url_file)
                config.write_private(path, service.bridge.start_url + "\n")
                os.chmod(path, 0o640)  # readable by the kiosk account (group lantern), nobody else
        await task

    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
    except LanternError as exc:
        return fail(str(exc))
    return 0


def cmd_setup(args: argparse.Namespace) -> int:
    url = args.url or input("Hermes address (for example https://hermes.your-tailnet.ts.net): ").strip()
    if _service_running():
        with connect() as h:
            h.request("setup", url=url, timeout=30)
            say(f"Hermes address set: {h.request('status')['status']['server']['url']}")
    else:
        import asyncio

        from .service import check_address

        found = asyncio.run(check_address(url))
        cfg = config.load()
        cfg["url"] = found["url"] or found["tried"][0]
        if not found["url"]:
            say(f"Nothing answered yet; keeping {cfg['url']}.")
        if args.name:
            cfg["name"] = args.name
        config.save(cfg)
        say(f"Hermes address set: {cfg['url']}")
    if not args.no_signin:
        code = cmd_signin(args)
        if code:
            return code
    if sys.stdin.isatty() and not config.read_key():
        key = getpass.getpass("OpenRouter key for voice messages (optional; not shown; Enter to skip): ").strip()
        if key:
            return _save_key(key)
        say("No voice messages for now. To turn them on later: lantern stt-key")
    return 0


def cmd_signin(args: argparse.Namespace) -> int:
    username = getattr(args, "username", None) or input("Hermes username: ").strip()
    password = os.environ.get("LANTERN_PASSWORD") or ""
    if not password:
        if not sys.stdin.isatty():
            say("No password: run this in a terminal, or set LANTERN_PASSWORD.")
            return 2
        password = getpass.getpass("Hermes password: ")
    remember = not getattr(args, "forget_password", False)
    if _service_running():
        with connect() as h:
            h.request("signin", username=username, password=password, remember=remember, timeout=60)
    else:
        from .auth import Auth

        cfg = config.load()
        if not cfg.get("url"):
            return fail("set the Hermes address first: lantern setup <address>")
        auth = Auth(cfg["url"], config.home() / "credentials.json")
        asyncio.run(auth.sign_in(username, password, remember))
    say("Signed in." + (" The password is kept so the desk can sign in again by itself." if remember else ""))
    return 0


def cmd_signout(args: argparse.Namespace) -> int:
    if _service_running():
        with connect() as h:
            h.request("signout")
    else:
        from .auth import Auth

        cfg = config.load()
        if cfg.get("url"):
            Auth(cfg["url"], config.home() / "credentials.json").sign_out()
    say("Signed out. The saved session and password are gone.")
    return 0


def cmd_pair(args: argparse.Namespace) -> int:
    """Open the setup page for a phone and wait until the desk is signed in from it. Handy when the
    desk has no screen attached, or for setting it up from the sofa."""
    with connect() as h:
        pairing = h.request("pair.start")["pairing"]
        say("On your phone, open one of these and enter the code:")
        for address in pairing["addresses"]:
            say(f"  {address}")
        say(f"code:  {pairing['code']}   (or open {pairing['url']})")
        say(f"It works for {pairing['expires_in'] // 60} minutes. Waiting...")
        try:
            for event in h.events(timeout=pairing["expires_in"] + 5):
                if event.get("type") != "pair":
                    continue
                state = event["pairing"]["state"]
                if state == "working":
                    say("Got the details; signing in.")
                elif state == "done":
                    say("Signed in.")
                    return 0
                elif state in ("failed", "stopped"):
                    say(event["pairing"].get("error") or "Pairing ended.")
                    return 1
                elif event["pairing"].get("error"):
                    say(event["pairing"]["error"])
        except KeyboardInterrupt:
            h.request("pair.stop")
            say("Stopped.")
            return 1
    return 1


def cmd_status(args: argparse.Namespace) -> int:
    with connect() as h:
        status = h.request("status")["status"]
    if args.json:
        say(json.dumps(status, indent=2))
        return 0
    view = status.get("view") or {}
    say(f"state:    {status['state']}" + (f"  ({status['error']})" if status.get("error") else ""))
    say(f"hermes:   {status['server']['url'] or '(not set)'}  {status['server'].get('version') or ''}".rstrip())
    say(f"account:  {status['account']['username'] or '(signed out)'}"
        + ("  password kept" if status["account"].get("remembered") else ""))
    say(f"profiles: {', '.join(p['display_name'] for p in status.get('profiles') or []) or '-'}")
    say(f"open:     {view.get('profile')} / {'main chat' if view.get('kind') == 'main' else view.get('title') or view.get('session_id')}")
    return 0


def cmd_send(args: argparse.Namespace) -> int:
    text = " ".join(args.text).strip() or sys.stdin.read().strip()
    with connect() as h:
        if h.state != "ready":
            return fail(f"not connected to Hermes ({h.state}): {h.status.get('error') or ''}".strip())
        say(h.ask(text, timeout=args.timeout))
    return 0


def cmd_chat(args: argparse.Namespace) -> int:
    with connect() as h:
        if h.state != "ready":
            return fail(f"not connected to Hermes ({h.state})")
        say("Talking to Hermes. Ctrl+D to leave.")
        while True:
            try:
                text = input("you> ").strip()
            except EOFError:
                say()
                return 0
            if text:
                try:
                    say("hermes> " + h.ask(text))
                except LanternError as exc:
                    say(f"({exc})")


def cmd_doctor(args: argparse.Namespace) -> int:
    ok = True

    def check(good: bool, label: str, hint: str = "") -> None:
        nonlocal ok
        ok &= good
        say(f"  {'ok ' if good else 'NO '} {label}" + ("" if good or not hint else f"\n       {hint}"))

    cfg = config.load()
    say(f"lantern {__version__}, settings in {config.home()}")
    check(sys.version_info >= (3, 11), f"Python {sys.version.split()[0]}", "Python 3.11 or later is needed.")
    check(bool(cfg.get("url")), f"Hermes address: {cfg.get('url') or '(not set)'}", "Run: lantern setup <address>")
    check(shutil.which("tailscale") is not None, "Tailscale installed", "Install it from tailscale.com/download/linux")
    from .bridge import ui_dir

    check(ui_dir() is not None, f"screen UI built: {ui_dir() or '(missing)'}", "Build it: cd ui && npm install && npm run build")
    voice_key = bool(config.read_key())
    check(voice_key, "OpenRouter key for voice messages" if voice_key else "no OpenRouter key: voice messages are off",
          "Optional. To turn them on: lantern stt-key")
    if _service_running():
        with connect() as h:
            status = h.request("status")["status"]
        check(status["state"] == "ready", f"service: {status['state']}", status.get("error") or "")
    else:
        check(False, "service running", "Start it: sudo systemctl start lantern (or: lantern run)")
    say("all good" if ok else "something needs attention (see above)")
    return 0 if ok else 1


def cmd_stt_key(args: argparse.Namespace) -> int:
    """Save the OpenRouter key for voice messages. It is read from the terminal (not shown) or from
    standard input, never from the command line, so it stays out of the shell's history and ps."""
    path = config.key_path()
    if args.clear:
        with contextlib.suppress(FileNotFoundError):
            path.unlink()
        say("The OpenRouter key is gone. Voice messages are off.")
    else:
        if sys.stdin.isatty():
            key = getpass.getpass("OpenRouter key (not shown as you type or paste it): ")
        else:
            key = sys.stdin.readline()
        key = key.strip()
        if not key:
            return fail("no key given. Paste it when asked, or: lantern stt-key < file-with-the-key")
        return _save_key(key)
    _voice_check()
    return 0


def _save_key(key: str) -> int:
    if len(key) > 512 or not key.isprintable() or any(ch.isspace() for ch in key):
        return fail("that doesn't look like an OpenRouter key (one line, no spaces).")
    path = config.key_path()
    config.home().mkdir(parents=True, exist_ok=True)
    config.write_private(path, key + "\n")
    say(f"Saved, readable only by this account ({path}). Voice messages are on.")
    _voice_check()
    return 0


def _voice_check() -> None:
    """Tell the service the key changed, so the screens show "Hold to talk" (or stop) now."""
    if _service_running():
        with contextlib.suppress(LanternError), connect() as h:
            h.request("voice.check")


def cmd_stt_model(args: argparse.Namespace) -> int:
    cfg = config.load()
    if args.model:
        cfg["stt_model"] = args.model
    if args.providers is not None:
        cfg["stt_providers"] = [p.strip() for p in args.providers.split(",") if p.strip()]
    if args.language is not None:
        cfg["stt_language"] = args.language.strip()
    if args.model or args.providers is not None or args.language is not None:
        config.save(cfg)
    providers = ", ".join(cfg["stt_providers"]) or "(OpenRouter's choice)"
    say(f"model:     {cfg['stt_model']}")
    say(f"providers: {providers}, then any other")
    say(f"language:  {cfg['stt_language'] or '(detected)'}")
    return 0


def cmd_talk(args: argparse.Namespace) -> int:
    from .display.talk import main as talk_main

    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.WARNING,
                        format="%(asctime)s %(name)s %(levelname)s %(message)s")
    return talk_main(args)


def cmd_display(args: argparse.Namespace) -> int:
    from .display.app import main as display_main

    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(name)s %(levelname)s %(message)s")
    logging.getLogger("websockets").setLevel(logging.WARNING)
    return display_main(args)


def cmd_fakehermes(args: argparse.Namespace) -> int:
    from .fakehermes import serve_forever

    try:
        asyncio.run(serve_forever(args.host, args.port))
    except KeyboardInterrupt:
        pass
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="lantern", description="A desk device for your own Hermes Agent.")
    parser.add_argument("--version", action="version", version=f"lantern {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("run", help="run the service the desk's screen talks to")
    p.add_argument("--port", type=int, default=8765, help="port on 127.0.0.1 for the screen (default 8765)")
    p.add_argument("--dev", action="store_true", help="development: fixed token 'dev', for a Vite dev server")
    p.add_argument("-v", "--verbose", action="store_true")
    p.set_defaults(fn=cmd_run)

    p = sub.add_parser("setup", help="set the Hermes address, then sign in")
    p.add_argument("url", nargs="?")
    p.add_argument("--name", help="a name for this desk")
    p.add_argument("--username")
    p.add_argument("--forget-password", action="store_true", help="do not keep the password")
    p.add_argument("--no-signin", action="store_true")
    p.set_defaults(fn=cmd_setup)

    p = sub.add_parser("signin", help="sign in to Hermes (the password is read from LANTERN_PASSWORD or asked)")
    p.add_argument("--username")
    p.add_argument("--forget-password", action="store_true", help="do not keep the password")
    p.set_defaults(fn=cmd_signin)

    p = sub.add_parser("signout", help="forget the session and any saved password")
    p.set_defaults(fn=cmd_signout)

    p = sub.add_parser("pair", help="set the desk up from a phone: prints an address and a code")
    p.set_defaults(fn=cmd_pair)
    p = sub.add_parser("status", help="what the desk is doing")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_status)

    p = sub.add_parser("send", help="send one message in the open chat and print the answer")
    p.add_argument("text", nargs="*")
    p.add_argument("--timeout", type=float, default=600)
    p.set_defaults(fn=cmd_send)

    p = sub.add_parser("chat", help="talk to Hermes in the terminal, in the desk's open chat")
    p.set_defaults(fn=cmd_chat)

    p = sub.add_parser("doctor", help="check what the desk needs")
    p.set_defaults(fn=cmd_doctor)

    from .display.demo import NAMES as SCENES

    p = sub.add_parser("display", help="show the conversation on a small screen (a framebuffer), or in a picture",
                       description="Draw the open chat on a small panel such as a 2.8 inch SPI TFT. Settings also "
                                   "come from LANTERN_DISPLAY_FB, _ROTATE, _THEME and _TEXT_SIZE.")
    p.add_argument("--fb", metavar="DEVICE", help="the framebuffer to draw on (default: the panel's own, found by itself)")
    p.add_argument("--png", metavar="FILE", help="draw into a PNG instead, kept up to date")
    p.add_argument("--size", metavar="WxH", help="the picture's size with --png (default 320x240)")
    p.add_argument("--rotate", type=int, choices=(0, 90, 180, 270), help="turn the picture clockwise, if the "
                   "panel's driver cannot")
    p.add_argument("--theme", choices=("dark", "light", "mono"), help="default: the desk's theme setting; "
                   "mono for a one-colour OLED")
    p.add_argument("--text-size", choices=("compact", "comfortable", "large"), help="default: the desk's setting")
    p.add_argument("--socket", metavar="PATH", help="use the service's Unix socket (default: its WebSocket, "
                   "with this boot's token, as the touch screen does)")
    p.add_argument("--demo", choices=SCENES, help="draw a sample screen without the service, then stop")
    p.add_argument("--once", action="store_true", help="draw what the service shows now, print it, then stop")
    p.add_argument("--calibrate", action="store_true", help="press three targets to line the touch panel up "
                   "with the picture, and save it (stop lantern-display first; lantern-admin does)")
    p.add_argument("--list", action="store_true", help="list this machine's framebuffers, touch panel, keys and microphone")
    p.add_argument("--which", action="store_true", help=argparse.SUPPRESS)
    p.add_argument("-v", "--verbose", action="store_true")
    p.set_defaults(fn=cmd_display)

    p = sub.add_parser("stt-key", help="save the OpenRouter key for voice messages (read from the terminal "
                       "or standard input, never the command line)")
    p.add_argument("--clear", action="store_true", help="forget the key, and turn voice messages off")
    p.set_defaults(fn=cmd_stt_key)

    p = sub.add_parser("stt-model", help="the speech-to-text model voice messages use, and its providers")
    p.add_argument("model", nargs="?", help="an OpenRouter speech-to-text model, like openai/whisper-large-v3-turbo")
    p.add_argument("--providers", metavar="A,B", help="providers to try first, in order (empty: OpenRouter's choice)")
    p.add_argument("--language", metavar="CODE", help="what you speak, like en (empty: detected, a little slower)")
    p.set_defaults(fn=cmd_stt_model)

    p = sub.add_parser("talk", help="send a voice message from the desk's microphone (or a WAV file), "
                       "and print the words, the timings and the answer")
    p.add_argument("--file", metavar="WAV", help="send this 16 kHz mono recording instead")
    p.add_argument("--seconds", type=float, help="record for this long (default: until Enter)")
    p.add_argument("--mic", metavar="DEVICE", help="the ALSA device to record from (default: the first USB microphone)")
    p.add_argument("--socket", metavar="PATH", help="use the service's Unix socket (default: as the screen does)")
    p.add_argument("--timeout", type=float, default=600, help="how long to wait for the answer")
    p.add_argument("-v", "--verbose", action="store_true")
    p.set_defaults(fn=cmd_talk)

    p = sub.add_parser("fakehermes", help="a stand-in Hermes for development (needs the dev extra)")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=9119)
    p.set_defaults(fn=cmd_fakehermes)

    args = parser.parse_args(argv)
    try:
        return int(args.fn(args) or 0)
    except LanternError as exc:
        return fail(str(exc))
    except KeyboardInterrupt:
        return 130
    except BrokenPipeError:
        # `lantern status | head`: the reader went away, so end quietly, as other commands do.
        # (Not by resetting SIGPIPE: that would also let a closed socket kill `lantern run`,
        # `lantern display` or `lantern talk`.)
        with contextlib.suppress(OSError):
            os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        return 141
