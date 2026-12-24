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
import time
from typing import Any, Callable, Dict, List, Optional

from . import __version__, config
from .client import connect
from .errors import LanternError


SCREEN = Path("/opt/lantern-screen/lantern-screen")  # where the installer puts the desk's screen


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
    if url_file and Path(url_file).is_file():  # restarted this boot: keep the token the screen has
        token = Path(url_file).read_text().strip().partition("?t=")[2]

    async def main() -> None:
        service = Service(port=args.port, dev=args.dev, token=token)
        task = asyncio.ensure_future(service.run())
        while not service.bridge._server and not task.done():
            await asyncio.sleep(0.05)
        if service.bridge._server:
            say(f"screen: {service.bridge.start_url}")
            if url_file:  # the screen reads the start URL (with this boot's token) from here
                path = Path(url_file)
                config.write_private(path, service.bridge.start_url + "\n")
                os.chmod(path, 0o640)  # readable by the screen's account (group lantern), nobody else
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
        if sys.stdin.isatty() and _service_running():
            _choose_bot()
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
    if view.get("fresh"):
        chat = "a new chat (the first message starts it; the earlier one is a key away)"
    else:
        chat = "main chat" if view.get("kind") == "main" else view.get("title") or view.get("session_id")
    say(f"open:     {view.get('profile')} / {chat}")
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
    check(SCREEN.is_file(), f"the desk's screen installed: {SCREEN}" if SCREEN.is_file() else "the desk's screen (lantern-screen)",
          "The installer puts it there (device/install.sh). On another computer: make screen")
    path, _, problems, _ = _settings_now()
    check(not problems, f"settings: {path}", "lantern config check says what to fix")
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
    """Tell the service the key changed, so the screen shows "Hold to talk" (or stop) now."""
    if _service_running():
        with contextlib.suppress(LanternError), connect() as h:
            h.request("voice.check")


def cmd_spotify(args: argparse.Namespace) -> int:
    """Sign the desk in to Spotify, for what is playing on the lock screen and nothing else."""
    from . import music

    home = config.home()
    if args.status:
        saved = music.load(home)
        if saved.get("refresh_token"):
            on = config.load_settings(home).get("now_playing") is True
            say("Signed in to Spotify, to see what is playing and nothing else.")
            say("The lock screen shows it." if on else "The lock screen does not show it: now_playing is off.")
            return 0
        say(music.SIGN_IN_AGAIN if saved.get("ended") else "Not signed in to Spotify. To sign in: lantern spotify")
        return 1
    if args.clear:
        music.forget(home)
        say("The desk has forgotten Spotify. To take its permission away too: spotify.com/account/apps")
        _music_check()
        return 0
    client_id = args.client_id or str(music.load(home).get("client_id") or "") or \
        input("Client ID, from your app on developer.spotify.com/dashboard: ")
    signin = music.SignIn(client_id)
    say("1. Open this in a browser on any computer, and agree:\n")
    say(signin.url)
    say(f"\n2. The browser ends on a page that may not load. Its address starts with {music.REDIRECT}")
    address = input("   Copy that whole address and paste it here: ")
    values = signin.finish(address)
    if signin.extra:
        say(f"Spotify also gave the desk permission for: {', '.join(signin.extra)}. The desk does not use it, but "
            "anyone who took the SD card could.")
        if input("Keep this sign-in anyway? [y/N] ").strip().lower() not in ("y", "yes"):
            return fail("nothing was kept.")
    home.mkdir(parents=True, exist_ok=True)
    music.save(home, values)
    say(f"Saved, readable only by this account ({music.store_path(home)}). It lasts six months.")
    say("The lock screen shows what is playing. Anyone in the room can see it; to turn it off: "
        "lantern config set now_playing=false")
    _music_check()
    return 0


def cmd_jellyfin(args: argparse.Namespace) -> int:
    """Follow what plays on the owner's Jellyfin, for the lock screen."""
    from . import jellyfin

    home = config.home()
    saved = jellyfin.load(home)
    if args.status:
        if not saved:
            say("Not following a Jellyfin. To follow one: lantern jellyfin http://jellyfin.local:8096")
            return 1
        say(f"Following {saved.get('user') or 'everyone'} on {saved['url']}.")
        track = jellyfin.Client(saved["url"], saved["key"], str(saved.get("user") or "")).playing()
        say("Something is playing now." if track else "Nothing is playing now.")
        return 0
    if args.clear:
        jellyfin.forget(home)
        say("The desk has forgotten Jellyfin. To end the key too: Jellyfin's Dashboard, API Keys.")
        _music_check()
        return 0
    url = jellyfin.clean_url(args.url or input("Jellyfin's address, like http://jellyfin.local:8096: "))
    if args.key_stdin:
        key = sys.stdin.readline()
    else:
        key = getpass.getpass("API key, from Jellyfin's Dashboard, API Keys (it does not show): ")
    key = jellyfin.clean_key(key)
    users = jellyfin.Client(url, key).users()
    user = args.user or ""
    if not user and len(users) == 1:
        user = users[0]
    if not user and not args.key_stdin and users:
        user = input(f"Whose music should the desk follow? ({', '.join(users)}; empty for everyone) ").strip()
    if user and user.lower() not in (u.lower() for u in users):
        return fail(f"there is no {user} on that Jellyfin. It has: {', '.join(users)}")
    home.mkdir(parents=True, exist_ok=True)
    jellyfin.save(home, url, key, user)
    say(f"Saved, readable only by this account ({jellyfin.store_path(home)}). Following {user or 'everyone'}.")
    if url.startswith("http://"):
        say("The address is plain http, so anyone on that network could read the key as it passes. Over Tailscale "
            "that is fine; on a shared network, prefer https.")
    _music_check()
    return 0


def cmd_changes(args: argparse.Namespace) -> int:
    """What Hermes changed on the desk."""
    with connect() as h:
        rows = h.request("changes.list").get("changes") or []
    if args.json:
        say(json.dumps(rows, indent=1))
        return 0
    if not rows:
        say("Hermes has changed nothing the desk remembers.")
    for row in rows:
        say(f"{row['id']:>4}  {time.strftime('%d %b %H:%M', time.localtime(row['at']))}  {row['what']}")
    return 0


def cmd_undo(args: argparse.Namespace) -> int:
    """Put back something Hermes changed."""
    with connect() as h:
        done = h.request("changes.undo", id=args.id)
    say(f"Undone: {done['undone']['what']}.")
    if done.get("undone_with_it"):
        say(f"Later changes to the same things went with it: {', '.join(map(str, done['undone_with_it']))}.")
    return 0


def _music_check() -> None:
    """Tell the service the Spotify or Jellyfin sign-in changed."""
    if _service_running():
        with contextlib.suppress(LanternError), connect() as h:
            h.request("music.check")


def cmd_stt_model(args: argparse.Namespace) -> int:
    """The speech-to-text choices, kept in settings.toml's [voice]."""
    changes = {}
    try:
        if args.model:
            changes["stt_model"] = config.parse_setting("stt_model", args.model)
        if args.providers is not None:
            changes["stt_providers"] = config.parse_setting("stt_providers", args.providers)
        if args.language is not None:
            changes["stt_language"] = config.parse_setting("stt_language", args.language)
        if changes:
            config.write_settings(changes)
    except (ValueError, OSError) as exc:
        return fail(str(exc))
    cfg = config.load()
    providers = ", ".join(cfg["stt_providers"]) or "(OpenRouter's choice)"
    say(f"model:     {cfg['stt_model']}")
    say(f"providers: {providers}, then any other")
    say(f"language:  {cfg['stt_language'] or '(detected)'}")
    return 0


def _settings_now() -> tuple:
    """settings.toml's path, what it sets, its problems, and whether it can be used at all."""
    path = config.settings_path()
    with contextlib.suppress(OSError):
        path = config.ensure_settings_file()
    try:
        values, problems = config.read_settings_strict(path)
        return path, values, problems + _beside_problems(values), True
    except config.SettingsFileError as exc:
        return path, {}, [str(exc)], False


def _looks(chosen: str, name: str, show: bool, as_json: bool) -> int:
    """lantern config looks: every look and where it comes from. look NAME: its file, to copy."""
    from . import theme

    if show:
        name = name or chosen
        path = theme.look_file(name)
        if path is None:
            return fail(f"there is no look called {name}. lantern config looks lists them.")
        sys.stdout.write(path.read_text(encoding="utf-8"))
        return 0
    rows = [{"name": n, "from": theme.look_source(n), "chosen": n == chosen,
             "file": str(theme.look_file(n) or ""), "problem": theme.load_look(n)[1]} for n in theme.look_names()]
    if as_json:
        say(json.dumps(rows, indent=2))
        return 0
    for r in rows:
        say(f" {'*' if r['chosen'] else ' '} {r['name']:<16} {r['from']}" + ("  (can't be used: lantern config check)"
                                                                              if r["problem"] else ""))
    say(f"\nYours go in {config.themes_dir()}. Start from one: lantern config look ocean > mine.toml")
    return 0


# What `lantern config export` packs and `import` takes: your files, never a secret (those live in
# the desk's own folder, /var/lib/lantern, and are never part of this).
_PACK_MAX_FILE = 8 * 1024 * 1024
_PACK_MAX_TOTAL = 64 * 1024 * 1024
_PACK_MAX_FILES = 200
# (.psf: bitmap fonts in a pack from an earlier version, kept though no screen draws with them now.)
_FONT_SUFFIXES = (".ttf", ".otf", ".ttc", ".psf", ".psf.gz")


def _pack_name_ok(name: str) -> bool:
    """A path inside the pack that import may write: settings.toml, desk.toml, themes/ and
    scenes/NAME.toml, a picture in pictures/, or a font file in fonts/ (or one folder below it)."""
    from .scenes import PICTURE_EXTS

    parts = name.split("/")
    if any(p in ("", ".", "..") or p.startswith(".") for p in parts):
        return False
    if parts in ([config.SETTINGS_FILE], ["desk.toml"]):
        return True
    if len(parts) == 2 and parts[0] == "pictures":
        stem, dot, suffix = parts[1].rpartition(".")
        return dot + suffix in PICTURE_EXTS and bool(config.LOOK_RE.match(stem))
    if len(parts) == 2 and parts[0] in (config.THEMES_DIR, "scenes"):
        return parts[1].endswith(".toml") and bool(config.LOOK_RE.match(parts[1][:-5]))
    if parts[0] == config.FONTS_DIR and len(parts) in (2, 3):
        return parts[-1].lower().endswith(_FONT_SUFFIXES) and all(config.FONT_DIR_RE.match(p) for p in parts[1:])
    return False


def _export(target: str) -> int:
    """settings.toml, desk.toml, and your looks, scenes, pictures and fonts, as one .tar.gz: your desk's dotfiles."""
    import io
    import tarfile

    root = config.config_dir()
    names = [n for n in (config.SETTINGS_FILE, "desk.toml") if (root / n).is_file()]
    for folder in (config.THEMES_DIR, "scenes", "pictures", config.FONTS_DIR):
        base = root / folder
        if base.is_dir():
            names += sorted(str(p.relative_to(root)) for p in base.rglob("*") if p.is_file() and not p.is_symlink())
    names = [n for n in names if _pack_name_ok(n)]
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        for name in names:
            data = (root / name).read_bytes()
            info = tarfile.TarInfo(name)
            info.size, info.mode, info.mtime = len(data), 0o644, int((root / name).stat().st_mtime)
            tar.addfile(info, io.BytesIO(data))
    if target == "-":
        if sys.stdout.isatty():
            return fail("that would print the archive here. Send it to a file: lantern config export > desk.tar.gz")
        sys.stdout.buffer.write(buffer.getvalue())
    else:
        Path(target).write_bytes(buffer.getvalue())
        say(f"{target}: {len(names)} files from {root}")
    return 0


def _import(source: str) -> int:
    """A pack from lantern config export (another desk's, or yours from git): checked whole first,
    then written; nothing is written if any of it is wrong."""
    import io
    import tarfile
    import tomllib

    from . import theme
    from .deskfiles import clean_desk
    from .scenes import picture_kind, scene_of

    data = sys.stdin.buffer.read() if source == "-" else Path(source).read_bytes()
    files: Dict[str, bytes] = {}
    try:
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:*") as tar:
            for member in tar.getmembers():
                if member.isdir():
                    continue
                if not member.isfile() or not _pack_name_ok(member.name):
                    return fail(f"{member.name} is not something a desk's pack holds (settings.toml, desk.toml, "
                                "themes/, scenes/, pictures/, fonts/), so nothing was imported.")
                if member.size > _PACK_MAX_FILE or len(files) >= _PACK_MAX_FILES:
                    return fail(f"{member.name} is too big, or there are too many files; nothing was imported.")
                files[member.name] = tar.extractfile(member).read()  # type: ignore[union-attr]
                if sum(len(v) for v in files.values()) > _PACK_MAX_TOTAL:
                    return fail("the pack is too big; nothing was imported.")
    except (tarfile.TarError, OSError, EOFError) as exc:
        return fail(f"that is not a pack from lantern config export ({exc}).")
    problems: List[str] = []
    if config.SETTINGS_FILE in files:
        try:
            _, said = config.parse_settings_strict(files[config.SETTINGS_FILE].decode("utf-8"))
            problems += [p for p in said if "key or a token" in p]
        except (config.SettingsFileError, UnicodeDecodeError) as exc:
            problems.append(f"settings.toml: {exc}")
    for name, body in files.items():
        if name == "desk.toml" or name.startswith((config.THEMES_DIR + "/", "scenes/")):
            try:
                raw = tomllib.loads(body.decode("utf-8"))
                if name == "desk.toml":
                    clean_desk(raw)
                elif name.startswith("scenes/"):
                    scene_of(raw, Path(name).stem)
                else:
                    theme.look_of(raw)
            except Exception as exc:  # noqa: BLE001 - any reason is the file's
                problems.append(f"{name}: {exc}")
        elif name.startswith("pictures/") and not picture_kind(body):
            problems.append(f"{name}: not a PNG, JPEG, GIF or WebP picture")
    if problems:
        return fail("nothing was imported:\n  " + "\n  ".join(problems))
    root = config.config_dir()
    for name, body in sorted(files.items()):
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        if name == config.SETTINGS_FILE and path.exists():
            config.write_file(path.with_name(path.name + ".before-import"), path.read_text(encoding="utf-8"), 0o644)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_bytes(body)
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
        say(f"  {name}")
    say(f"Imported {len(files)} files into {root}. The desk picks them up within a few seconds"
        + ("; new fonts once the screen restarts (docs/configuration.md)." if any(
            n.startswith(config.FONTS_DIR) for n in files) else "."))
    return 0


def _beside_problems(values: Dict[str, Any]) -> List[str]:
    """What is wrong with the files beside settings.toml: the look it names, desk.toml and the scenes."""
    from . import theme
    from .deskfiles import file_problems

    _, problem = theme.load_look(str(values.get("colours") or "lantern"))
    return ([problem] if problem else []) + file_problems(config.home())


def _after_change(keys: List[str]) -> None:
    say("The desk picks this up within a few seconds.")
    if any(k.startswith("display_") for k in keys):
        say("The screen reads display_* as it starts: sudo systemctl restart lantern-screen")


def cmd_config(args: argparse.Namespace) -> int:
    """Read and change the desk's settings, in settings.toml (docs/configuration.md)."""
    items = [i for i in args.items if i != "--json"]
    as_json = args.json or len(items) != len(args.items)  # --json may come after the keys too
    action = args.action
    if action in ("export", "import"):
        return _export(items[0] if items else "-") if action == "export" else _import(items[0] if items else "-")
    path, values, problems, usable = _settings_now()
    current = {**config.ALL_DEFAULTS, **values}

    if action == "path":
        say(str(path))
        return 0
    if action in ("looks", "look"):
        return _looks(str(current.get("colours") or "lantern"), items[0] if action == "look" and items else "",
                      action == "look", as_json)
    if action == "check":
        if as_json:
            say(json.dumps({"path": str(path), "usable": usable, "problems": problems, "set": values}, indent=2))
        elif not problems:
            say(f"{path} is fine: {len(values)} of {len(config.ALL_DEFAULTS)} settings set, the rest at their defaults.")
        elif not usable:  # the one problem already names the file
            say(problems[0])
        else:
            say(f"{path}:")
            for problem in problems:
                say(f"  {problem}")
        return 1 if problems else 0
    for key in items if action in ("get", "unset", "reset") else []:
        if key not in config.ALL_DEFAULTS:
            return fail(f"there is no setting called {key}. lantern config lists them.")
    if action == "list":
        rows = {key: {"value": current[key], "default": default, "set": key in values,
                      "section": config.SETTINGS_INFO[key][0], "takes": config.allowed(key),
                      "about": config.SETTINGS_INFO[key][1], "screens": key in config.SETTINGS_DEFAULTS}
                for key, default in config.ALL_DEFAULTS.items()}
        if as_json:
            say(json.dumps(rows, indent=2))
            return 0
        say(f"{path}" + ("" if usable else "  (has a mistake: lantern config check)"))
        for section in config.SECTIONS:
            say(f"\n[{section}]")
            for key, row in rows.items():
                if row["section"] != section:
                    continue
                shown = json.dumps(row["value"], ensure_ascii=False)
                say(f"  {key} = {shown}" + ("" if row["set"] else "   (default)"))
                say(f"      {row['about']}. Takes {row['takes']}.")
        say("\nChange one with: lantern config set KEY=VALUE. docs/configuration.md has more.")
        return 0
    if action == "get":
        keys = items or list(config.ALL_DEFAULTS)
        if as_json:
            say(json.dumps({k: current[k] for k in keys}, indent=2, ensure_ascii=False))
        else:
            for key in keys:
                shown = json.dumps(current[key], ensure_ascii=False)
                say(shown if len(keys) == 1 else f"{key} = {shown}")
        return 0

    if not items:
        return fail(f"say what to {action}: lantern config {action} " + ("KEY=VALUE ..." if action == "set" else "KEY ..."))
    if action == "set" and len(items) == 2 and "=" not in items[0]:
        items = [f"{items[0]}={items[1]}"]  # lantern config set theme light
    changes = {}
    for item in items:
        if action == "set":
            key, sep, text = item.partition("=")
            if not sep:
                return fail(f"set takes KEY=VALUE, like dim_after_s=300 (not {item!r}).")
            try:
                changes[key.strip()] = config.parse_setting(key.strip(), text)
            except ValueError as exc:
                return fail(str(exc))
        else:
            changes[item] = None
    if "default_profile" in changes:
        problem = _unknown_bot(str(changes["default_profile"]))
        if problem:
            return fail(problem)
    for problem in _beside_problems({k: v for k, v in changes.items() if k == "colours" and v}):
        return fail(problem)
    try:
        config.write_settings(changes)
    except (ValueError, OSError) as exc:
        return fail(str(exc))
    values, _ = config.read_settings_file(path)
    for key in changes:
        say(f"{key} = {json.dumps(values.get(key, config.ALL_DEFAULTS[key]), ensure_ascii=False)}"
            + ("" if key in values else "   (default)"))
    _after_change(list(changes))
    return 0


def _bots() -> tuple:
    """The bots (Hermes profiles) the running service knows, and its state."""
    with connect() as h:
        status = h.request("status")["status"]
    return status.get("profiles") or [], status.get("state")


def _unknown_bot(name: str) -> str:
    """Why ``name`` cannot be the default bot, or "" when it can (or the desk cannot tell yet)."""
    try:
        bots, state = _bots()
    except LanternError:
        return ""
    names = [b["name"] for b in bots]
    if state != "ready" or not names or name in names:
        return ""
    return f"Hermes has no bot called {name}. It has: {', '.join(names)}."


def _choose_bot(ask: Callable[[str], str] = input, wait_s: float = 20.0) -> Optional[str]:
    """In ``lantern setup``: once the desk is connected, which bot it should talk to, when Hermes
    has more than one. Returns the one chosen, or None when nothing changed."""
    deadline = time.monotonic() + wait_s
    bots: List[Dict[str, Any]] = []
    while True:
        try:
            bots, state = _bots()
        except LanternError:
            state = ""
        if state == "ready" and bots or time.monotonic() >= deadline:
            break
        time.sleep(0.5)
    if len(bots) < 2:
        if not bots:
            say("Choose the bot the desk talks to later, once it is connected: lantern bot")
        return None
    _, values, _, _ = _settings_now()
    current = values.get("default_profile", config.SETTINGS_DEFAULTS["default_profile"])
    say("\nYour Hermes has more than one bot. Which should the desk talk to?")
    for n, b in enumerate(bots, 1):
        say(f"  {n}. {b['display_name']} ({b['name']})" + ("  (now)" if b["name"] == current else ""))
    answer = ask("Number, or Enter to keep it as it is: ").strip()
    if not answer:
        return None
    match = bots[int(answer) - 1] if answer.isdigit() and 0 < int(answer) <= len(bots) else next(
        (b for b in bots if answer.lower() in (b["name"].lower(), str(b["display_name"]).lower())), None)
    if match is None:
        say(f"There is no bot {answer}. Choose one later with: lantern bot NAME")
        return None
    try:
        config.write_settings({"default_profile": match["name"]})
    except (ValueError, OSError) as exc:
        say(str(exc))
        return None
    say(f"The desk talks to {match['display_name']} ({match['name']}).")
    return str(match["name"])


def _when(ts: Any, now: Optional[float] = None) -> str:
    """A chat by when it was last used: "today 09:12", "yesterday 21:40", "Mon 14 Dec 18:05"."""
    if not isinstance(ts, (int, float)) or not ts:
        return "not used yet"
    day, today = time.localtime(ts), time.localtime(now or time.time())
    clock = time.strftime("%H:%M", day)
    days = round((time.mktime(today[:3] + (0, 0, 0, 0, 0, -1)) - time.mktime(day[:3] + (0, 0, 0, 0, 0, -1))) / 86400)
    if days == 0:
        return f"today {clock}"
    if days == 1:
        return f"yesterday {clock}"
    return f"{time.strftime('%a', day)} {day.tm_mday} {time.strftime('%b', day)} {clock}"


def cmd_chats(args: argparse.Namespace) -> int:
    """The bot's main chats, this one and earlier ones: list them, go back to one, or start a new one."""
    try:
        with connect() as h:
            status = h.request("status")["status"]
            if status.get("state") != "ready":
                return fail(f"the desk isn't connected to Hermes ({status.get('state')}). lantern status says why.")
            view = status.get("view") or {}
            profile = view.get("profile") or "default"
            if args.action == "new":
                h.request("chat.new", main=True, timeout=60)
                say("A new chat is open: the first message starts it. lantern chats lists the earlier ones.")
                return 0
            rows = h.request("sessions.list", profile=profile, main=True, limit=30)["sessions"]
            if args.action == "open":
                if not args.number or not 0 < args.number <= len(rows):
                    return fail(f"give the number of a chat, from 1 to {len(rows)}: lantern chats lists them.")
                row = rows[args.number - 1]
                h.request("chat.open", profile=profile, timeout=60,
                          **({} if row.get("is_main") else {"session_id": row["id"]}))
                say(f"Opened the chat from {_when(row.get('last_active'))}.")
                return 0
    except LanternError as exc:
        return fail(str(exc))
    if args.json:
        say(json.dumps({"fresh": bool(view.get("fresh")), "open": view.get("session_id") or None,
                        "chats": [{**{k: r.get(k) for k in ("id", "preview", "last_active", "message_count", "is_main")}}
                                  for r in rows]}, indent=2))
        return 0
    if view.get("fresh"):
        say("A new chat is open: the first message starts it.\n")
    for n, r in enumerate(rows, 1):
        mark = "*" if r.get("id") == view.get("session_id") else " "
        preview = " ".join(str(r.get("preview") or "nothing said yet").split())
        say(f" {mark} {n}. {_when(r.get('last_active')):<17} {preview[:60]}")
    if not rows:
        say("No chats yet.")
    say("\nGo back to one with: lantern chats open N. Start a new one with: lantern chats new")
    return 0


def cmd_bot(args: argparse.Namespace) -> int:
    """List the bots (Hermes profiles), or choose the one the desk talks to."""
    try:
        bots, state = _bots()
    except LanternError as exc:
        return fail(f"{exc} The bots come from Hermes, through the running service.")
    if state != "ready" or not bots:
        return fail(f"the desk isn't connected to Hermes ({state}), so it can't list the bots. lantern status says why.")
    _, values, _, _ = _settings_now()
    current = values.get("default_profile", config.SETTINGS_DEFAULTS["default_profile"])
    if not args.name:
        if args.json:
            say(json.dumps([{**{k: b.get(k) for k in ("name", "display_name", "is_default")},
                             "chosen": b["name"] == current} for b in bots], indent=2))
            return 0
        for b in bots:
            mark = "*" if b["name"] == current else " "
            extra = "  (Hermes's default)" if b.get("is_default") else ""
            say(f" {mark} {b['name']:<20} {b['display_name']}{extra}")
        if current not in [b["name"] for b in bots]:
            say(f"\nThe desk is set to {current}, which Hermes doesn't have, so it talks to Hermes's default.")
        say("\nChoose one with: lantern bot NAME")
        return 0
    wanted = args.name.strip()
    match = next((b for b in bots if b["name"] == wanted), None) or next(
        (b for b in bots if wanted.lower() in (b["name"].lower(), str(b["display_name"]).lower())), None)
    if match is None:
        return fail(f"Hermes has no bot called {wanted}. It has: {', '.join(b['name'] for b in bots)}.")
    try:
        config.write_settings({"default_profile": match["name"]})
    except (ValueError, OSError) as exc:
        return fail(str(exc))
    say(f"The desk talks to {match['display_name']} ({match['name']}) now.")
    _after_change(["default_profile"])
    return 0


def cmd_talk(args: argparse.Namespace) -> int:
    from .talk import main as talk_main

    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.WARNING,
                        format="%(asctime)s %(name)s %(levelname)s %(message)s")
    return talk_main(args)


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
    p.add_argument("--dev", action="store_true", help="development: fixed token 'dev', for a screen on this computer")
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

    p = sub.add_parser("stt-key", help="save the OpenRouter key for voice messages (read from the terminal "
                       "or standard input, never the command line)")
    p.add_argument("--clear", action="store_true", help="forget the key, and turn voice messages off")
    p.set_defaults(fn=cmd_stt_key)

    p = sub.add_parser("spotify", help="show what is playing on Spotify on the lock screen: sign in once, with your "
                       "Spotify app's Client ID")
    p.add_argument("--client-id", metavar="ID", help="your Spotify app's Client ID (default: the last one, or it asks)")
    p.add_argument("--status", action="store_true", help="say whether the desk is signed in")
    p.add_argument("--clear", action="store_true", help="forget the sign-in, and show nothing")
    p.set_defaults(fn=cmd_spotify)

    p = sub.add_parser("jellyfin", help="show what is playing on your Jellyfin on the lock screen, with an API key of "
                       "its own")
    p.add_argument("url", nargs="?", help="Jellyfin's address, like http://jellyfin.local:8096")
    p.add_argument("--user", help="whose music to follow (default: ask)")
    p.add_argument("--key-stdin", action="store_true", help="read the API key from standard input")
    p.add_argument("--status", action="store_true", help="say what it follows, and whether anything plays")
    p.add_argument("--clear", action="store_true", help="forget it")
    p.set_defaults(fn=cmd_jellyfin)

    p = sub.add_parser("changes", help="what Hermes changed on the desk, newest first")
    p.add_argument("--json", action="store_true", help="as JSON, for scripts and agents")
    p.set_defaults(fn=cmd_changes)

    p = sub.add_parser("undo", help="put back something Hermes changed (default: the newest)")
    p.add_argument("id", nargs="?", type=int, help="its number in lantern changes")
    p.set_defaults(fn=cmd_undo)

    p = sub.add_parser("stt-model", help="the speech-to-text model voice messages use, and its providers")
    p.add_argument("model", nargs="?", help="an OpenRouter speech-to-text model, like openai/whisper-large-v3-turbo")
    p.add_argument("--providers", metavar="A,B", help="providers to try first, in order (empty: OpenRouter's choice)")
    p.add_argument("--language", metavar="CODE", help="what you speak, like en (empty: detected, a little slower)")
    p.set_defaults(fn=cmd_stt_model)

    p = sub.add_parser("config", help="read and change the desk's settings, in settings.toml (docs/configuration.md)",
                       description="Every setting the desk keeps in settings.toml: what it does, what it takes, and its "
                                   "value. The desk picks up a change within a few seconds. No secret is ever here: "
                                   "see lantern signin and lantern stt-key.")
    p.add_argument("action", nargs="?", choices=("list", "get", "set", "unset", "reset", "check", "path", "looks", "look",
                                               "export", "import"), default="list",
                   help="list (the default): every setting; get KEY...; set KEY=VALUE...; unset KEY... (back to the "
                        "default; reset is the same); check: what is wrong in the file; path: where it is; looks: "
                        "every look and where it comes from; look NAME: its file, to copy; export [FILE]: your "
                        "settings, looks and fonts as one .tar.gz (no secret is ever in it); import FILE|-: the same "
                        "back, checked first")
    p.add_argument("--json", action="store_true", help="as JSON, for scripts and agents")
    p.add_argument("items", nargs=argparse.REMAINDER, metavar="KEY[=VALUE]")
    p.set_defaults(fn=cmd_config)

    p = sub.add_parser("bot", help="list the bots (Hermes profiles), or choose the one the desk talks to")
    p.add_argument("name", nargs="?", help="the bot to talk to")
    p.add_argument("--json", action="store_true", help="as JSON, for scripts and agents")
    p.set_defaults(fn=cmd_bot)

    p = sub.add_parser("chats", help="the bot's main chats, this one and earlier ones: list them, go back to "
                       "one (open N), or start a new one (new)")
    p.add_argument("action", nargs="?", choices=("list", "open", "new"), default="list")
    p.add_argument("number", nargs="?", type=int, help="with open: the chat's number in the list")
    p.add_argument("--json", action="store_true", help="as JSON, for scripts and agents")
    p.set_defaults(fn=cmd_chats)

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
        # (Not by resetting SIGPIPE: that would also let a closed socket kill `lantern run`
        # or `lantern talk`.)
        with contextlib.suppress(OSError):
            os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        return 141
