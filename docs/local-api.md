# The local API

`lantern run` holds the one connection to Hermes. The desk's screen (`lantern-screen`, in `screen/`)
and the `lantern` command talk to it through this API. It is the same protocol over two transports:

| Transport | Where | Who |
|---|---|---|
| WebSocket | `ws://127.0.0.1:8765/ws` | The screen. Gated by a per-boot token (below) |
| Unix socket | `$LANTERN_HOME/lantern.sock`, mode 0600, one JSON object per line | `lantern status`, `send`, `chat` and scripts |

The screen reads the token from the start address the service writes for its account
(`/run/lantern/start-url`), draws what the events describe, and sends what is done on it as
operations. A few operations here (`react`, `link.preview`, `chat.compact`) have no control on the
screen today.

Nothing here carries a password, a Hermes token or the OpenRouter key used for voice. The service
never listens on a network interface.

## HTTP on 127.0.0.1:8765

| Path | What |
|---|---|
| `GET /ws` | The WebSocket |
| `GET /media/<id>` | A picture, audio or file the agent sent, fetched from Hermes. Audio honours `Range` |
| `GET /proxy/image?url=<https url>` | A remote image (a Markdown image, a link card's picture or favicon). Only `http` and `https`; private, loopback, link-local and tailnet addresses are refused; 10 MB and 10 s at most; image types only |
| `GET /avatar/<profile>` | The profile's avatar, or 404 when it has none |

Every path needs the token, as `?t=<token>`; without it the answer is 403. It is made fresh at every
start. `lantern run --dev` uses the fixed token `dev`.

## Messages

Every message is a JSON object. The service sends events (`type`); the client sends operations
(`op`). Add `"req": "<anything>"` to an operation to get exactly one answer:

```json
{"type": "result", "req": "r7", "ok": true, ...}
{"type": "result", "req": "r7", "ok": false, "error": "A sentence a person can read."}
```

Without `req`, a success is silent and a failure still comes back as a `result` with `req: null`.

### Shapes

```text
Profile  {name, display_name, is_default, avatar: "/avatar/<name>" | null,
          main: {id, preview, last_active, message_count} | null}
View     {profile, session_id, kind: "main" | "session", title, messages: [Message], has_more,
          fresh?: true, earlier?: Earlier}
Earlier  {session_id, kind: "main" | "session", title, preview, last_active}
Message  {id, role: "user" | "assistant", text, ts, media: [Media],
          interim?: true, voice?: true, error?: "...", command?: "/usage",
          reactions?: [{emoji, author: "you" | "hermes"}]}
Media    {id, kind: "image" | "audio" | "file", name, mime, size?, url: "/media/<id>",
          link?: "<the Hermes dashboard download address, for a phone>"}
Turn     {id, started, text, status, tools: [Tool]}
Tool     {id, name, label, state: "running" | "done" | "failed", progress?: 0..1, duration_s?}
Prompt   {id, kind: "approval" | "clarify", title, text, command?,
          choices: [{id, label}], free_text}
Session  {id, title, preview, source, last_active, message_count, is_main}
```

`text` is Markdown with `MEDIA:` tags already taken out; what they pointed at is in `media`.
`ts`, `started` and `last_active` are Unix seconds. A `Message` id is stable, so an event with
an id the client already shows replaces it.

A `Session`'s `is_main` is true only for its profile's main chat as it is now. An earlier main chat
(one set aside after a quiet spell, below) has `is_main: false` and the title `Earlier chat`.

### A new chat after a quiet spell

After `new_chat_after_s` (4 hours unless set) with nothing new in the open chat and nothing done
with it on any screen, the service shows a fresh view: `fresh: true`, `kind: "main"`, an empty
`session_id` and no messages. A turn in progress, a prompt waiting for an answer or a voice
message being recorded holds it off. The whole quiet spell counts, so a desk left overnight
starts the day with a new chat.

Nothing is made in Hermes until the first message. `send` (or a voice message, or a command that
sends a turn) then makes the profile's new main chat, a hidden session titled "Bot Chat" as
Hermes's own apps make after a long break, and a `view` with its `session_id` arrives before the
`message`. Until then the phone and computer still have the earlier chat, and if one of them adds
to it, the desk opens it again.

`earlier` is the chat that was open before. `chat.open` with its `session_id` goes back to it, and
the quiet spell counts again from then. `sessions.list` with `main: true` lists the profile's main
chats, this one first, for a screen without side chats. `chat.new` with `main: true` shows a fresh
view at once, as `/new` does while `conversations` is off. With `new_chat_after_s` at 0 the desk
never does this by itself.

### The first message: `hello`

Sent on connecting, and again whenever everything changed (a new Hermes address, signing in or
out):

```json
{"type": "hello", "version": 2,
 "state": "ready", "error": "", "detail": "",
 "server": {"url": "https://hermes.example.ts.net", "version": "0.22.5"},
 "device": {"name": "Desk"},
 "account": {"username": "ada", "remembered": true},
 "profiles": [Profile],
 "view": View,
 "turn": Turn | null,
 "prompt": Prompt | null,
 "settings": {...},
 "voice": {"available": true, "error": ""},
 "pairing": Pairing | null,
 "features": {"commands": true, "compact": true, "profiles": true, "speech": true},
 "widgets": [Widget], "apps": [App], "theme": Theme, "mcp": McpStatus,
 "music": Music | null,
 "hermes": {"reactions_seen": true | false | null},
 "dev": false}
```

`voice.available` says whether the service can turn speech into text (it has an OpenRouter key);
when it cannot, `error` says what to do, in a sentence.

`widgets` are the home screen's, in the order to show them: first the owner's, from files in `widgets/`
beside `settings.toml` ([widgets.md](widgets.md)), then those Hermes set through the desk's MCP tools
(`src/lantern/widgets.py` has the format). The id of one from a file starts with `file-`, which Hermes may not
use; Hermes is never told of them. A file that cannot be used is a `text` widget saying what is wrong with it.
A fetched widget's `from` is the site's name only: the whole address never reaches a screen. Each is `{id, type: clock|weather|stat|text|list|progress|image|system|custom, title, size: small|wide,
zone?, latitude?, longitude?, units?, data, updated, from?, error?, stale?, style?: {accent?,
background?}, app?}`. `app` is the mini app a tap on it opens, from the owner's file only. `style` is the widget's own colours, already worked out by the service: the look's
for its type, then for its id, then those Hermes gave it; each checked to read (the background
stays dark). A `custom` widget is one laid out from parts by Hermes or a file (`src/lantern/parts.py`): it carries `parts`
instead of `data`, each value already filled in, so a screen only draws them (a chart over days, and a change today, are worked out by the service):
`text {text, tone, size?, icon?}`, `stat {value, unit?, caption?, trend?, tone, icon?}`,
`progress {value: 0 to 1, label?, note?, tone}`, `chart {kind: line|bars, points: [0 to 1], caption?, tone}`,
`list {items: [{text, detail?, meta?}], empty}`, `pixels {cols, rows, colours, cells}`, `divider`, and
`columns {columns: [[part]]}`, never nested. `tone` is `normal|muted|accent|good|warn|bad` and `icon` a name from
`parts.ICONS`. A screen leaves out a part it does not know. `theme` is
`{from?, preset?, accent?, on_accent?, background?, aura?: {idle?, working?, waiting?}, widgets?}` (colours as
`#rrggbb`; `{}` is the desk's own look). It is the look `colours` names in settings.toml
(`from: "settings"`), or the colours Hermes chose over it (`from: "hermes"`); whichever was chosen
last wins, and `theme.reset` takes Hermes's away. `mcp` is the desk's standing with Hermes as an MCP server:
`{state: off|registering|connected|unreachable|error, url, error, calls, tools?}`.

`apps` are the owner's mini apps, from files in `apps/` beside `settings.toml` ([apps.md](apps.md)), each
`{id, title, icon, style?}`, in the order to show them. The screen puts its own two, Hermes and Settings,
before and after them (`hermes` and `settings` are ids no file may have). Hermes is never told of them. A file
that cannot be used is an app whose one part says what is wrong with it.

`music` is what is playing on Spotify, `{kind: track|episode, title, by, art}`, or null: nothing is
playing, `now_playing` is off, the desk is not signed in to Spotify, or no screen shows `lock`. The
service asks Spotify only while one does. `by` is the artists or the podcast, `art` a
`/proxy/image` path or null. A screen that shows it follows Spotify's design guidelines: the
artwork whole and unaltered with 4 px corners, and Spotify's mark beside it. Lantern's
shows `title` and `by` only when there is no artwork to show.

`features` says what the connected Hermes can do for the desk. Everything is true until Hermes
shows otherwise (an older release without commands, compaction, profiles or speech), and a
`features` event follows any change. The screen hides what is false.

`state` is one of:

| State | Meaning | What the screen offers |
|---|---|---|
| `setup` | No Hermes address yet | The address form (`setup`) |
| `signin` | Hermes wants a username and password | The sign-in form (`signin`) |
| `connecting` | Reaching Hermes | The last chat, read-only, with a progress line |
| `offline` | Cannot reach Hermes; retrying. `error` says why in a sentence, `detail` is technical | The last chat, read-only, with the reason and Retry |
| `ready` | Connected | Everything |

### Events

| Event | Fields | Meaning |
|---|---|---|
| `link` | `state`, `error`, `detail`, `retry_in?` | The connection state changed. `retry_in` is seconds until the next attempt |
| `profiles` | `profiles` | The profile list or a main chat's preview changed |
| `title` | `session_id`, `title` | Hermes named the open side chat. Update the header; the messages are unchanged |
| `view` | `view` | A different chat is open, or the open one was reloaded (new, compacted, changed elsewhere) |
| `message` | `message` | Add this message, or replace the one with the same id |
| `turn.start` | `turn` | Hermes began working in the open chat |
| `turn.delta` | `text` | The reply so far. **Cumulative**: replace, never append |
| `turn.activity` | `status`, `tools` | What Hermes is doing. `status` is a short phrase or empty |
| `turn.end` | `outcome` (`success`, `failure`, `cancelled`), `error?` | The turn is over. The finished reply has already arrived as a `message` |
| `prompt` | `prompt` | Hermes needs an answer (an approval or a question) |
| `prompt.close` | `id` | That prompt was answered or withdrawn |
| `attention` | `profile`, `session_id`, `preview` | A new message arrived in a main chat the screen is not showing (a routine, your phone). Wakes the screen outside quiet hours |
| `notice` | `text`, `level` (`info`, `warning`, `error`), `ttl_s` | A short message to show for a while |
| `lock` | `off` | Hermes asked for the home screen (`lock_screen`): show it now, or with `off` switch the screen off (a screen that cannot shows its home screen). Only a person's touch or key ends it, not anything that arrives meanwhile, though a question or an approval for them still shows |
| `settings` | `settings` | Settings changed |
| `speech.start` | `id`, `message_id`, `sample_rate` | Spoken audio follows as binary frames: signed 16-bit little-endian mono PCM. With `read_aloud` it can come while the reply is still being written, before its `message` (whose `id` is this `message_id`), and quiet spells between sentences are normal |
| `speech.end` | `id`, `reason` (`done`, `stopped`, `error`), `error?` | No more audio for that `id` |
| `hermes` | `hermes` | Settings of Hermes's that matter to the desk: `reactions_seen` (whether the model hears about reactions) |
| `widgets` | `widgets` | The home screen's widgets changed (Hermes set them, a widget file changed, or new values arrived) |
| `apps` | `apps` | The owner's app files changed |
| `app` | `app` | The open app changed: `{id, rev, title, icon, style?, parts, error?}`, or null when its file has gone ([below](#mini-apps)) |
| `music` | `music` | What is playing changed (null: nothing to show) |
| `theme` | `theme` | The desk's colours changed: Hermes chose some, a reset took them away, or the look in settings.toml changed |
| `mcp` | `mcp` | The desk's standing with Hermes as an MCP server changed |
| `features` | `features` | What the connected Hermes can do changed (an older Hermes showed it lacks something). The screen hides what is false |
| `speech.clip` | `id`, `message_id`, `url` | The whole reply as one clip (`/media/<id>`), for a Hermes voice that cannot stream; play it instead of PCM frames. `speech.end` follows straight away |
| `voice` | `id`, `state`, `text?`, `message_id?`, `error?` | Where a voice message is (below). `state` is `listening`, `transcribing`, `transcript` (with `text` and the `message_id` it was sent as), `cancelled` or `error` (with `error`, a sentence) |
| `capture` | `id` | Hermes asked to see the screen ([below](#hermes-looking-at-the-screen)). Sent only to a client that said `capture.able`, and only after the service's own checks. Answer with `capture.done` |

A turn reads `turn.start` → (`turn.delta` | `turn.activity` | `prompt`)* → `message` → `turn.end`.
Commentary before the answer arrives as a `message` with `interim: true`.

### Operations

| Op | Fields | Result | Does |
|---|---|---|---|
| `send` | `text`, `length?` (`full`) | `id` | Send a message in the open chat. With `short_replies` on, the message carries a short note asking Hermes for a brief but complete answer (the shared chat itself is never changed, so other clients answer as before). From a client that said `screen.size`, the note gives Hermes a budget in words that fits that screen (or `short_reply_words`); `length: full` asks for the full answer this time |
| `react` | `message_id`, `emoji` (null clears) | `reactions` | Your emoji on a message, stored in Hermes (`message.react`); the same emoji again takes it back. Hermes tells the model on its next turn when its `display.message_reactions` is on |
| `expand` | `message_id` | `id` | Ask for the full version of one of Hermes's replies (shown as "Longer answer, please") |
| `reactions.enable` | | | Turn on Hermes's `display.message_reactions`, so the model hears about reactions |
| `stop` | | | Stop the turn in progress |
| `chat.open` | `profile`, `session_id?` | `view` | Open a chat; without `session_id`, that profile's main chat (created if it has none) |
| `chat.new` | `profile?`, `main?` | `view` | Start a new side chat on the profile (default: the open one). With `main: true`, a fresh view instead: the profile's next main chat, made by the first message ([above](#a-new-chat-after-a-quiet-spell)) |
| `chat.compact` | | | Ask Hermes to compact the open chat; a `view` follows |
| `history.more` | | `messages`, `has_more` | Older messages of the open chat, oldest first, to put above the current ones |
| `sessions.list` | `profile`, `query?`, `limit?`, `offset?`, `main?` | `sessions` | Conversations on a profile, most recent first. Automation (cron and the like) is left out. With `main: true`, only its main chats: the one it has now, then earlier ones |
| `answer` | `id`, `choice?` or `text?` | | Answer a prompt. Approvals accept only `once` and `deny` |
| `commands.list` | | `commands` | Hermes's slash commands for the open chat's profile, as `{name, description, args, options?}` (`args`: null, `text`, `options` or `mixed`). Commands Hermes's own apps keep out of their menus (terminal-only, settings, hidden) are left out. The desk's own `/new` and `/stop` come first. `/new` starts a side chat when conversations are on, and otherwise a fresh view of the main chat |
| `command` | `text` (`/name arg`) | `output?`, `prefill?`, `notice?`, `sent?`, `view?` | Run a command. Output also arrives as a `message` with `command` set. A command that expands into a prompt is sent as a turn (the screen shows the command, Hermes gets the expansion) and answers `sent`. `prefill` is text for the message box |
| `link.preview` | `url` | `preview` | `{url, title, description, site, favicon, image}`; the pictures are `/proxy/image` paths or null |
| `speak` | `message_id` | `id` | Read a message aloud; `speech.*` events follow |
| `speak.stop` | | | Stop speaking |
| `settings.set` | `changes` | `settings` | Change settings (keys below), and `colours`, the look. Values that will not do are dropped and the rest kept; when none will do, it is refused with what each takes, in a sentence a screen can show |
| `settings.describe` | | `sections`, `settings` | Every setting in `settings.toml`, with what it takes and its choices, for a settings screen ([below](#a-settings-screen)) |
| `settings.reset` | `keys`, or `all: true` | `settings` | Settings back to their defaults: their lines in `settings.toml` are commented out again, so the shipped values apply. `all` is every setting a screen may change except `touch_calibration`, and it also takes Hermes's colours away |
| `screen` | `view` (`chat`, `lock` or `app`) | | What the screen shows: Hermes, the home screen (`lock`, its older name) or a mini app, so Hermes's `desk_status` can say, and `look_at_screen` never sees the last two |
| `app.open` | `id` | `app` | Open a mini app. The service fetches what it shows until it is closed, another is opened, or this client goes. One is open at a time |
| `app.close` | | | Nobody is looking at it now |
| `app.do` | `id`, `rev`, `control`, `value?` | `open?` | Someone worked a control of the open app ([below](#mini-apps)). `open: "hermes"` says Hermes was asked something, so show the chat |
| `widgets.shown` | `draws` (types), `shown` (ids), `cut` (ids) | The types of widget this screen can draw, those its home screen has room for (with `widget_pages`, all it can draw: each has a page), and those it had to shorten; sent after `hello` and when it changes. Hermes is told, and a type the screen cannot draw is refused |
| `widgets.clear` | | Remove every home-screen widget Hermes set. Those from files stay |
| `music.check` | | | Look at the Spotify sign-in again (`lantern spotify` sends this after changing it) |
| `theme.reset` | | Takes Hermes's colours away, back to the look in settings.toml |
| `mcp.retry` | | `mcp` | Offer the desk to Hermes again (after it could not reach it) |
| `setup.check` | `url` | `url`, `version`, `tried`, `insecure` | Check what was typed before saving it. The service repairs typos (`https//`, a missing scheme, a pasted dashboard route), tries every likely address at once, and answers with the likeliest one that a Hermes dashboard answers on (`url` is null when none does). `insecure` is true for plain `http` outside this network or tailnet |
| `setup` | `url` | | Set the Hermes address, after the same checks as `setup.check`. When nothing answers yet, the likeliest address is kept and tried again |
| `signin` | `username`, `password`, `remember` | | Sign in. With `remember`, the password is kept to sign in again by itself |
| `signout` | | | Forget the session and any saved password |
| `retry` | | | Try to connect now instead of waiting |
| `status` | | `status` | The `hello` snapshot again |
| `alive` | | | The screen is responsive. It says so every 10 s |
| `voice.start` | `interrupt?`, `answer?` | `id` | Begin a voice message. `interrupt: true` says it was begun over a reply. Any reading out stops at once; a reply still being written, or not begun, is stopped only when something has been said, and otherwise goes on in silence. The message is sent once the reply has ended. If only "stop" (or the like) was said, nothing is sent and the message ends as `cancelled`. Otherwise refused while Hermes is answering. Refused while not `ready`, or without an OpenRouter key. `answer` is the id of the open question (a `clarify` prompt, never an `approval`, which is refused): what is said answers it, as one of its choices or, where it has `free_text`, in the words themselves. `interrupt` is then ignored, a live turn is no reason to refuse, and `voice.end` gives an empty `message_id`. A newer one cancels an older one |
| `voice.audio` | `id`, `pcm` | | Some of the recording: base64 of signed 16-bit little-endian mono PCM at 16 kHz, at most 64 KB of base64 a message and 60 s in all |
| `voice.end` | `id` | `text`, `message_id` | The recording is finished. The service turns it into text and sends that in the open chat, exactly as if it had been typed by the client that recorded it (with the same short note); the answer comes when that is done |
| `voice.cancel` | `id` | | Throw the recording away. Nothing is sent |
| `voice.check` | | `voice` | Look for the OpenRouter key again (`lantern stt-key` sends this after saving or clearing it). When that changes whether voice is available, every client gets a fresh `hello` |
| `screen.size` | `cols`, `rows`, `speaks?` | | How much of a reply this client shows at once: `cols` characters by `rows` lines (8 to 200, 2 to 100). The short note on what it sends asks Hermes to fit that. The screen says so when it connects and when its text size changes. `speaks: true` says it reads replies out; with `read_aloud` on, the note then says so, and asks for a reply written to be heard. A client that never says `screen.size` is taken to speak |
| `capture.able` | | | This client can draw what it shows as a picture, so the service may ask it for one (`capture`). The screen says so when it connects |
| `capture.done` | `id`, `png?` or `error?` | | The answer to a `capture`: base64 of a PNG of the screen as it is, at most 2 MB, or a sentence saying why not |

### A settings screen

`settings.describe` answers with every setting the file holds, in the file's order and sections,
so that a screen can show them all and change those it may:

```json
{"sections": [{"name": "screen", "about": "How the desk looks"}],
 "settings": [{"key": "text_size", "section": "screen", "label": "Text size", "about": "How big the text is",
               "takes": "\"compact\", \"comfortable\" or \"large\"", "kind": "choice",
               "value": "comfortable", "shown": "Comfortable", "default": "comfortable", "default_shown": "Comfortable",
               "choices": [{"value": "compact", "label": "Compact"}, {"value": "comfortable", "label": "Comfortable"},
                           {"value": "large", "label": "Large"}],
               "free": false, "screen": true, "hermes": true}]}
```

- `kind` is `choice` (one of `choices`), `bool`, `number` or `time` (`choices` are steps to pick
  from, and the value now is among them), `text` (`choices` are suggestions; with `free`, anything
  `takes` describes may be typed instead), or `fixed` (shown, not changed from a screen).
- `shown` and `default_shown` are the value now and the default as a person reads them ("2 min",
  "Never", "Lantern's own").
- `screen` is false for the settings only `settings.toml` changes (speech to text, the panel,
  `hermes_screenshots`) and for `touch_calibration`, which calibrating sets; a screen shows them as
  `fixed` and says where they are changed. `colours` is one a screen may change, with
  `settings.set`, though it is not in `hello.settings`.
- `hermes` says whether Hermes may change it too ([configuration.md](configuration.md#what-hermes-may-change)).

A screen asks when its settings open; `settings` and `theme` events keep the values current
after that, and it may ask again.

### The home screen's pages

The home screen is widgets, then apps. With `widget_pages`, its pages are what is playing, if anything is, then
`widgets` in order; without, all of those are one page beside the clock. After them come pages of apps, four or
nine to a page. Which page is up is the screen's own business: the service is not told, and there is no
operation to turn one. In the screen, named actions do it (`Act` in `screen/src/keys.rs`), and anything that
turns pages must go through them:

| Action | Touch | What it does |
|---|---|---|
| `PageNext`, `PagePrevious` | A swipe left or right, of 32 px or more | Turns one page, stopping at the ends. On a dimmed screen it also wakes it; on one that is off it only wakes it. Does nothing unless the home screen is showing |
| `Move` | None: the knob, the arrow keys | As those, and on the apps goes from one to the next |
| `Open` | A touch that moves under 16 px | On an app, opens it. On a widget, opens its `app`, or shows the apps. On a dimmed or dark screen a touch only wakes it. It answers nothing: an approval still takes its own whole hold |
| `Leave` | The arrow at the top of an app | From an app to the home screen, and from the apps to the widgets |
| `Home` | Hermes's header | The home screen |

### Mini apps

The service holds what an app is; the screen is told only what to draw and which control is which
(`src/lantern/apps.py`). An open app's `parts` are a widget's (above), with two more:

- `button {label, icon?, tone, on?, control}`: `on` lights it up.
- `slider {value, min, max, step, label?, unit?, tone, control}`: `value` is within `min` and `max`.

`control` is the control's number. `app.do` sends it back with the `rev` it was drawn from, and a slider's
`value`; the service checks both against the file and does what the file says. A `rev` that is no longer the
file's is refused, so a control never does something other than what was on the screen. Neither what a control
does nor an address or token is ever sent to a screen. `error`, when there is one, is a sentence to show: Home
Assistant did not answer, say; the last values stay. A `value` is put to the nearest `step`, and while one is on
its way to Home Assistant only the newest that follows is sent.

### Settings

Kept in `settings.toml` ([configuration.md](configuration.md)), so they survive restarts and updates.
People and agents edit that file too: a change there reaches every screen as a `settings` event
within a few seconds, and a value the service cannot use is left at its default (with a `notice`).
While the file has a mistake that stops it being read, `settings.set` is refused with an error
saying so. The file holds a few more settings (speech to text, the panel) that no
screen can change.

| Key | Values | Default |
|---|---|---|
| `text_size` | `compact`, `comfortable`, `large` | `comfortable` |
| `theme` | `dark`, `light`, `auto` | `dark` |
| `speech_volume` | 0 to 1 | `0.8` |
| `speech_speed` | 0.7 to 1.6: the pace of replies read aloud, at the same pitch | `1` |
| `read_aloud` | bool: speak each reply, from its first sentence, as Hermes writes it | `false` |
| `brightness` | 0.05 to 1 | `0.8` |
| `dim_after_s`, `off_after_s` | seconds; 0 never | `120`, `600` |
| `quiet_start`, `quiet_end` | `"HH:MM"` | `"23:00"`, `"07:00"` |
| `off_during_quiet` | bool: the screen stays off for the whole of quiet hours, even with a prompt waiting; nothing from Hermes lights it, and a touch, key or press lights it for 30 s. | `false` |
| `touch_keyboard` | `auto`, `always` | `auto` |
| `default_profile` | a profile name | `default` |
| `new_chat_after_s` | seconds of quiet before the desk shows a fresh chat, from 0 (never) to 604800 (a week) ([above](#a-new-chat-after-a-quiet-spell)) | `14400` |
| `short_replies` | bool: messages typed or spoken on the desk ask for short but complete answers (`expand`, or `length: full`, asks for a full one) | `true` |
| `short_reply_words` | int: the word budget in that note; `0` works it out from the screen that sent the message (`screen.size`), else 20 to 400 | `0` |
| `hermes_tools` | bool: the desk is one of Hermes's MCP servers, so Hermes can set home-screen widgets and colours. Off, it is removed from Hermes | `true` |
| `lock_after_s` | seconds without use before the home screen (clock and widgets); 0 never | `120` |
| `now_playing` | bool: what is playing on Spotify shows on the home screen, once `lantern spotify` has signed the desk in | `true` |
| `widget_pages` | bool: the home screen shows one widget at a time, as large as fits, and a swipe turns the page ([below](#the-home-screens-pages)). Off, small cards beside the clock | `false` |
| `conversations` | bool: show profiles, side chats, New chat and compaction. Off, the desk is one conversation (the default profile's main chat), and turning it off returns there | `false` |
| `accent` | `amber`, `green`, `blue`, `white`, or `#rrggbb` that reads on black: the highlight colour when the theme has no accent | `amber` |
| `font` | A typeface installed on the desk, by its family name (letters, digits, spaces, `.`, `_`, `-`; at most 64), or `""` for Lantern's own | `""` |
| `mic` | an ALSA capture device such as `plughw:CARD=Device,DEV=0`, or `""` for the first USB microphone | `""` |
| `touch_calibration` | `null`, or six numbers `[a, b, c, d, e, f]` taking a touch panel's raw reading to the screen's pixels: x = a·raw x + b·raw y + c, y = d·raw x + e·raw y + f. Saved by **Line up the stylus** in the screen's menu | `null` |
| `button` | the key that is the one button: a key that never types (`f13` to `f24`, `pause`, `scrolllock` and others in `config.py`'s `KEY_NAMES`, or a key's number), or `""` for the usual ones (the button on the header, a mouse's left button, a small pad's keys) | `""` |
| `button_press` | what a press of the one button does: `next`, `ok`, `back`, `menu` or `none` (docs/configuration.md, "The one button's gestures") | `next` |
| `button_double` | what two quick presses do: `none` (a press acts at once), `ok`, `next`, `back` or `menu` | `none` |
| `button_hold` | what a long hold does: `talk` (push to talk), `ok`, `next`, `back`, `menu` or `none`. One of the three must be `next` or `menu`, and one `ok` (or this `talk`); `settings.set` and `settings.reset` refuse a change that breaks that. Allow once always takes a whole hold, whatever these are | `talk` |
| `keypad` | what a pad with three keys and a knob sends, six keys in order (docs/configuration.md, "A keypad with a knob"), or `""` for F13 to F18 | `""` |
| `keypad_left`, `keypad_middle`, `keypad_right` | what each of its keys does: `back`, `home` (the widgets, then the apps), `talk` (while held), `menu`, `ok`, `next` or `none` | `back`, `home`, `talk` |
| `motion` | `full`, or `reduced`: the screen changes by cuts, with nothing sliding or fading | `full` |

## Voice messages

The screen records while you hold it, a key or the button (`lantern talk` does the same from a shell):

```text
→ {"op": "voice.start", "req": "1"}          ← {"type": "voice", "id": "v1", "state": "listening"}
                                              ← {"type": "result", "req": "1", "ok": true, "id": "v1"}
→ {"op": "voice.audio", "id": "v1", "pcm": "..."}   (every 100 ms or so, while recording)
→ {"op": "voice.end", "id": "v1", "req": "2"} ← {"type": "voice", "id": "v1", "state": "transcribing"}
                                              ← {"type": "message", "message": {"role": "user", "text": "...", ...}}
                                              ← {"type": "voice", "id": "v1", "state": "transcript", "text": "...", "message_id": "u..."}
                                              ← {"type": "result", "req": "2", "ok": true, "text": "...", "message_id": "u..."}
```

The service trims silence from both ends, sends the audio to OpenRouter's speech-to-text endpoint
with the key only it can read, and keeps the audio in memory until that request finishes. If
there was nothing but silence, the answer is an `error` ("I didn't catch that.") and nothing is
sent. Recording, sending and transcribing take at most 60 s, 64 KB a message and 15 s
respectively; past those the answer is an `error` too.

## Hermes looking at the screen

Hermes's `look_at_screen` tool (the desk as an MCP server) asks for a picture of the screen, to
check how something looks. It is off unless the person turns on `hermes_screenshots` in
settings.toml: it is a file-only setting, so no screen, `settings.set`, or anything Hermes can
reach can turn it on.

```text
Hermes → look_at_screen
            service checks: the setting is on, the desk is ready, no setup page is open,
            the screen shows Hermes (not the home screen or an app), the last picture was 10 s ago or more,
            and a client said capture.able
         ← {"type": "capture", "id": "c1"}               (to that client only)
→ {"op": "capture.done", "id": "c1", "png": "..."}    (or "error": "Someone is typing on the desk.")
         ← {"type": "notice", "text": "Hermes looked at the screen.", ...}   (to every client)
Hermes ← the picture
```

The client checks again from what it knows and refuses, with a sentence, while the screen is
resting or dark, while the desk is being set up or a pairing code shows, while something is half
typed, and while a voice message is being recorded. The service waits 5 s for the answer. The
picture goes only to Hermes (as an MCP image, after a sentence saying what it is), is never
written to disk on the desk, and every picture shows the notice and leaves a line in the service's
log.

