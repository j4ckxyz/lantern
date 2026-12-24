"""What Hermes reads to change how the desk looks (the desk_guide tool): short, and by topic.

Every TOML and JSON example here is checked by a test, so none can go out of date.
"""

from __future__ import annotations

from typing import Dict

from . import scenes

START = """\
How this desk looks is yours to change when its owner asks. If no tool is made for a wish, compose it: a file, a
scene, a widget of type custom, or (if allowed) a program. Only say no when a tool refused and its reason cannot be
worked around by changing what you sent.

A wish, and the way to it:
- a picture behind the chat: add_picture, then set_background. On the lock screen: add_picture, then a scene with a
  picture layer (topic background)
- art, animation, pixel art, the album cover as wallpaper: set_scene (topic scene); check it with preview_scene
- something else at night, at weekends, over Christmas or while music plays: rules in desk.toml (topic rules)
- colours: set_theme for now, or a look in themes/NAME.toml to keep and name (topic look)
- text size, typeface, sleep times and the rest of the settings: change_settings (desk_status lists them)
- numbers, lists, tables, bars on the lock screen: put_widget; its description has custom widgets
- anything drawn by a rule rather than by hand (plasma, a game of life): a program (topic program)
- to see what there is: list_files, read_file. To go back: undo_change

The owner's alone, whatever you send: unlocking, approvals, the microphone and voice's provider, passwords and keys,
which tools you have, and the system underneath. Say so plainly, and that they can change it on the desk.
Topics: files, scene, program, background, rules, look."""

FILES = """\
The desk's look is in TOML files, which its owner edits by hand too:
  desk.toml           which scene the lock screen shows, the picture behind the chat, and rules
  scenes/NAME.toml    a scene (topic scene)
  themes/NAME.toml    a look: colours (topic look)
  pictures/NAME       pictures (NAME.jpg, .png, .gif or .webp there), sent with add_picture

list_files says which there are and what is wrong with any. read_file gives a file's text and version. write_file
replaces a whole file: send the version you read as was, so that you never overwrite what someone changed meanwhile, and
keep the owner's comments. check_only: true says whether a text would do and changes nothing. A file that would not work
is refused, with the reason, and the one there stays. What is written shows within a moment. undo_change puts back the
text there was; delete_file on desk.toml gives the plain desk.

```toml
# desk.toml
schema = 1

[lock]
scene = "night"          # scenes/night.toml; "" is the plain lock screen

[chat]
picture = "beach"        # pictures/beach
dim = 0.7
```"""

SCENE = scenes.HELP + """

As a file, scenes/night.toml (the name is the file's):
```toml
schema = 1
canvas = [160, 120]
palette = {y = "#ffee88", w = "#ffffff"}
clock = {place = "bottom", size = "large", colour = "#ffee88"}

[sprites.moon]
frames = [
  [
    ".yy.",
    "yyyw",
    "yyyw",
    ".yy.",
  ],
]

[[layers]]
type = "gradient"
colours = ["#000010", "#203060"]
bands = 8

[[layers]]
type = "sprite"
sprite = "moon"
scale = 4
x = 110
y = 12
wave = {y = 3, every_s = 6}

[[layers]]
type = "particles"
kind = "snow"
count = 40
```
The same as JSON for set_scene, following the music:
```json
{"name": "cover", "layers": [{"type": "picture", "from": "art", "pixels": 4, "palette": "pico8", "dim": 0.2}],
 "clock": {"place": "bottom-left", "colour": "art"}}
```"""

PROGRAM = scenes.PROGRAM_HELP + """

The owner allows programs (programs in hermes_may; desk_status says whether). Without it, use layers.
```json
{"name": "plasma", "canvas": [80, 60], "layers": [{"type": "program", "code":
 "fn draw(t, frame) { for y in 0..H { for x in 0..W { px(x, y, hsv(noise(x / 20.0, y / 20.0, t / 4.0) * 360.0, 0.8, 0.5)); } } }"}]}
```"""

BACKGROUND = f"""\
1. Give the desk the picture: add_picture with a name and one of file (a path on your own machine: one the owner sent
   you, one you made, a download), url (public https) or data (base64, small ones only). PNG, JPEG, GIF or WebP, up to
   {scenes.MAX_PICTURE // 1_000_000} MB. Any size: the desk scales it.
2. Behind the chat: set_background with the picture's name. fit is cover (fills, cropped) or contain (whole). dim, 0.6 to
   1 and 0.7 to begin with, mixes it into the page's own colour so that words over it read. pixels, colours, palette and
   dither make it pixel art, as in a scene's picture layer. preview_scene with background shows you first.
   set_background with no picture takes it away.
3. On the lock screen: a scene. dim is up to you there, and shade darkens it behind the clock and widgets.
```json
{{"name": "holiday", "canvas": [320, 240], "fps": 1, "layers": [{{"type": "picture", "from": "beach"}}],
 "clock": {{"place": "top-left", "size": "large"}}, "shade": 0.3}}
```
Both at once is fine: they are apart. Rules can change either."""

RULES = """\
Rules in desk.toml change the scene, the look or the chat's picture while something holds. For each of the three, the
first rule that holds and names it wins; otherwise [lock], [chat] and the settings decide. when takes one or more of:
after and before ("HH:MM", may run past midnight), days ("mon" to "sun"), from and until ("MM-DD", both included, may
run past the new year), playing (true while music plays; the desk looks only while the lock screen shows). All must hold.
```toml
schema = 1

[lock]
scene = "day"

[[rule]]
when = {from = "12-01", until = "01-06"}
scene = "snow"

[[rule]]
when = {after = "21:00", before = "07:00"}
scene = "night"
look = "ember"
chat = {picture = "stars", dim = 0.8}

[[rule]]
when = {days = ["sat", "sun"], playing = true}
scene = "cover"
```
If you show something and it does not appear, desk_status says under decided_by_rule which rule decides."""

LOOK = """\
A look is the desk's colours: themes/NAME.toml, then change_settings {"colours": "NAME"} to use it (or look in a rule).
set_theme is the quick way for colours without a name. The background stays near black, so the screen meets the glass
around it, and the accent must read on it (4.5 to 1); if a colour is refused, send a darker background or a brighter
accent of the same hue rather than giving up.
```toml
schema = 1
accent = "#ff9ecf"
background = "#0c0509"

[aura]
idle = "#5a2a4a"
working = "#ff9ecf"
waiting = "#ffd27a"

[widgets.weather]
accent = "#7ad0ff"
```"""

TOPICS: Dict[str, str] = {"start": START, "files": FILES, "scene": SCENE, "program": PROGRAM, "background": BACKGROUND,
                          "rules": RULES, "look": LOOK}
