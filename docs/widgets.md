# Make a widget

A widget is a small card on Lantern's home screen, which is where the desk begins and rests: a follower count, the next train, how warm the desk
is. You make one by writing a short text file. There is nothing to compile or install, you need no Rust or
Python, and it works without Hermes.

You need to be able to open a file on the desk, over SSH for example, and a public web address that answers
with the number you want (or no address at all: see [the desk's own numbers](#numbers-from-the-desk-itself)).

## Your first one: Bluesky followers

1. On the desk, open a new file. Its name ends in `.json`:

   ```sh
   sudo nano /etc/lantern/widgets/bluesky.json
   ```

   If nano says the folder does not exist, make it first: `sudo mkdir -p /etc/lantern/widgets`.

2. Paste this in, and put your own handle where it says `bsky.app`:

   ```json
   {
     "title": "Followers",
     "source": {
       "url": "https://public.api.bsky.app/xrpc/app.bsky.actor.getProfile?actor=bsky.app",
       "fields": { "followers": "followersCount" },
       "every_s": 60
     },
     "layout": [
       { "type": "stat", "icon": "person", "value": "{followers}", "caption": "{followers_today} today" },
       { "type": "chart", "values": "{followers}", "over": "days", "caption": "Day by day" }
     ]
   }
   ```

3. Save it, then check it:

   ```sh
   lantern config check
   ```

   It names the file and the mistake if there is one.

The home screen shows it within a few seconds, and every change you make to the file after that. To take
the widget away, delete the file. This one is also in the repository, as
[`examples/widgets/bluesky.json`](../examples/widgets/bluesky.json), beside a few more to start from.

**One widget at a time, large.** By default widgets are small cards beside the clock. To give each a page of
its own and swipe between them:

```sh
lantern config set widget_pages=true
```

or turn on **Widgets as pages** in the screen's menu. Swipe left for the next page and right for the one
before. After the widgets come [your apps](apps.md), and a tap goes to them. If the screen has dimmed, a swipe still turns the page, and the first tap only
wakes it.

## How it works

The file has three parts:

- **`title`** is the small heading.
- **`source`** is where the values come from. The desk opens `url` every `every_s` seconds and picks out the
  `fields` you name.
- **`layout`** is what to draw, from top to bottom. A name in braces, such as `{followers}`, is replaced by
  its value.

### Finding a field

Open the address in a web browser. You will see something like this:

```json
{ "handle": "bsky.app", "followersCount": 1284, "labels": [], "stats": { "posts": [ { "likes": 7 } ] } }
```

The path to a value is the names on the way to it, joined by dots. For something in a list, put its place in
square brackets, counting from 0:

| To read | Write |
|---|---|
| `1284` | `followersCount` |
| `7` | `stats.posts[0].likes` |

You choose the name on the left of `fields`: a lower-case letter, then letters, digits or `_`, 24 at most.
`"fields": { "likes": "stats.posts[0].likes" }` gives you `{likes}`.

To show a **list**, say where the list is and what to read from each thing in it:

```json
"fields": { "quakes": { "path": "features", "text": "properties.place", "meta": "properties.mag" } }
```

`text` is the words, `detail` smaller words after them and `meta` something short at the right. The first 6
things are shown. For a chart from a list, use `{ "path": "hours", "number": "temperature" }`.

### Numbers that change over time

The desk remembers the numbers it has read, so you can show how one is changing:

- `{followers_today}` is how much `followers` has changed today, such as `+6`. That is since yesterday's last
  value or, if the desk has none from yesterday, since today's first. Until the first reading of the day
  it shows `–`.
- A chart with `"over": "days"` draws the last value from each day the desk has seen, for up to 30 days. It
  begins on the day you add the widget, so a new one has a flat line until tomorrow. A day the desk was off is
  left out.
- A chart without `over` draws the latest 48 readings, and starts again when the desk restarts.

If you change `url`, or the path a number is read from, its days start again.

### Numbers from the desk itself

These need no `source`: `{desk.cpu}`, `{desk.memory}` and `{desk.storage}` (percent), `{desk.temperature}`
(Celsius), `{desk.uptime}` (words), and `{desk.memory_used_gb}`, `{desk.memory_total_gb}`,
`{desk.storage_used_gb}` and `{desk.storage_total_gb}`.
[`examples/widgets/this-desk.json`](../examples/widgets/this-desk.json) uses some of them.

## What you can draw

`layout` is a list of up to 6 parts. Everything but `type` and the fields in **bold** can be left out.

| `type` | What it is | Fields |
|---|---|---|
| `stat` | A big number or word | **`value`**, `unit`, `caption`, `icon`, `trend` (`up`, `down`, `flat`), `tone`, `warn_at`, `bad_at` |
| `chart` | A line or bars | **`values`** (a name in braces, or up to 48 numbers), `kind` (`line`, `bars`), `over` (`readings`, `days`), `low`, `high`, `caption`, `tone` |
| `progress` | A bar | **`value`**, `max` (1 unless you say), `label`, `note`, `tone`, `warn_at`, `bad_at` |
| `text` | Words | **`text`**, `size` (`small`, `normal`, `large`), `icon`, `tone` |
| `list` | Up to 6 lines | **`items`** (a name in braces), `empty` (what to say when there are none) |
| `clock` | The time somewhere | **`zone`**, such as `Asia/Tokyo`, `caption` |
| `countdown` | How long until a day | **`until`**, such as `2027-06-01` or `2027-06-01T18:00+01:00`, `caption`, `done`, `icon` |
| `columns` | Parts side by side | **`columns`**: 2 or 3 lists of up to 3 parts each, with no `list` or `columns` inside |
| `divider` | A thin line | None |
| `pixels` | A tiny picture | **`cols`**, **`rows`**, **`colours`**, **`cells`** |

- `tone` is `normal`, `muted`, `accent`, `good`, `warn` or `bad`.
- `warn_at` and `bad_at` are the numbers from which a part turns amber and red.
- `{temp:1}` shows `temp` with one decimal place. You can have 0 to 4.
- `icon` is one of `alert`, `battery`, `bell`, `bin`, `bolt`, `book`, `bulb`, `calendar`, `car`, `chart`,
  `chat`, `check`, `clock`, `cloud`, `cpu`, `cross`, `disk`, `drop`, `heart`, `home`, `info`, `mail`,
  `memory`, `minus`, `moon`, `music`, `parcel`, `person`, `pin`, `play`, `plus`, `power`, `rain`, `sliders`,
  `snow`, `star`, `sun`, `thermometer`, `train`, `wifi`.

The panel is small and is read from across a desk, so one big number with a chart or a line of words under it
works best. What does not fit is left off from the bottom.

### Ready-made ones

For these there is nothing to lay out:

```json
{ "type": "weather", "title": "St Albans", "latitude": 51.75, "longitude": -0.34 }
```

```json
{ "type": "clock", "title": "Tokyo", "zone": "Asia/Tokyo" }
```

```json
{ "title": "Holiday", "layout": [{ "type": "countdown", "until": "2027-06-01", "caption": "until we go" }] }
```

### Other things a file can say

| Field | What |
|---|---|
| `size` | `small` or `wide`: how wide the card is when widgets are not pages |
| `style` | Its own colours: `{ "accent": "#7ad7ff", "background": "#0a1a2a" }`. The background must be dark |
| `stale_after_s` | Mark the widget as out of date when it has had no new value for this many seconds |
| `data` | Values of your own to use in braces: `{ "goal": 2000 }` |
| `app` | The [mini app](apps.md) a tap on the widget opens: its file's name without `.json`. Without it, a tap goes to your apps |

## Keep private things out of it

**Anyone in the room can read the home screen.** It has no password. Don't put passwords, codes or private
messages on a widget.

**Only use addresses that need no sign-in.** There is nowhere in the file for a password or a key, on purpose.
Don't put a key in `url` either: every account on the desk can read the files in `/etc/lantern`.

A widget can only show things; for buttons, make [a mini app](apps.md). It cannot run a program, open a link, read a file, unlock the desk, answer an
approval or see your chats. The desk fetches only public `https` addresses, never anything on your home
network or your tailnet. Hermes cannot see, change or remove the widgets in your files.

## When it does not work

A file the desk cannot use shows its name on the home screen, with what is wrong. `lantern config check` says
the same. The usual ones:

| It says | What to do |
|---|---|
| `Line 4 is not right` | A comma or a quotation mark is missing, often at the end of the line before, or there is a comma after the last item. JSON has no comments |
| `The layout uses {x}, but neither data nor source.fields has 'x'` | The name in braces must be spelt as it is in `fields` |
| `The answer did not have the fields this widget reads` | The path is wrong, or the address answered with something else. Open it in a browser again |
| `That address did not answer with JSON` | It is a web page, not data. Look for the site's "API" |
| `... is not a public address` | It is on your home network or tailnet, which widgets cannot reach |
| `The page answered 429` | You are asking too often. Make `every_s` larger |
| `That is too large to show` | The answer is over 256 kB. Look for an address that gives less |

If a fetch fails, the last values stay on screen with a line saying so, and the desk tries again.

## The rules

- A file holds one widget. The desk shows the first 12 files, in the order of their names, before any widgets
  Hermes has made. Start the names with numbers to order them: `1-bluesky.json`, `2-weather.json`.
- Two names that begin with the same 24 letters count as the same. The desk asks you to rename the second.
- `every_s` is at least 60, and 900 (15 minutes) if you leave it out. Ask only as often as you need, and
  within what the site allows.
- A file is at most 32 kB, and an answer 256 kB.
- `lantern config export` does not include widget files, so copy them yourself.

On a development machine the folder is `widgets/` beside `settings.toml`; `lantern config path` says where that
is. The checks are in `src/lantern/widgets.py` and `src/lantern/parts.py`.
