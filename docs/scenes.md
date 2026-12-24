# Scenes: the lock screen, drawn by Hermes

Ask Hermes for a lock screen and it can draw one: "a snowy village at night", "a cat that walks along the
bottom", "make the album cover pixel art and use it as the wallpaper", "a plasma effect in the colours of
whatever is playing". What it makes is a scene. It sits behind the clock and the widgets, or in place of them,
and it is saved under a name, so "back to the snowy one" works later. Each is a file you can open and edit,
`/etc/lantern/scenes/NAME.toml`, and [desk.toml](desk-files.md) says which one shows and when.

```sh
lantern changes        # what Hermes changed, newest first
lantern undo           # put the last one back
```

## What a scene is

A scene is data, not code: a small canvas (160x120 to begin with, 640x480 at most) and up to 40 layers, drawn in
order and scaled up to fill the screen with hard edges. The full reference is what Hermes reads (`desk_guide`, topic
`scene`: `HELP` in `src/lantern/scenes.py` and the examples in `src/lantern/guide.py`). In short:

| Layer | What it draws |
|---|---|
| `gradient`, `rect`, `circle`, `line` | Shapes and skies, smooth or in hard bands |
| `sprite` | Pixel art from rows of characters and a palette, with up to 24 frames, tiled and scrolled if asked |
| `picture` | A picture Hermes added, or the cover of what is playing: whole, or in blocks, or in the colours of a Game Boy, PICO-8, C64 or NES |
| `particles` | Snow, rain, stars, fireflies, bubbles or dust |
| `text` | Words in an 8x8 pixel font, with the time, the date and the track filled in |
| `program` | Whatever a small script draws ([below](#programs)) |

Any layer can move along a path, bob, fade and blink. The scene says where the clock goes and how big it is, which
side the widgets sit on, and how much to darken the picture so both can be read.

**It follows the music.** `picture` with `from: "art"` is the cover of what is playing, or was last, and the
colours `art`, `art2` and `art3` are the cover's own. Spotify asks for its covers to be shown unaltered, so from
Spotify a scene gets the colours only, unless you set `restyle_covers = true` in `settings.toml`. Covers from your own
[Jellyfin](configuration.md#jellyfin-on-the-lock-screen) can always be restyled.

**Hermes can check its work.** `preview_scene` answers with a picture of the scene at up to four times, drawn by the
desk's screen but not shown on it, with boxes where the clock and widgets go. It never shows what is really on the
lock screen: the time, the words and the cover in it are made up.

## Programs

For what layers cannot do, a scene may hold one program: a [Rhai](https://rhai.rs) script of up to 16 KB that is asked
for each frame. It is off until you allow it (`programs` in
[`hermes_may`](configuration.md#what-hermes-may-change)), because it is code Hermes wrote.

It can do sums and draw on the scene's canvas. That is all it can do:

- **The language has nothing else in it.** No files, network, clock, modules or `eval`, and limits on steps,
  memory and depth. It is told the time and the frame's number, and nothing about you or the desk.
- **It runs in a process of its own,** started with no environment and no open files but the two pipes to the screen.
  Before that process reads a word of the script it gives up every system call but reading and writing those pipes,
  memory and the clock (seccomp, in `screen/src/program.rs`). If a script found a hole in the language, the process it
  was in could still not open a file, connect to anything or start anything: the kernel ends it.
- **It cannot hold the screen up.** The screen never waits for it. A frame that takes too long, or a mistake, stops the
  program; the rest of the scene stays, and Hermes reads why in `desk_status`.

If the screen itself stops three times in 90 seconds while a scene shows, the service takes the scene down until its
file changes or it is asked for by name.

## What it costs

Only what moves is drawn again, only while the lock screen is lit, and at most 15 times a second. On an SPI panel the
rows that did not change are not sent.
