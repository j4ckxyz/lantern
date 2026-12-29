# Configuring the desk

Everything about the desk that can be changed, where it is kept, and how to change it. It is
written so that a person, or a coding agent with a shell on the desk, can follow it. An agent
should read [The settings file](#the-settings-file) and then
[Setting the desk up for someone](#setting-the-desk-up-for-someone).

## At a glance

| To change | Do this |
|---|---|
| Anything in [every setting](#every-setting): text size, theme, sleep, quiet hours, the bot, the button, voice, the panel | Edit `/etc/lantern/settings.toml`, or `lantern config set KEY=VALUE` |
| Which bot (Hermes profile) the desk talks to | `lantern bot NAME` (`lantern bot` lists them; `lantern setup` asks when there is more than one) |
| The desk's colours | `lantern config set colours=ocean`, or [a look of your own](#looks-colours-and-typefaces) in `/etc/lantern/themes/` |
| The typeface | `font`, with the fonts in `/etc/lantern/fonts/` |
| How long before the desk starts a new chat by itself | `lantern config set new_chat_after_s=14400` (seconds; 0 never) |
| How long Hermes's answers to the desk are | `lantern config set short_reply_words=40` ([short answers](#short-answers); 0 fits the screen) |
| Which chat is open: an earlier one, or a new one | `lantern chats`, then `lantern chats open N` or `lantern chats new` |
| The Hermes address, and the desk's name | `lantern setup <address> [--name Desk]` |
| Who the desk is signed in as | `lantern signin`, `lantern signout` |
| Voice messages: the OpenRouter key | `lantern stt-key` (it asks; never on the command line) |
| What is playing on Spotify, on the home screen | `lantern spotify` once ([more](#spotify-on-the-home-screen)); off with `lantern config set now_playing=false` |
| Lining touch up with the picture | **Line up the stylus** in the screen's menu |
| Whether Hermes may see the screen | `hermes_screenshots = true` in the file ([off unless you turn it on](#letting-hermes-see-the-screen)) |
| What Hermes may change for you, and what it never can | [What Hermes may change](#what-hermes-may-change) |
| The panel's driver lines, Tailscale, SSH | the installer's [options](#install-options) |

To see how things stand: `lantern status` (the connection and the open chat), `lantern config`
(every setting and its value), `lantern config check` (anything wrong in the file) and
`lantern doctor` (what is missing).

## The settings file

All of the desk's settings are in one plain, commented file:

- **On the desk:** `/etc/lantern/settings.toml`, owned by the `lantern` account. Anyone on the
  desk can read it (nothing secret is in it); change it with `sudoedit` or `lantern config`.
- **On a development machine:** `settings.toml` beside the rest of the desk's files
  (`$LANTERN_HOME`, else `~/.config/lantern`), or in `$LANTERN_CONFIG` when that is set.
- `lantern config path` prints where it is.

It is [TOML](https://toml.io): `key = value`, with text in double quotes. The desk writes every
setting into it the first time, each with a line saying what it does and what it takes, commented
out at its default:

```toml
# How the desk looks
[screen]

# How big the text is. Takes "compact", "comfortable" or "large".
text_size = "large"

# Colours. auto is light from 07:00 to 19:00. Takes "dark", "light" or "auto".
# theme = "dark"
```

How it behaves:

- **A change applies within a few seconds**, with no restart: the service looks at the file every
  two seconds and sends what changed to the screen. The `[display]` settings are the exception:
  the screen reads them as it starts (`sudo systemctl restart lantern-screen`).
- **A line still commented out means the default**, which a later version of Lantern may improve.
  Uncomment a line to choose; comment it out again (or `lantern config unset KEY`) to go back.
- **The sections are for reading.** A setting may be under any of them, or none.
- **The screen writes into it too.** When someone changes a setting in its menu, that line
  is changed in place, and every other line (your comments included) is kept.
- **A value the desk cannot use** is left out, and its default used. The screen shows a short
  notice, and `lantern config check` says which line and what it takes.
- **A file that is not valid TOML** (a missing quote, say) changes nothing until it is fixed, and
  the screen cannot change settings until then either. `lantern config check` says where.
- **A setting from an older version** that no longer does anything (`sounds`, `sound_volume`,
  `button_approval`, `display_rotate`, `display_theme` and `display_font`, from the screens Lantern
  had before) is passed over and left in the file. Delete the line if you like.
- **Deleting the file** puts every setting back to its default, in a fresh file.

The first time this version starts, it carries over what the desk had before: `settings.json`
(then renamed `settings.json.old`), the speech-to-text choices from `config.json`, and the small
display's `/etc/default/lantern-display`. That file still works, but `settings.toml` wins
wherever it sets the same thing.

## Your files, the desk's own, and updates

The desk is set up like a Linux desktop's dotfiles: what ships with Lantern is a layer of
defaults, your files go over it, and an update replaces only its own layer.

| Layer | Where | Changed by | An update |
|---|---|---|---|
| **The desk's own** | Inside the release: every setting's default, the looks (`looks/*.toml`), Terminus | each update | replaces it |
| **Yours** | `/etc/lantern/`: `settings.toml`, `themes/`, `fonts/`, `widgets/`, `apps/` | you, an agent with a shell, `lantern config`, the screens (settings only) | never changes it ([below](#a-new-layout)) |
| **Hermes's** | `/var/lib/lantern/theme.json`, `widgets.json` | Hermes, through the desk's tools, every value checked | keeps it |
| **Secrets** | `/var/lib/lantern/credentials.json`, `openrouter-key`, `spotify.json`, `home-assistant.json` (mode 0600, folder 0700) | `lantern signin`, `lantern stt-key`, `lantern spotify`, `lantern home-assistant` | keeps it |

A file of yours with the same name as one of the desk's own replaces it (`themes/ocean.toml`
replaces the shipped ocean); `lantern config looks` says which is which.

**What can change what.** Only you can change a setting: at the touch screen, or over SSH with
`lantern config` or an editor. Hermes reaches the desk only through its tools, which set colours,
home-screen widgets and short notices, each checked; they cannot change a setting (when the home
screen comes on, whether Hermes may use the desk, who the desk talks to), read the chats or reach
a secret. The one thing they can read is a picture of the screen, and only once you
[turn that on](#letting-hermes-see-the-screen) in the file. Nothing in `/etc/lantern` is secret, so a key pasted there by mistake is refused and
`lantern config check` says so; the sign-in and the OpenRouter key are only ever in
`/var/lib/lantern`, which only the service's account can read.

**When a file is wrong**, the desk carries on with what it knows:

| File | Wrong how | What happens |
|---|---|---|
| `settings.toml` | not TOML | nothing in it changes until it is fixed; a notice says so |
| `settings.toml` | a value it cannot use, or a key or token | that setting keeps its default |
| `themes/NAME.toml` | a colour that would not read, a key it does not know, not TOML | the desk's own look |
| `fonts/` | a typeface fontconfig cannot find; a PSF font of no size the display uses | Lantern's own lettering |

`lantern config check` lists every one, with the file and the line.

### A new layout

`settings.toml` says which layout it is written in (`schema = 1`). If a later Lantern renames or
reshapes a setting, it raises that number and moves your file across the first time it starts:
the old file is kept beside it as `settings.toml.schema-1`, and only the moved lines change, your
comments kept. Until then it reads the old file as it is, in memory. A file from a newer Lantern
(after going back a version) is read as far as this version understands it, and never rewritten.
Look files may say `schema = 1` too; a look written for a newer Lantern is not used.

### Keeping your dotfiles

`lantern config export > desk.tar.gz` packs `settings.toml`, `themes/` and `fonts/` (nothing else,
and never a secret); `lantern config import - < desk.tar.gz` puts them on this desk or another,
after checking all of it: a pack with anything else in it, a look that would not read, or a key
in `settings.toml` is refused whole. `settings.toml` is kept as `settings.toml.before-import`.

Or keep `/etc/lantern` itself in git: it has no secret in it, and every file is plain text (fonts
aside).

## `lantern config`

```sh
lantern config                                  # every setting: its value, what it does, what it takes
lantern config get dim_after_s                  # one value, as JSON: 120
lantern config set theme=light dim_after_s=300  # several at once; each is checked first
lantern config set theme light                  # one, without the =
lantern config unset theme                      # back to the default (reset does the same)
lantern config check                            # what is wrong in the file, if anything (exit 1 if so)
lantern config path                             # where the file is
lantern config --json                           # everything, for scripts and agents
lantern config looks                            # every look, and whether it is the desk's own or yours
lantern config look ocean                       # a look's file, to start one of your own from
lantern config export > desk.tar.gz             # your settings, looks and fonts (never a secret)
lantern config import - < desk.tar.gz           # the same back, on this desk or another, checked first
```

Values are typed as they look: `true` or `false` (or `on` and `off`), numbers, text without
quotes, and lists with commas (`stt_providers=groq,deepinfra`). TOML's own forms work too
(`'theme="light"'`). `key=` sets an empty value. A value that does not fit is refused with a
sentence saying what it takes, and nothing is changed. `lantern config` writes the file itself,
so it works whether or not the service is running.

## Bots

A Hermes "bot" is a profile (Hermes's apps call them bots): its own personality, memory and
main chat. The desk talks to one, `default_profile`:

```sh
lantern bot             # the bots Hermes has; * marks the desk's
lantern bot coder       # talk to this one (by its name, or the name the screen shows)
lantern bot --json      # for scripts
```

`lantern setup` asks which one once the desk is signed in, if Hermes has more than one (Enter keeps
the one it has). The desk opens that bot's main chat straight away (the one the phone and computer share). A name
Hermes does not have is refused while the desk is connected; if Hermes later loses it, the desk
talks to Hermes's own default. Hermes's subagents (the helpers it starts for one task) cannot be
chosen: they are not bots.

## New chats and earlier ones

After a quiet spell, 4 hours unless `new_chat_after_s` says otherwise, the desk shows a fresh chat
instead of the old one. A morning, an afternoon and an evening each start afresh, and Hermes is
not handed a day's worth of old conversation with every message. Waiting changes nothing in Hermes:
the new chat is made by the first message you send, as the bot's new main chat (as Hermes's own
apps do after a long break), and from then the phone and computer see it too. If the phone carries
on with the old chat first, the desk follows it back there.

Nothing is lost. The earlier chat is a step away:

| With | Back to the earlier chat | Every earlier chat |
|---|---|---|
| Touch | **Back to the earlier chat**, in the menu | The menu's **Earlier chats** |
| Keyboard | `←` on the empty chat | `Ctrl`+`O`, then `↑` `↓` and `Enter` |
| One button | The gesture set to `back`, or the menu's **Back to the earlier chat** | The menu's **Earlier chats** |
| Command line, over SSH | `lantern chats open 1` | `lantern chats` lists them, newest first; `*` marks the open one |

```sh
lantern chats            # the bot's main chats, this one and earlier ones
lantern chats open 2     # go back to the second
lantern chats new        # a new chat now: the first message starts it
lantern chats --json     # for scripts: {"fresh", "open", "chats": [{"id", "preview", "last_active", ...}]}
```

Start a new chat yourself with **New chat** in the menu, `Ctrl`+`N`, `/new`, or `lantern chats new`. A setting of `0`
keeps one chat going for ever, as before.

## Short answers

Hermes has no setting for one client's answer length: its own messaging apps get a line about
their platform in its system prompt, but a client cannot choose one, and a personality would
change every chat. So, with `short_replies` on, each message typed or spoken on the desk carries a
short note at its end, which the desk hides again when it shows the message. The phone and
computer see it in the shared chat, and answer as usual.

The screen tells the service how much of a reply it shows at once (about 30 characters by 9 lines
on the 2.8 inch panel), and the note gives Hermes a budget in words to fit:

```text
(Sent from my Lantern desk. Its screen shows 30 characters by 9 lines. Answer in at most 55 words,
in plain sentences, with the answer itself first. Be complete but brief. I can ask for more.)
```

That is about a screenful and a quarter. `short_reply_words` sets a budget of your own (20 to 400
words); `0` works it out from the screen. Models keep to a number far better than to "brief", but
not always: scroll for the rest of a longer one.

For the whole answer: **Ctrl+L**, or **Longer answer** in the menu (the longer version of the newest
reply, with no budget). Typing or saying "tell
me more" carries the note too, so it brings the next part, in the same budget.

## Looks, colours and typefaces

A **look** is the desk's colours: the accent (buttons, links, the light while Hermes works), the
background (of the dark theme) and the aura (the soft light behind Hermes's picture: idle, working,
waiting). The desk has six of its own, `lantern` (its usual amber),
`ember`, `forest`, `ocean`, `rose` and `mono`; `colours` chooses one:

```sh
lantern config set colours=ocean
```

**A look of your own** is a file in `/etc/lantern/themes/`, named for it. `harbour.toml`:

```toml
# lantern config set colours=harbour
preset = "ocean"          # optional: start from one of the desk's own looks
accent = "#5cc8ff"        # must read on the background (contrast 4.5 or more)
background = "#05070d"    # the dark theme's background: near black, to meet the panel's glass

[aura]                    # any of the three; the rest come from the preset, or the desk's own
idle = "#0b3550"
working = "#2aa0f0"
waiting = "#f5a640"
```

Colours are `#rrggbb`. The desk works out text colours itself, and checks every look as it checks
Hermes's: a file it cannot use leaves the desk's own look, and `lantern config check` says why.
Edits show within a few seconds. A file named like one of the desk's own looks replaces it.

**Widgets of their own colour.** A look can give home-screen widgets colours of their own, by a
widget's id or by its type (`clock`, `weather`, `stat`, `text`, `list`, `progress`, `image`, `system`, `custom`): an `accent`
for its title and big number, and a `background` for its card, which must stay dark enough for
its words to read (in the light theme it becomes a hint of that colour).

```toml
[widgets.weather]         # every weather widget: a red card
accent = "#ff5c5c"
background = "#2a0a0a"

[widgets.inbox]           # the widget whose id is inbox
accent = "#7ad7ff"
```

Hermes can do the same for one widget (its `style`, when it sets it) or for many (`widgets` in
`set_theme`). A widget's own style goes over its id's, which goes over its type's.

**Widgets of your own.** A small JSON file in `/etc/lantern/widgets/` is a widget: a number from a public web
address, how it changes day by day, a list, a countdown. It needs no Hermes, and Hermes can neither see nor change
it. [widgets.md](widgets.md) is the guide, and `lantern config check` checks the files. `widget_pages` shows
widgets one at a time, large, to swipe between.

**Widgets Hermes designs.** Ask Hermes for a widget the ready-made types do not cover and it lays one out itself, as
a `custom` widget, through the desk's own tools: no change to Lantern, and nothing to install. It picks from fixed
parts (words, a big number, a bar, a chart, a list, a tiny picture, a clock, a countdown, columns) and names the
values that go in them. Those are pushed by Hermes, fetched by the desk from a public JSON address, or read from this
computer, which offers only its processor, memory, storage, temperature and uptime. A widget is data, checked before
it is shown: it cannot run anything, read a file, reach your network or carry a link, and Hermes is told if it does
not fit. The home screen can be read by anyone in the room.

**Hermes can choose colours too**, through the desk's tools (`hermes_tools`). They go over the
look, and the last one chosen wins: Hermes's colours (its widgets' too) stay until you choose or
edit a look, and Hermes's own `reset_theme` puts the look back.

**The highlight colour.** With no look (`lantern`), `accent` gives it: `amber`, `green`, `blue`,
`white`, or any `#rrggbb` that reads on black. On the light theme the colour is darkened until it
reads there too.

**Typefaces.** Put a family's files (`.ttf` or `.otf`) in a folder of its name in
`/etc/lantern/fonts/`, then name the family:

```sh
sudo mkdir "/etc/lantern/fonts/Atkinson Hyperlegible"
sudo cp AtkinsonHyperlegible-*.ttf "/etc/lantern/fonts/Atkinson Hyperlegible/"
lantern config set font="Atkinson Hyperlegible"
```

The screen switches within a few seconds, with its own font for any letter the new one lacks; `""`
is its own again.

**Typefaces from Hermes.** Ask Hermes for a different font and it can add any Google Fonts family by
name (its `install_font` tool), never from an address it is given. It comes from Google's own
repository of them, and each file is checked against the checksum its listing gives. It goes into a
folder of its own in `/etc/lantern/fonts/` (with a `.lantern-font` note) as font files and their
licence, nothing else, written whole or not at all; a folder you made is never touched. Then Hermes
sets `font` to it, which "put it back" or `restore_defaults` undoes.

Plugins are not built yet; [plugins.md](plugins.md) is a proposal for them.

## Every setting

The ones marked "file only" are not settings the screen can change: it cannot move your voice
recordings to another model or provider, or switch the panel off. [local-api.md](local-api.md#settings)
lists the others as the screen sees them.

### `[screen]`

How the desk looks.

| Setting | Takes | Default | What it does |
|---|---|---|---|
| `text_size` | "compact", "comfortable" or "large" | `"comfortable"` | How big the text is |
| `theme` | "dark", "light" or "auto" | `"dark"` | Colours. auto is light from 07:00 to 19:00 |
| `colours` (file only) | a look: "lantern", "ember", "forest", "ocean", "rose", "mono", or a file's name in themes/ | `"lantern"` | The desk's look: lantern, ember, forest, ocean, rose, mono, or the name of a file in themes/ beside this one. Hermes may put its own colours over it until it, or this, changes again |
| `accent` | "amber", "green", "blue" or "white", or a colour like "#3fb6ff" that reads on black | `"amber"` | The highlight colour, when the look does not set one |
| `font` | a font family's name, such as "Atkinson Hyperlegible", or "" | `""` | The screen's typeface: a font family installed on the desk, or one in fonts/ beside this file. Empty: Lantern's own |
| `brightness` | a number from 0.05 to 1 | `0.8` | How bright the backlight is, on a panel whose backlight has levels |
| `motion` | "full" or "reduced" | `"full"` | Movement on the screen: pages that slide and sheets that fade in. reduced: each change is a cut |
| `touch_keyboard` | "auto" or "always" | `"auto"` | When the screen offers a keyboard of its own to a touch |

### `[chats]`

Who the desk talks to, and its chats.

| Setting | Takes | Default | What it does |
|---|---|---|---|
| `default_profile` | a bot's name (lantern bot lists them) | `"default"` | The bot (a Hermes profile) the desk talks to |
| `new_chat_after_s` | seconds, from 0 (never) to 604800 (a week) | `14400` | Seconds with nothing new in the open chat before the desk shows a fresh one (the first message makes it, and the earlier chat is a key or tap away). 14400 is 4 hours. 0: never ([more](#new-chats-and-earlier-ones)) |
| `conversations` | true or false | `false` | On, the screen also names the open chat and lists side chats. Off, the desk is one conversation with the default bot |
| `short_replies` | true or false | `true` | Ask Hermes for short but complete answers to what is sent from the desk. The chat itself, shared with the phone and computer, is not changed |
| `short_reply_words` | 0 (from the screen), or 20 to 400 | `0` | The most words a short answer should have. 0: as many as the screen shows at once (about 55 on the 2.8 inch panel) ([more](#short-answers)) |

### `[sleep]`

Resting, switching off and quiet hours.

| Setting | Takes | Default | What it does |
|---|---|---|---|
| `now_playing` | true or false | `true` | Show what is playing on Spotify on the home screen, where anyone in the room can see it. Needs lantern spotify once ([more](#spotify-on-the-home-screen)) |
| `widget_pages` | true or false | `false` | Show the home screen's widgets one at a time, each as large as fits, and swipe between them. Off: small cards beside the clock ([more](widgets.md)) |
| `dim_after_s` | seconds, from 0 to 86400 | `120` | Seconds with nothing new before the screen rests on its home screen (the clock and widgets), if lock_after_s is not sooner. 0: never |
| `off_after_s` | seconds, from 0 to 86400 | `600` | Seconds with nothing new before the screen switches off. 0: never |
| `lock_after_s` | seconds, from 0 to 86400 | `120` | Seconds without use before the screen shows its home screen (the clock and widgets): at this or dim_after_s, whichever is sooner. 0: never |
| `quiet_start` | a time, "HH:MM" | `"23:00"` | When quiet hours begin: the screen goes off at dim_after_s, and a message in a chat it is not showing does not wake it |
| `quiet_end` | a time, "HH:MM" | `"07:00"` | When quiet hours end. They may run past midnight |
| `off_during_quiet` | true or false | `false` | Keep the screen off for the whole of quiet hours, even with a question waiting: nothing from Hermes lights it, and a touch, key or press lights it for 30 seconds |

#### Spotify on the home screen

The home screen can show what you are playing on Spotify: the artwork alone, as
large as fits, with a small clock and Spotify's mark. It takes the place of Hermes's widgets, which
come back when the music stops. With `widget_pages` it is the first page instead, and the widgets are a swipe away. With no artwork, or if it won't load, the title and the artist show
in a card above the widgets instead. The desk asks Spotify itself, about every ten seconds and only while the lock
screen shows, so it costs nothing on OpenRouter and does not involve Hermes.

It needs a sign-in of its own, once, separate from Hermes's Spotify plugin, though the same Spotify
app does for both (its redirect address is `http://127.0.0.1:43827/spotify/callback`). Over SSH:

1. Run `lantern spotify` and give it the app's Client ID (there is no secret to give).
2. Open the address it prints in a browser on your computer, and agree.
3. The browser ends on a page that may not load. Copy its whole address and paste it back.

- **What the desk holds.** A sign-in for one permission, `user-read-currently-playing`. It sees
  what is playing. It cannot control playback, or read your playlists, library or account. If
  Spotify ever gives it more than that, `lantern spotify` says so and asks before keeping it.
- **Who can see it.** Anyone who can see the desk, as the home screen has no password. To turn it
  off: "Spotify when locked" in the menu, or `lantern config set now_playing=false`. To forget the
  sign-in: `lantern spotify --clear`. Hermes can do neither.
- **How long it lasts.** Spotify ends every sign-in after six months; `lantern spotify` makes a new
  one. `lantern spotify --status` says how it stands.
- Nothing shows while playback is paused.

### `[sound]`

Replies read aloud.

| Setting | Takes | Default | What it does |
|---|---|---|---|
| `read_aloud` | true or false | `false` | Speak each reply as Hermes writes it: only answers to what was asked at the desk, and only with speaker set |
| `speaker` (file only) | an ALSA device such as "bluealsa", or "" | `""` | The speaker for replies read aloud, as an ALSA device (screen/device/speaker.sh sets up a Bluetooth one). Empty: it never speaks |
| `speech_volume` | a number from 0 to 1 | `0.8` | How loud replies are read aloud |
| `speech_speed` | a number from 0.7 to 1.6 | `1.0` | How fast replies are read aloud: 1 is the voice's own pace, and its pitch stays the same |

**A better voice.** The voice is Hermes's own setting; ask Hermes for another, or change `tts` in its
config.yaml. With Kokoro (`hexgrad/kokoro-82m`), its makers grade `af_heart` best and `af_bella` next, both
American; `bf_emma` is the best of the British ones. It sounds flat on very short pieces, so
`tts.streaming.min_len: 60` can help, at the cost of a slightly later start.

#### A Bluetooth speaker

The desk can read Hermes's answers out on a Bluetooth speaker. Pair it once
(`bluetoothctl`, then `scan on`, `pair`, `trust`), then, with its address:

```sh
sudo bash /opt/lantern/current/screen/speaker.sh 00:11:22:33:44:55
sudo bash /opt/lantern/current/screen/speaker.sh --undo     # as it was before
```

It installs BlueALSA, keeps the desk connected to the speaker, and sets `speaker` and
`read_aloud`. What to know:

- **Anyone in the room hears it**, and Hermes can read your email. So only the answer to something
  asked at this desk is read out, by voice or typed: never a message from your phone, a routine or
  an approval, and never anything while the clock shows or the screen rests. Locking the desk stops
  it part way.
- **It starts with the first sentence**, while Hermes is still writing the rest. Hermes is told that
  the answer will be heard, so it writes to be spoken: no lists, links or brackets.
- **To stop one answer**, say the wake word, press Esc, or start talking with Space or the button.
  What you say next is your next question, even if Hermes had not finished writing; "stop" by itself
  only stops it. The same goes for an answer that is slow to come, when nothing is being said yet:
  the header counts the wait, and "Alexa, stop" gives up on it. **To turn it off**,
  use Read replies aloud in the menu (Ctrl+,). Its volume is there too.
- **It does not record itself.** While it speaks, and for 0.8 seconds after, nothing is recorded; only
  the wake word is listened for. There is no echo cancellation, so say it louder than the speaker is
  at the microphone: keep the two apart, or the volume down. An answer with the wake word's name in it
  cannot be interrupted by voice, and one with a word that sounds like it may now and then stop itself.
- Bluetooth shares the Pi 4's radio with 2.4 GHz Wi-Fi. If the sound stutters, use 5 GHz.
- Many speakers switch themselves off after a quiet spell. The desk cannot switch one back on.

### `[voice]`

Voice messages, turned into text through OpenRouter. The key is never here: lantern stt-key.

| Setting | Takes | Default | What it does |
|---|---|---|---|
| `mic` | an ALSA device such as "plughw:CARD=Device,DEV=0", or "" | `""` | The microphone, as an ALSA device (arecord -L lists them). Empty: the first USB microphone |
| `stt_model` (file only) | an OpenRouter model, such as "openai/whisper-large-v3-turbo" | `"openai/whisper-large-v3-turbo"` | The OpenRouter speech-to-text model |
| `stt_providers` (file only) | a list of OpenRouter providers, such as ["groq", "deepinfra"], or [] | `["groq", "deepinfra"]` | OpenRouter providers to ask first, in order; then any other |
| `stt_language` (file only) | a language code such as "en", or "" | `"en"` | The language you speak. Empty: detected, which is a little slower |
| `wake_word` (file only) | a phrase's model, such as "hey_hermes", or "" | `""` | Say this to talk, with nothing to press: hey_hermes, hey_jarvis, alexa, hey_mycroft, or the name of a model file in /opt/lantern-screen/wake. The microphone stays open, and the phrase is recognised on the desk itself. Empty: off |
| `wake_sensitivity` (file only) | a number from 0.05 to 0.95 | `0.5` | How readily the wake word is heard. Higher hears it more easily, and mistakes other things for it more often |

#### The wake word

With `wake_word = "hey_hermes"`, say "Hey Hermes" and carry on talking, with nothing to press. The
message goes when you stop. It works from the chat, the clock and a dark screen, and opens the
clock as any key does. It needs voice messages set up (`lantern stt-key`) and the
models. "Hey Hermes" is Lantern's own (`screen/device/wake/`), but the two it builds on and the
other phrases are not part of Lantern, because their licence (CC BY-NC-SA 4.0) is for
non-commercial use only. Put them all in place once:

```sh
sudo bash /opt/lantern/current/screen/wake-models.sh
sudo lantern config set wake_word=hey_hermes     # wake_word= turns it off again
```

What to know before you turn it on:

- **The microphone stays open** while it is on. The phrase is recognised on the desk, by a small
  model: nothing is sent or kept until it is heard. What you say next goes to OpenRouter, as any
  voice message does. If nothing is said within 5 seconds, it is dropped.
- **It does not know whose voice it is.** Anyone in the room, and a television or a call, can ask
  Hermes something and see the answer, which includes whatever Hermes can read, such as email. If
  that matters, turn it off when others are there, and keep Hermes's own permissions small.
- **It can answer a question, but never an approval.** While Hermes asks something, what you say
  after the phrase is the answer. An approval still takes a deliberate press on the desk, and the
  service refuses a voice there. Two things that does not cover: a tool Hermes runs without asking,
  and a question that is really a permission ("Shall I send it?"), which anyone in the room could
  answer. So have Hermes ask for approval, not just ask, before anything that matters.
- **If it was heard but can't be used, the screen says why** (reconnecting, still answering, an
  approval), and so does the log: `journalctl -u lantern-screen | grep 'wake word'`.
- It sometimes mishears. Lower `wake_sensitivity` if it wakes by itself, raise it if it misses you.
- It rests with the screen when `off_during_quiet` keeps that off.
- Only this file turns it on: not Hermes, nor a screen.

### `[keys]`

A button or a keyboard, for a screen without touch.

| Setting | Takes | Default | What it does |
|---|---|---|---|
| `button` | a key that never types: "f13" to "f24", "f1" to "f12", "pause", "scrolllock", "insert", "menu", "home", "end", "printscreen", "compose", "playpause", "mute", "ok", "select", "voice", a key's number, or "" | `""` | The key that is the one button, everywhere: a key that never types. Empty: the usual ones (the button on the header, a mouse's left button, a small pad's keys) |
| `button_press` | "next", "ok", "back", "menu" or "none" | `"next"` | What a press of the button does. ok chooses, next moves on, back goes back, menu opens the menu, none does nothing |
| `button_double` | "none", "ok", "next", "back" or "menu" | `"none"` | What two quick presses do, as for a press. none: a press acts at once, not waiting for a second |
| `button_hold` | "talk", "ok", "next", "back", "menu" or "none" | `"talk"` | What a long hold does, as for a press, or talk: push to talk. One gesture must move on and one must choose; Allow once always takes a whole hold |
| `keypad` | six keys, such as "a b c volumedown volumeup mute", or "" | `""` | What a small USB pad with three keys and a knob sends: its left, middle and right keys, then the knob turned anticlockwise, turned clockwise and pressed. Empty: f13 to f18, which sudo lantern keypad gives it |
| `keypad_left` | "back", "home", "talk", "menu", "ok", "next" or "none" | `"back"` | What the pad's left key does. home goes to the home screen's widgets and back to the chat, talk is push to talk while it is held, and the rest are as for the button |
| `keypad_middle` | "home", "back", "talk", "menu", "ok", "next" or "none" | `"home"` | What the pad's middle key does, as for the left |
| `keypad_right` | "talk", "home", "back", "menu", "ok", "next" or "none" | `"talk"` | What the pad's right key does, as for the left |

#### The one button's gestures

The one button ([native-ui.md](native-ui.md)) has three gestures: a press, two
quick presses (the second within 0.3 s of letting go of the first), and a hold (0.4 s). Each does
one of five things, and what that means depends on where you are:

| | Chat | Home screen | A mini app | Menu and chats | A question | An approval |
|---|---|---|---|---|---|---|
| `ok` | The menu | Opens the app in focus; on a widget, goes to its app or to the apps | Works the control in focus | Chooses | Answers | Answers; Allow once then waits for a hold |
| `next` | The menu | The next page or app, and round | The next control | The next row | The next choice | The next choice |
| `back` | Stops the reply; on a new chat, the earlier one; otherwise the home screen | From the apps to the widgets | Back to the home screen | Back a step | Nothing | Deny |
| `menu` | The menu | Settings | Settings | The next row | The next choice | The next choice |
| `talk` (hold only) | Push to talk | Push to talk; on an app other than Hermes, opens it | Works the control in focus | Chooses | The answering hold | The answering hold |
| `none` | Nothing | Nothing | Nothing | Nothing | Nothing | Nothing |

A picture shown whole closes with any of them but `none`. As it comes, a press moves on and a hold talks (and chooses in a list). For a pad where a press
cancels, two presses are OK and a hold opens the menu:

```toml
[keys]
button = "f13"          # the key the pad sends; one that never types
button_press = "back"
button_double = "ok"
button_hold = "menu"
```

With `button_double` set, a single press waits 0.3 s to see whether a second follows; with it
`"none"`, a press acts at once.

**Allow once is never one gesture.** An approval starts on Deny, so something must move the
focus across first. Then a whole hold answers: one second, with a ring filling on the choice. If
`button_hold` is `ok` or `talk`, that hold is the hold itself; if `ok` is on a press or two
presses, choosing Allow once turns it into **Hold to allow** and waits five seconds for that hold,
and anything else lets it go. A stray press or hold on a new card can only ever deny.

**The button cannot be locked out.** One gesture must move through a list (`next` or `menu`) and
one must choose (`ok`, or `talk` on the hold); the menu's own **Back** rows lead out of every
page. A change that would break that is refused, whoever makes it (`lantern config`, the menu, or
Hermes), and a file edited by hand that breaks it gives the three their defaults, with a warning in
`lantern config check`.

Space and Enter, with nothing typed, keep a tap (the picture just sent) and a hold (push to
talk), whatever the button does. A one-key USB pad usually shows up as a whole keyboard: set it to
send a key that never types, such as F13, and put that in `button`.

#### A keypad with a knob

A small USB pad with three keys and a knob (sold as a macro keypad; `lsusb` shows `1189:8890`) works
the whole desk. Plug it in and give its controls keys of their own, once: they are kept in the pad.

```sh
sudo lantern keypad
```

As they are sold, every control may send the same letter, and nothing on the desk can tell them apart
until this is done. It writes over what the pad sent before, which cannot be read back. A pad never
types on the desk, whatever it sends.

It also sets the lights under the keys, which run through their colours as sold, to stay dark until a
key is pressed and then light it. To change only the lights:

```sh
sudo lantern keypad --lights press     # or rainbow, or off
```

Those three are all the pad can do by itself. It chooses the colours, and the desk cannot light one key
or show something with them: that would take other firmware in the pad.

| | Home screen | A mini app | Hermes | Menu and chats | An approval |
|---|---|---|---|---|---|
| Turn the knob | Along the widgets, then from app to app | Its slider, or from control to control ([more](apps.md#getting-around)) | Scrolls | Moves | Moves between Deny and Allow once |
| Press the knob | Opens the app in focus; on a widget, goes to its app or to the apps | Works its button, or the control in focus | The menu | Chooses | Answers Deny; Allow once needs the whole hold |
| Left key (`back`) | From the apps to the widgets | Back to the home screen | Stops the reply, or goes to the home screen | Back a step | Deny |
| Middle key (`home`) | From the widgets to the apps, and back | The widgets | The widgets | The widgets | Nothing |
| Right key (`talk`) | Hold to talk to Hermes | Hold to talk to Hermes | Hold to talk | Hold: chooses | The answering hold |

The rules are the button's: the first touch of a resting desk only wakes it, but a turn of the knob on
a dimmed home screen also moves along it, as a swipe does; an approval starts on Deny; and nothing but
a hold of one whole second allows. The knob does nothing while it, or a key, is held down, so pressing
it cannot also move the choice.

For a pad that already sends keys of its own, `keypad` names all six: the left, middle and right keys,
then the knob turned anticlockwise, turned clockwise and pressed. Letters and digits are fine there,
and `wheelup` and `wheeldown` for a knob that scrolls:

```toml
[keys]
keypad = "a b c volumedown volumeup mute"
keypad_right = "menu"
```

### `[display]`

The panel. Read as the screen starts: sudo systemctl restart lantern-screen.

| Setting | Takes | Default | What it does |
|---|---|---|---|
| `touch_calibration` | six numbers, or [] | `not set` | Six numbers lining the touch panel up with the picture, from Line up the stylus in the screen's menu. [] or not set: not calibrated |
| `display_fb` (file only) | a framebuffer's driver name or device, or "" | `""` | Which framebuffer is the panel: a driver's name such as fb_ili9341, or a device such as /dev/fb1. Empty: found by itself |
| `display_touch` (file only) | a device, a device's name, "off", or "" | `""` | The touch panel: a device such as /dev/input/event0, its name, or off. Empty: found by itself |
| `display_keys` (file only) | "" or "off" | `""` | off: read no keyboards, mice or buttons. Empty: every one plugged in |
| `display_keymap` (file only) | "", "gb" or "us" | `""` | The keyboard's layout for typing. Empty: the Pi's own, else us |
| `display_backlight` (file only) | a name in /sys/class/backlight, "none", or "" | `""` | The backlight the screen switches off as it sleeps: a name in /sys/class/backlight, or none to draw a black screen instead. Empty: the panel's own, found by itself |

### `[hermes]`

What the desk offers Hermes.

| Setting | Takes | Default | What it does |
|---|---|---|---|
| `hermes_tools` | true or false | `true` | Offer the desk to Hermes as an MCP server, so Hermes can set the home screen's widgets and the desk's colours |
| `hermes_screenshots` (file only) | true or false | `false` | Let Hermes see a picture of the screen when it asks (look_at_screen). Never of the home screen, while the desk is set up, resting or off, or while you type; the screen says so each time. Only this file can turn it on |

### Letting Hermes see the screen

With `hermes_screenshots = true` in the file, Hermes's `look_at_screen` tool gets a picture (PNG)
of what the screen shows, so it can check how a look or a reply comes out. It is off unless you
turn it on, and only the file can: not the screen's Settings, and nothing Hermes can reach.

Even when it is on, the desk says no:

- on the home screen or in one of your apps, which are yours, not Hermes's;
- while the desk is being set up, or shows a pairing code;
- while the screen is resting or dark (nobody is looking, so there is nothing to check);
- while something is typed and not sent, or a voice message is being recorded;
- more than once every 10 seconds.

Each picture puts "Hermes looked at the screen." on the screen for a few seconds and a line in the
service's log (`journalctl -u lantern`). The desk never writes it to disk. Where it goes after
that is up to Hermes: its MCP client keeps the picture in its image cache
(`~/.hermes/cache/images/` on the Hermes machine, cleared after a day), and the model sees it
through its vision tool, which sends it to whichever vision model Hermes is set up with. Anything
on the screen at that moment is in it, so leave this off if the desk shows things you would not
paste into a chat with Hermes.

## What Hermes may change

The desk is one of Hermes's MCP servers (`hermes_tools`), so you can ask Hermes, by voice or by
typing, to do what you could do on the desk's keyboard:

| Ask for | Hermes's tool | What happens |
|---|---|---|
| "Lock the desk", "turn the screen off" | `lock_screen` | The home screen (or, with `screen_off`, a dark screen) at once. Only you end it, with a touch or a key: no tool takes it away. A question or an approval for you still shows |
| "A new chat", "go back to yesterday's chat" | `new_chat`, `list_chats`, `open_chat` | As Ctrl+N and Ctrl+O. It waits for the reply Hermes is writing, so that reply is not cut off |
| "Bigger text", "the light theme", "the ember look", "dim it after a minute" | `change_settings` | The settings below, checked as `lantern config set` checks them, written to `settings.toml` like any other change. The answer gives each value before, so "put it back" sets exactly that again |
| "Talk a bit faster", "try another voice" | `change_settings`, `list_voices`, `change_voice` | The speed is the desk's own setting. The voice is Hermes's (`tts` in its config.yaml): the desk changes only that one value, to a voice on its own short list for the speech model you chose |
| "A different font" | `list_fonts`, `install_font` | A typeface from [a few trusted places](#looks-colours-and-typefaces), then the setting that shows it |
| "Back to how it was out of the box" | `restore_defaults` | Named settings, or all of them, back to the desk's own defaults: their lines in `settings.toml` are commented out, so the shipped values apply again. All of them also drops the colours Hermes chose. This undoes your own choices too |
| Widgets, colours, a notice | `put_widget`, `set_theme`, `show_notice` and the rest | As before: [looks](#looks-colours-and-typefaces) and the home screen's widgets |

Each change shows on the screen for a few seconds ("Hermes changed text size, theme.") and in
the service's log. `desk_status` tells Hermes each setting it may change, what it takes, its
value now and its default.

The settings Hermes may change: `text_size`, `theme`, `colours`, `accent`, `font`,
`speech_volume`, `speech_speed`, `read_aloud`, `brightness`, `dim_after_s`, `off_after_s`,
`quiet_start`, `quiet_end`, `off_during_quiet`, `widget_pages`, `motion`, `touch_keyboard`, `default_profile`,
`new_chat_after_s`,
`conversations`, `short_replies`, `short_reply_words`, and what the button's
gestures do (`button_press`, `button_double`, `button_hold`). It can also add a
typeface from a few trusted places (`list_fonts`, `install_font`; [typefaces](#looks-colours-and-typefaces)).

**What stays yours.** Hermes can reach your email and the rest of your life, so the desk keeps a
few things out of its reach. The service enforces these, whatever a tool is sent, and Hermes is
told the reason when it tries:

- **The lock.** Hermes can lock the desk but never unlock it, and never change `lock_after_s`.
  (Hermes can make the desk rest sooner with `dim_after_s`, never later than
  `lock_after_s`.) The lock is a clock and widgets, not a password: see [the lock](#secrets).
- **Approvals.** No tool answers one, and `button`, the key that answers them, is
  yours. Hermes may change what the button's gestures do, but Allow once takes a
  whole hold of the button whatever they are, and a change that would leave the button stuck is
  refused. Approvals from the desk are "once" or "deny" in any case.
- **Its own reach.** `hermes_tools` and `hermes_screenshots` are yours; the second only in this
  file.
- **The wake word.** `wake_word` and `wake_sensitivity` decide when the microphone is open.
- **What is playing.** `now_playing` decides whether the room can see it.
- **Voice.** `stt_model`, `stt_providers` and `stt_language` decide where your voice goes.
- **The hardware.** `mic`, `speaker`, `touch_calibration` and every `display_*` setting.
- **The speech model.** Which company turns replies into speech, and what it costs, is yours: Hermes
  can only choose among that model's voices.
- **Secrets.** The sign-in, the OpenRouter key and the Spotify sign-in never cross to Hermes: no tool reads them and
  `desk_status` does not include them.
- **The machine.** No tool reaches SSH, the network, Tailscale, packages, `sudo` or a shell. The
  service runs as its own account, which has none of them.

## The desk's own configuration

`config.json`, beside the desk's other files, holds what the desk needs before it can reach
Hermes. It is not for editing by hand:

| Key | What | Change it with |
|---|---|---|
| `url` | The Hermes dashboard's address | `lantern setup <address>`. A bare name is enough; the desk tries `https://` and `http://...:9119` and keeps what answers |
| `name` | The desk's name, shown in Settings. Empty: the machine's host name | `lantern setup <address> --name Desk` |

## Secrets

The sign-in, the OpenRouter key and the Spotify sign-in are the only secrets, and each has one way in:

- **The Hermes password** is typed by the person: `lantern setup` and `lantern signin` ask for it
  without showing it, or the screen's sign-in, or `lantern pair` from a phone. With
  `--forget-password` it is not kept. It is kept, if at all, only in `credentials.json` (0600).
- **The OpenRouter key** goes in through `lantern stt-key`, which reads it from the terminal or
  standard input, never the command line, so it stays out of the shell's history and `ps`.
  `lantern stt-key --clear` removes it.
- **The Spotify sign-in** (optional) is made by `lantern spotify` and kept in `spotify.json`
  (0600). It can see what is playing and nothing else. `lantern spotify --clear` removes it.
- **Your Home Assistant's address and token** (optional, for [mini apps](apps.md)) go in with
  `lantern home-assistant` and are kept in `home-assistant.json` (0600). The token is sent to that address and
  nowhere else. `lantern home-assistant --clear` removes them.

None is ever in `settings.toml` or `config.json`, never crosses the local API to a screen, and
is never logged. `lantern config` cannot read or change any of them.

**The home screen is not a lock.** The desk goes to it after `lock_after_s`, and it has no password: anyone
at the desk can open Hermes, or [an app and press its buttons](apps.md#who-can-use-it). Everything on this page needs a shell on the desk as its admin, so what protects it is
SSH: keep SSH to your own keys, and consider `install.sh --lock-ssh`, which leaves only
Tailscale SSH.

## Running `lantern` on the desk

On the desk, `lantern` is a small wrapper (`/usr/local/bin/lantern`) that runs each command as
the service's own account, `lantern`, through `sudo`. So it works for the admin account you set
up in Raspberry Pi Imager, over SSH, and for nobody else. `lantern talk` runs as
the screen's account, `kiosk`, instead, which can draw and record but cannot read the
sign-in or the OpenRouter key.

On a development machine there is no wrapper: `.venv/bin/lantern`, with `LANTERN_HOME` pointing
at the directory below.

## Where things are kept

| File | What | Changed by |
|---|---|---|
| `/etc/lantern/settings.toml` | [Every setting](#every-setting). Mode 0644 | you, an agent, `lantern config`, `lantern bot`, `lantern stt-model`, the screen |
| `/etc/lantern/themes/` | [Looks](#looks-colours-and-typefaces), one `NAME.toml` each | you, an agent |
| `/etc/lantern/fonts/` | [Typefaces](#looks-colours-and-typefaces), a folder for each family | you, an agent, Hermes |
| `/etc/lantern/widgets/` | [Your own widgets](widgets.md), one `NAME.json` each | you, an agent |
| `/etc/lantern/apps/` | [Your own mini apps](apps.md), one `NAME.json` each | you, an agent |
| `config.json` | The Hermes address and the desk's name | `lantern setup` |
| `credentials.json` | The signed-in session and, if you chose to keep it, the password. Mode 0600 | `lantern setup`, `lantern signin`, `lantern signout`, the screen's sign-in |
| `openrouter-key` | The key for voice messages. Mode 0600; only the service reads it | `lantern stt-key` |
| `spotify.json` | The Spotify app's Client ID and the desk's sign-in, for what is playing. Mode 0600; only the service reads it | `lantern spotify` |
| `state.json` | Which chat was open, so a restart comes back to it | the service |
| `theme.json`, `widgets.json` | The colours (over the look) and home-screen widgets Hermes chose through its tools | Hermes, the screen's Reset, choosing or editing a look |
| `widget-days.json` | The numbers widgets chart over days: each one's first and last value on each of the last 30 days | the service |
| `lantern.sock` | The local socket the `lantern` command talks to. Mode 0600 | the service |

All but the first four are in `/var/lib/lantern` on the desk (owned by `lantern`, mode 0700),
`$LANTERN_HOME` when that is set, else `~/.config/lantern`. Every file is written whole and then
swapped in, so a power cut never leaves half a file.

## Install options

`install.sh` sets up what the operating system does; run it again with different options to
change them. The header of `device/install.sh` describes each.

| Option | What |
|---|---|
| `--overlay LINE` | A `config.txt` line for the panel's driver, once per line ([small-display.md](small-display.md)). Kept on later runs unless given new ones |
| `--no-tailscale` | Leave Tailscale out, for a Hermes on the home network or behind your own https address |
| `--lock-ssh` | Turn OpenSSH off once Tailscale SSH works |
| `--yes` | Do not ask before each step |

## Environment variables

For development and the service's own units; none of these is needed on a desk set up with the
installer.

| Variable | What |
|---|---|
| `LANTERN_HOME` | The directory for the desk's state, instead of the usual one |
| `LANTERN_CONFIG` | The directory for `settings.toml`, instead of `/etc/lantern` (or `LANTERN_HOME`) |
| `LANTERN_PASSWORD` | The password for `lantern signin`, instead of asking (scripts and tests only) |
| `LANTERN_URL_FILE` | Where the service writes this boot's screen address, and the screen reads it |
| `LANTERN_PAIR_PORT` | The port for setting up from a phone (default 8766) |
| `LANTERN_OPENROUTER_URL` | A stand-in for OpenRouter, for tests. Only the service's own environment can set it, so no client can send the key elsewhere |
| `LANTERN_SPOTIFY_ACCOUNTS_URL`, `LANTERN_SPOTIFY_API_URL` | Stand-ins for Spotify, for tests, with the same limit |

## Setting the desk up for someone

For a coding agent with a shell on the desk. Work through it with the person, show them what each
command printed, and ask rather than guess.

1. **Look.** `lantern status`, `lantern doctor`, `lantern config` and `lantern bot`. If the state
   is not `ready`, sort that out first ([small-display.md](small-display.md) or the
   [README](../README.md#set-it-up)).
2. **Ask what they want**, offering the current value as the default. The usual questions:
   - Which bot should the desk talk to? (`lantern bot` lists them.)
   - After how long a quiet spell should it start a new chat (`new_chat_after_s`, 4 hours now),
     or never?
   - How big should the text be, and dark, light or following the time of day?
   - Which colours: one of the desk's looks, or their own (write it in `/etc/lantern/themes/`)?
     A typeface they prefer?
   - Which highlight colour? How long before it rests on the clock, and before it switches off?
     When are their quiet hours? Is there a key they want as the one button?
   - Is there a speaker, and should replies be read aloud on it, and how loud?
3. **Change it** with `lantern bot` and `lantern config set` (several keys at once), or by editing
   `/etc/lantern/settings.toml` with `sudoedit`, keeping its comments. Show what changed.
4. **Check** with `lantern config check` that nothing is wrong, and with `lantern config` that
   every value is what they asked for. Restart the screen (`sudo systemctl
   restart lantern-screen`) if you changed `[display]`.

Never:

- ask for the Hermes password or the OpenRouter key in the chat, or put either on a command line
  or in a file yourself. Run `lantern signin` or `lantern stt-key` and let the person type it;
- edit `credentials.json`, `openrouter-key`, `spotify.json` or `state.json`;
- change anything on the Hermes side (its configuration, sign-in or network) to make the desk
  work; tell the person instead;
- send messages in the person's chats to test the desk, unless they ask you to.
