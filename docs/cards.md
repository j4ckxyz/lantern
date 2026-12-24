# Cards: answers Hermes lays out itself

Status: **design, not built** (22 December 2026). Nothing here changes how the desk behaves today.

A reply on the desk is Markdown: paragraphs, lists, pictures. Some answers read better as a small
piece of interface: three emails with a button to reply to one, today's weather at a glance with
a timer under it, three times to choose from. This proposes **cards**: Hermes describes one as
checked JSON through a new desk tool, and the native screen (`screen/`) draws it inside the
reply, from a closed set of parts that already look right on the desk.

![Three cards at 320x240: an inbox with two buttons, weather with a timer, a choice of times](images/cards/320x240.png)

*A mock-up in the native screen's dark palette, not a screenshot. Inter, 14 px body, every
target at least 26 px tall.*

## Contents

1. [Where the idea comes from](#1-where-the-idea-comes-from)
2. [What stays true](#2-what-stays-true)
3. [How Hermes makes a card](#3-how-hermes-makes-a-card)
4. [The parts](#4-the-parts)
5. [Pressing things](#5-pressing-things)
6. [Drawing them](#6-drawing-them)
7. [Keeping them](#7-keeping-them)
8. [The protocol](#8-the-protocol)
9. [Cost](#9-cost)
10. [Building it](#10-building-it)
11. [To decide, and to check](#11-to-decide-and-to-check)

## 1. Where the idea comes from

OpenAI's [Intelligent UI](https://openai.com/index/how-we-built-intelligent-ui/) (ChatGPT) has
the model write Markdown mixed with JSX components (`box`, `text`, `checkbox`) and bits of
JavaScript for state. A server compiles that into a program, a sandbox runs it, and each app
draws the result natively while it streams. Three things in it suit Lantern:

- **A small set of primitives that look good with no properties set**, so the model spends its
  words on content, not on styling, and cannot make something ugly.
- **Native drawing**, not a web view: they gave up on HTML for being slow to write and for
  crashing on phones.
- **Controls in the answer**, so the next step is a press, not a sentence to type.

What Lantern leaves out is the code. Slint runs no JavaScript, the Pi has 2 GB, and the desk can
reach email through Hermes: a sandbox for agent-written programs is the largest thing we could
add to the attack surface, for features a fixed set of parts covers. A card is **data, never a
program**, the rule `widgets.py` already follows for the lock screen.

## 2. What stays true

These follow from `AGENTS.md`'s rules and the brief, and the design keeps every one:

- **Agent output is untrusted.** A card is JSON checked against a schema in the service; the
  screen has a fixed drawing for each part. No markup, no code, no styles, no colours of its own
  (only the desk's accent and its fixed tones), no fonts.
- **The screen never reaches the network.** A picture in a card is fetched by the service through
  `links.py` and `/proxy/image`, with today's limits: no private, loopback or tailnet addresses,
  10 MB, 10 s.
- **A press is never more powerful than typing.** A button sends a message you can see, in your
  name, in the open chat. It cannot answer an approval, change a setting, open a link, run a
  command or reach Hermes any other way (section 5). Anything with consequences still goes
  through Hermes's approvals, which on the desk stay Deny first, with a whole hold for Allow once.
- **Nothing shows while locked.** Cards live in the chat, so the lock screen hides them like any
  reply. `look_at_screen` sees them as it sees the chat, under its existing setting.
- **Nothing is created in the background.** A card makes no chat, no session and no request of
  its own. Nothing is sent until you press.
- **The shared chat stays readable elsewhere.** Your phone and computer see Hermes's text reply
  as now; the card's JSON is in a tool call, not in the reply.

## 3. How Hermes makes a card

A new tool on the desk's MCP server (`mcp.py`), beside `put_widget`:

```
show_card {card}         → {id}
update_card {id, card}   → {id}     (same chat, same reply or a later one)
```

```json
{
  "title": "Inbox",
  "meta": "3 of 14",
  "summary": "Three emails need you: Sam (draft due Friday), the dentist, Ada Lovelace.",
  "parts": [
    {"type": "list", "items": [
      {"text": "Sam Okafor", "detail": "Draft due Friday?", "meta": "08:12"},
      {"text": "Dentist", "detail": "Confirm 4 Jan", "meta": "Mon"},
      {"text": "Ada Lovelace", "detail": "Notes for Tuesday", "meta": "Sun"}]},
    {"type": "actions", "buttons": [
      {"label": "Reply to Sam", "primary": true},
      {"label": "Read all"}]}
  ]
}
```

**Why a tool, not a fenced block in the reply.** The other way is for Hermes to write
` ```lantern-card {...}``` ` into its answer, as it writes `MEDIA:` tags today. That streams with
the text and lives in Hermes's history, but every other client of the shared chat would show raw
JSON, the format would have to be taught in the desk's note on every message, and half-written
JSON is hard to check. A tool has a schema Hermes already reads (its description), is checked
whole before anything draws, answers with a clear error Hermes can fix, and leaves the reply's
text clean.

**Where it goes.** The service knows the turn in progress (`conversation.py`). When the tool is
called it notes how long the reply's text is at that moment and attaches the card there, so the
card sits where Hermes "wrote" it: text before, the card, text after. Up to **3 cards a reply**.

**Only during a reply to the desk.** With no turn in progress in the open chat (a cron job, your
phone), `show_card` is refused with a sentence pointing to `put_widget` (the lock screen) or
`show_notice`. A card is part of a conversation on the desk, not a way to put something on the
screen unasked.

**`summary` is required**: one or two plain sentences that say what the card says. It is what the
web screen and the Python text display show until they draw cards, what reading aloud speaks, and
what Hermes sees of its own card later (section 7).

**Telling Hermes.** The tool's description carries the parts and two short examples, and says
when a card helps (several items to act on, numbers side by side, a choice) and when it does not
(a sentence answers it). `desk_status` already says the screen's size, so Hermes can keep a card
to what fits. The desk's brief note (`DESK_NOTE`) gains nothing: a tool Hermes does not need costs
it nothing to ignore.

## 4. The parts

Each part has defaults that look right alone or next to any other. Limits are checked in the
service; a card that breaks one is refused whole, with which limit and where.

| Part | Fields | Limits | Looks like |
|---|---|---|---|
| `text` | `text`, `tone?` (`normal`, `muted`) | 280 characters; `**bold**` and `*italic*` only | A paragraph at body size |
| `list` | `items: [{text, detail?, meta?}]` | 6 items; 40, 80, 12 characters | One line each: name bold, detail muted, meta right-aligned |
| `facts` | `rows: [{label, value}]` | 6 rows | Two columns, label muted, value bold |
| `stats` | `items: [{label, value, unit?, caption?, trend?}]` | 3 side by side | Tiles with a big number, as the lock screen's `stat` widget |
| `progress` | `value` 0 to 1, `label?`, `caption?` | | A bar in the accent |
| `countdown` | `until` (ISO time), `label?`, `from?` | up to 24 hours ahead | A bar and "3:12 left", counted by the screen, so Hermes need not update it |
| `choice` | `id`, `options: [{id, label}]`, `multiple?` | 5 options; 40 characters | Rows with a radio or tick; held on the screen until sent |
| `image` | `url`, `alt` | 1 a card | A picture through `/proxy/image`, at most a third of the screen tall |
| `chips` | `items: [string]` | 4; 16 characters | Small rounded tags in the accent's soft tint |
| `actions` | `buttons: [{label, send?, primary?}]` | 3 buttons; label 24 characters | A row of buttons, the primary one filled |

The card itself has `title?`, `meta?` (a short right-aligned note, such as "3 of 14"), `summary`
and `parts` (up to 8). **There are no containers.** A card is a column of parts and only `stats`
and `actions` lay things side by side. That is less freedom than OpenAI's `box`, on purpose: at
320x240 there is room for one idea, and a flat column is also what Slint can draw from a model
without recursion (section 6).

What is not here, on purpose: links (the desk never navigates), text input inside a card (the
message box is the one place you type), tables wider than two columns, colours, icons by name,
audio and video (they already arrive as `MEDIA:`), and HTML as an escape hatch.

The lock screen's `custom` widgets, built since (`src/lantern/parts.py`, `screen/src/parts.rs`,
`screen/ui/widget-parts.slint`), already have checked `text`, `list`, `stat`, `progress`, `chart`, `countdown` and
two-level `columns` parts, drawn natively. Cards should start from those, and add only what a reply needs (`choice`,
`actions`, a fetched `image`).

## 5. Pressing things

A button is a shortcut for typing. Pressing one sends a message in the open chat, from you, that
shows in the chat like any other:

- With no `send`, the message is the button's **label**, exactly: "Reply to Sam".
- With `send`, it is that text, up to 200 characters, and the button shows its first line under
  the label in small type when it differs from the label, so **what you see is what you send**.
- A `choice` fills in `{choice}` in a button's label or `send`: "Book {choice}" becomes
  "Book 16:00". A button that uses `{choice}` is dimmed until something is chosen.
- The message carries the desk's usual note, plus `(Pressed on the card "Inbox".)`, so Hermes
  knows where it came from. The desk hides the note when it shows the message, as it does now.

The service, not the screen, turns a press into a message (`card.press` below): it checks that the
card and button exist in the open chat, that nothing is being answered already, and that the
screen is not locked. A card's buttons stop working once a newer reply arrives in the chat, and
show as plain text (Hermes can make a fresh card if the choice still matters), so an old card
cannot be pressed by mistake an hour later.

**Input on each kind of desk:**

| Desk | Moving | Pressing |
|---|---|---|
| Keyboard | Tab and Shift+Tab between a card's controls, arrows within a choice | Enter. Typing anything goes back to the message box, as now |
| One button | A tap moves focus along the newest card's controls | A hold presses, with the fill the approvals use; the hint line at the bottom says what a hold will send |
| Touch | | A tap. Targets are at least 26 px at 320x240 and 44 px at 1280x720 |

Focus starts on nothing, so a stray key or tap sends nothing; the first Tab or tap shows the
focus ring.

## 6. Drawing them

In the native screen, a card is one more block kind beside those `markdown.rs` makes
(`types.slint`'s `BlockData` gains `kind: "card"`). Its parts are flattened into a list of
`CardPartData` rows with a `kind` and fixed fields, and a `Card` component in a new
`screen/ui/card.slint` draws each row with a `for` and an `if` per kind. No part contains another,
so no recursion is needed, which Slint does not have.

- **Sizes** come from `Metrics` as everything else does: at `mini` (320x240, 240x320) body text
  14 px, nothing under 11 px, the card the full chat width less the gutter; at `wide` and `tall`
  the card is at most 560 px wide.
- **Colours** come from `Palette`: `surface` for the card, `surface-2` for tiles, options and
  plain buttons, `accent-fill` for the primary button, `accent-soft` for chips. A theme or
  Hermes's `set_theme` changes them all at once, and the light theme works with no extra rules.
- **On the SPI panel** a card is flat colour with 1 px lines, which dither cleanly to RGB565. The
  countdown redraws only its bar's dirty region, once a second; nothing else on a card moves
  except the focus ring and a hold's fill.
- **Too tall for the screen**, a card pages with the reply, as long replies do now. Hermes is
  asked (in the tool description) to keep a card within one screen at the size `desk_status`
  gives.
- **The web screen (`ui/`) and the Python text display** show the card's `title` and `summary` as
  a quoted block until they draw cards, so nothing is lost on them.

## 7. Keeping them

Cards must survive a restart, reopening a chat and `history.more`. The service keeps each card in
`/var/lib/lantern/cards/<session id>.json` (the session's cards in order, with the reply's message
id and the offset), at most 200 a chat, dropped when the chat is deleted. When history loads,
`message_from_row` attaches a reply's cards to it.

Hermes stores its tool calls in the session too (the rows `conversation.py` already skips), so if
the file is lost, the cards can be rebuilt from the `show_card` calls in history. That is the
fallback, not the main path, until we have checked those rows' shape against Hermes's source.

Hermes's own view of a card later is the tool call it made and the answer, which echoes the
`summary`, so "the second one" in your next message makes sense to it.

## 8. The protocol

Following rule 5, `docs/local-api.md` changes first:

- A `message` may carry `cards: [Card]`, each `{id, at, card, live}`: `at` is the offset in
  `text`, `card` is the checked JSON, `live` is false once a newer reply arrived.
- New event `card` with `{message_id, card}`: a card arrived or changed during a turn (cards come
  whole; `turn.delta` stays text only).
- New op `card.press` with `{card_id, button, choice?: [option id]}`. It answers `id` (the sent
  message's) or refuses in a sentence the screen can show.
- `settings`: `cards` (bool, default `true`). Off, `show_card` and `update_card` are left out of
  the desk's tools, so they cost Hermes nothing.

## 9. Cost

The tool description adds roughly 500 to 700 tokens to every turn where Hermes has the desk's
tools, and a card adds a tool round trip (the model writes the call, the desk answers in a few
milliseconds, the model carries on). At GPT-6 Luna's prices and the £5 a month cap, that is worth
measuring on a week of normal use before it is on by default. `cards = false` removes the cost.

On the device, cards add a few kilobytes per chat on disk and nothing that runs while idle.

## 10. Building it

1. **Service and protocol**: `src/lantern/cards.py` (schema, limits, storage, `{choice}`
   filling), the two MCP tools, `card.press`, the `cards` setting, `docs/local-api.md` and
   `docs/configuration.md`. The fake Hermes learns to call `show_card` for a message containing
   "card", for tests.
2. **Native screen**: `card.slint`, the flattening in `bind.rs`, focus and presses in `keys.rs`
   and `button.rs`, the countdown's tick, and a `card` scene in `make screen-shots` at 320x240,
   240x320, 1280x720 and 720x1280, dark and light.
3. **Fallbacks**: the summary block in `ui/` and the Python display.
4. **A live trial** in a throwaway side chat on the sandboxed Hermes (rule 6): does GPT-6 Luna
   choose cards when they help, and only then, and keep them within one screen?

## 11. To decide, and to check

To decide:

- Whether cards are on by default, or only once the cost is measured (section 9).
- Whether a pressed button should first show "Send 'Reply to Sam'?" for a moment, or send at once.
  This design sends at once, since the message is no more than you could type and Hermes still
  asks before acting.
- Whether `choice` is worth it in the first version, or buttons alone are enough.

To check, in Hermes's source, before building:

- That a tool called during a turn arrives at the desk's MCP server while the turn's events are
  still streaming, so the card can be placed at the right point in the reply.
- The shape of stored tool-call rows from `/api/sessions` (`tool_calls` with JSON arguments), for
  the rebuild in section 7.
- That a tool's answer with an error sentence is shown to the model so it can fix a refused card
  and try again within the same turn.
