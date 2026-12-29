# Make a mini app

Lantern begins on its **home screen**: your widgets first, then, a swipe along, your apps. Hermes is one of
them and Settings is another. The rest are yours. An app is one short text file: a title, an icon, what to
show and what its buttons do. There is nothing to compile or install.

![At 320x240: a widget, the apps, a lamp with a slider for its brightness, and a counter](images/native/320x240-home.png)

An app is a description, not a program. It cannot run anything on the desk. Its buttons and sliders can:

- ask Hermes something;
- change the app's own numbers and words, which the desk remembers;
- work something in your Home Assistant, such as a lamp.

## Your first one: a counter

1. On the desk, open a new file. Its name ends in `.json`:

   ```sh
   sudo nano /etc/lantern/apps/counter.json
   ```

   If nano says the folder does not exist, make it first: `sudo mkdir -p /etc/lantern/apps`.

2. Paste this in:

   ```json
   {
     "title": "Counter",
     "icon": "plus",
     "data": { "count": 0 },
     "layout": [
       { "type": "stat", "value": "{count}", "caption": "Cups of tea" },
       { "type": "button", "label": "One more", "icon": "plus", "do": { "add": { "count": 1 } } },
       { "type": "button", "label": "Start again", "do": { "set": { "count": 0 } } }
     ]
   }
   ```

3. Save it, then check it with `lantern config check`, which names the file and the mistake if there is one.

It is on the home screen within a few seconds, and so is every change you make to the file. To take the app
away, delete the file. [`examples/apps/`](../examples/apps/) has more to start from.

Apps come in the order of their files' names, between Hermes and Settings, so `10-light.json` comes before
`20-counter.json`. There can be 24.

## A lamp, with the knob for its brightness

This one works a light in [Home Assistant](https://www.home-assistant.io/). Give the desk your Home
Assistant once, over SSH:

1. In Home Assistant, open your profile, then **Security**, and make a **long-lived access token**.
2. On the desk, with your own address:

   ```sh
   lantern home-assistant http://homeassistant.example.ts.net:8123
   ```

   It asks for the token, which does not show as you type or paste it, and says whether Home Assistant
   answered. An address on your home network or your tailnet is fine.
3. Find the light's name:

   ```sh
   lantern home-assistant --entities light
   ```

4. Copy [`examples/apps/bedroom-light.json`](../examples/apps/bedroom-light.json) to
   `/etc/lantern/apps/bedroom-light.json`, and put that name where it says `light.bedroom`:

   ```json
   {
     "title": "Bedroom",
     "icon": "bulb",
     "style": { "accent": "#ffc861" },
     "source": {
       "home_assistant": "light.bedroom",
       "fields": { "state": "state", "brightness": "attributes.brightness" }
     },
     "layout": [
       { "type": "stat", "icon": "bulb", "value": "{state}", "caption": "Bedroom light" },
       { "type": "slider", "value": "{brightness}", "min": 0, "max": 255, "step": 5, "label": "Brightness",
         "do": { "home_assistant": "light.turn_on", "data": { "brightness": "{value}" } } },
       { "type": "button", "label": "On or off", "icon": "power", "on": "{state}",
         "do": { "home_assistant": "light.toggle" } }
     ]
   }
   ```

With [a keypad that has a knob](configuration.md#a-keypad-with-a-knob), turning the knob changes the
brightness and pressing it switches the lamp.

`lantern home-assistant --status` says whether Home Assistant answers, and `--clear` makes the desk forget it.

## What is in the file

| Field | What it is |
|---|---|
| **`title`** | The app's name, up to 24 characters. About 10 show under its icon |
| `icon` | One of the [icons](widgets.md#what-you-can-draw). A star if you leave it out |
| **`layout`** | What to show, top to bottom: up to 6 parts |
| `data` | The app's own values, with what they start as. The desk keeps what they become |
| `source` | Where to fetch values: a web address, or something in Home Assistant |
| `style` | `accent` and `background` colours, such as `"#ffc861"` |

Only `title` and `layout` are needed. The parts are [a widget's](widgets.md#what-you-can-draw), and two more:

| `type` | What it is | Fields |
|---|---|---|
| `button` | Something to press | **`label`** (up to 24 characters), **`do`**, `icon`, `tone`, `on` |
| `slider` | A number to set | **`value`**, **`do`**, `min` (0), `max` (100), `step` (1), `label`, `unit`, `tone` |

- `on` lights the button up while a value is on: `true`, a number that is not 0, or the word `on`.
- Buttons can go side by side inside `columns`. A slider needs a whole line.
- The panel is small. A big number, a slider and a button fill it, and what does not fit is left off
  from the bottom.
- Numbers kept by day (`"over": "days"` and names ending in `_today`) are for widgets only.

### What a control does

`do` is one of these:

| `do` | What happens |
|---|---|
| `{ "ask": "What is on today?" }` | Sends Hermes those words in the open chat, as if you had typed them, and opens Hermes. Buttons only |
| `{ "add": { "count": 1 } }` | Adds to one of the numbers in `data`. A minus number takes away |
| `{ "set": { "count": 0 } }` | Sets a value in `data`. In a slider, `"{value}"` is where the slider is |
| `{ "home_assistant": "light.toggle" }` | Asks Home Assistant for that service, for the entity in `source` |

For Home Assistant, `entity` names another thing to work, and `data` holds the service's own fields:

```json
{ "home_assistant": "light.turn_on", "entity": "light.desk", "data": { "brightness_pct": 40 } }
```

The desk can work an `automation`, `button`, `climate`, `cover`, `fan`, `homeassistant`, `humidifier`,
`input_boolean`, `input_button`, `input_number`, `input_select`, `light`, `media_player`, `number`, `scene`,
`script`, `select`, `switch` or `vacuum`. Of `homeassistant`'s own services it uses only `turn_on`, `turn_off` and
`toggle`, for an `entity` you name. Locks and alarms are left out on purpose: an app can show one's state, but no
service may be for one. An app names one entity at a time, so `data` cannot have `area_id`, `device_id`, `label_id`
or `floor_id`, which could take in a lock you did not think of.

### Where values come from

`source` has either a `url`, as [a widget's has](widgets.md#how-it-works), or `home_assistant` with an entity's
id. `fields` names what to read: `state` is the entity's state, and `attributes.brightness` one of its
attributes. An open app looks at Home Assistant every 5 seconds, and again just after you press something;
`every_s` changes that, to 2 seconds at least. Nothing is fetched while the app is closed.

## Getting around

| | On the widgets | On the apps | In an app |
|---|---|---|---|
| Touch | Swipe to move along. Tap for the apps, or the widget's own app | Tap one to open it | Press and slide. The arrow at the top goes back |
| Knob | Turn to move along. Press for the apps, or the widget's own app | Turn to go from one to the next, press to open | See below |
| Keypad's left key | Nothing | Back to the widgets | Back to the apps |
| Keypad's middle key | To the apps | Back to the widgets | To the widgets |
| Keyboard | The arrows to move along, Enter for the apps | The arrows, and Enter to open. Esc goes back | The arrows as the knob, Enter as its press. Esc goes back |

**The knob in an app.** With one slider, and one button at most, the knob turns the slider and its press is the
button. In any other app, turning moves from one control to the next, and pressing works a button or takes hold
of a slider; press again to let go.

**With only one button**, a press moves on and a hold opens what is in focus. On Hermes, a hold talks.

**A widget can open an app.** Put `"app": "bedroom-light"` in [the widget's file](widgets.md), with the name of
the app's file without `.json`, and a tap on that widget opens it.

Left alone, the desk goes back to the widgets after `lock_after_s`. Whatever you are doing, a question or an
approval from Hermes comes to the front.

## Who can use it

The home screen has no password. **Anyone at the desk can open any app and press its buttons**, so do not make
a button for something you would not let a visitor do.

**Your own scripts, scenes and automations can still work a lock or an alarm.** The desk refuses to work one
itself, but it cannot see inside what you made in Home Assistant, so a button that runs a script which unlocks the
door unlocks the door. The same goes for a `switch` or a `button` that is wired to one, and a garage door is a
`cover`.

- Only files on the desk make apps. Hermes cannot make, change, open or see one.
- The screen only says which control was worked. What that does is decided by the service, from your file.
- Your Home Assistant address and token are in `home-assistant.json`, which only the service can read. Never put
  a token in an app's file. The token goes to that one address and nowhere else. Over plain `http` it is not
  encrypted on the way, except on a tailnet, which does that itself.
- A long-lived token can do whatever your account can. Make a Home Assistant account just for the desk, without
  administrator rights, if you would rather it could do less.
