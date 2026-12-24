# The desk's files: a look Hermes and you both edit

How the desk looks is a few plain [TOML](https://toml.io) files, like the dotfiles of a Linux desktop. Ask Hermes ("use
this photo behind the chat", "a snowy lock screen until the new year, and something calmer after nine") and it writes
them. Or open them yourself: a change shows within a few seconds, with no restart.

```
/etc/lantern/
  desk.toml            what shows, and when
  scenes/night.toml    a scene for the lock screen
  themes/dusk.toml     a look: the desk's colours
  pictures/beach.jpg   a picture for either (PNG, JPEG, GIF or WebP, up to 8 MB)
  settings.toml        the settings: yours, and changed another way (configuration.md)
```

## desk.toml

Everything in it is optional, and with no `desk.toml` the desk is plain.

```toml
schema = 1

[lock]
scene = "night"                 # scenes/night.toml; "" is the plain lock screen

[chat]
picture = "beach"               # pictures/beach.jpg
fit = "cover"                   # or "contain"
dim = 0.7                       # 0.6 to 1: how far it fades into the page
# pixels = 6                    # blocks, for pixel art
# palette = "gameboy"           # or pico8, c64, nes, mono; or colours = 2 to 64
# dither = true

[[rule]]                        # up to 12
when = {from = "12-01", until = "01-06"}
scene = "snow"

[[rule]]
when = {after = "21:00", before = "07:00"}
scene = "night"
look = "ember"
chat = {picture = "stars", dim = 0.8}
```

A rule changes the `scene`, the `look` or the `chat` picture while its `when` holds. For each of those three, the first
rule that holds and names it wins, and otherwise `[lock]`, `[chat]` and the `colours` setting decide. `when` takes `after`
and `before` (times, which may run past midnight), `days` (`["sat", "sun"]`), `from` and `until` (month and day, both
included, which may run past the new year) and `playing` (true while music plays; the desk looks only while the lock
screen shows). Everything in one `when` must hold.

**Behind the chat, words come first.** The screen mixes the picture into the page's own colour, and mixes it further if
a bright picture would leave the chat's text short of a 4.5 to 1 contrast. Bubbles, cards, approvals and the message box
keep their own solid colours over it.

[Scenes](scenes.md) and [looks](configuration.md#looks-colours-and-typefaces) have pages of their own.

## A mistake costs nothing

- A file Hermes writes is checked first. One that would not work is refused with the reason, and the file there stays.
- A file you write that has a mistake is passed over: the desk goes on as it was. `lantern config check` says where the
  mistake is, and so does Hermes if you ask.
- Every file is replaced whole or not at all, so a power cut leaves the old one or the new one.
- `lantern changes` lists what Hermes changed and `lantern undo` puts it back, pictures too. Hermes can undo as well, but
  not over something you edited since. If you undo over your own edit, it is kept beside the file as `.before-undo`.
- To begin again: `sudo rm /etc/lantern/desk.toml`.

`lantern config export > desk.tar.gz` packs all of it with your settings, for git or another desk.

## What Hermes can reach

Hermes has tools for these files and no others (`list_files`, `read_file`, `write_file`, `delete_file`), by name rather
than by path, and a guide to read first (`desk_guide`). It cannot name `settings.toml`, a sign-in, a key or anything else
on the Pi, and the desk does not follow a link out of the folder. `hermes_may` decides which of them it may change:
`scenes` covers `desk.toml`, scenes and pictures, `look` covers looks, and a scene with a program needs `programs`.

A picture comes from Hermes's own machine (the way pictures in its replies do), from a public web address, or as bytes. It
is kept only if it is a picture by its contents.

When Hermes says the desk refused something, the reason is in the log: `journalctl -u lantern | grep refused`.
