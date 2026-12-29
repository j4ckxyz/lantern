# Plugins: a design, not built yet

> Much of what this was for has since been built without plugins, as files that are data and never run:
> [widgets](widgets.md) and [mini apps](apps.md).

Lantern has no plugins. This is a proposal for how they could work, so it can be agreed before
any code is written. Nothing here changes how the desk behaves today.

## What they are for

Most things people want a desk plugin for are already better done in Hermes, which the desk
reaches: a skill, a cron job, or an MCP server gives every one of your devices the feature, and
Hermes can already put widgets on the home screen, change the colours and show notices through
the desk's own MCP tools ([configuration.md](configuration.md#hermes)). What is left for the desk
itself is small:

1. **Quick prompts**: a message you send often ("What's on today?", "Summarise my email") on a
   key, the menu or the one button's long press.
2. **Widgets the desk fetches by itself**, without Hermes: a public JSON feed shown on the lock
   screen. (Built since, as one JSON file for each widget: [widgets.md](widgets.md).)
3. **Things only the desk can do**: a sound when a reply arrives, a GPIO light that follows the
   state, a second button.

## The proposal

A plugin is a folder, `/etc/lantern/plugins/NAME/`, with a `plugin.toml`, like the looks in
`themes/`: plain files, readable by people and agents, checked before use, reloaded when they
change, and never holding a secret.

**Phase 1: declarative only, no code.** `plugin.toml` may declare:

```toml
[[prompt]]
label = "Today"                 # shown in the menu, and as the key's name
text = "What's on today? Short, please."
key = "ctrl+1"                  # optional; never one the desk uses

[[widget]]                      # the same shape as widgets.py's, fetched through links.py
id = "tube"
type = "list"
title = "Northern line"
fetch = "https://api.example.org/line/northern/status"
every_s = 600
```

That covers 1 and 2 with no new risk: prompts are messages you could type, and widgets go
through the same limits as today's (no private or tailnet addresses, size and time caps, the
home screen's slots).

**Phase 2, only if something needs it: code, kept apart.** A plugin with a program runs under a
systemd unit of its own (`DynamicUser=yes`, no access to `/var/lib/lantern`, no network unless
it asks for it in `plugin.toml`), and talks to the service only through a narrow socket: events
in (state, turn start and end), a few actions out (`notice`, a light, a prompt). It never sees
the Hermes sign-in, the OpenRouter key or the chats' text unless the person turns that on for
it, by name, in `settings.toml`.

## What stays true

- No credential is ever in a plugin's folder, or reachable from a plugin's process.
- A plugin cannot answer an approval, change who the desk talks to, or reach the screen
  except through the local API.
- The device has 2 GB: phase 2 is one small process per plugin, started only when enabled.

## To decide

- Which of the three uses matter to you. If it is only quick prompts, they can be a section of
  `settings.toml` instead of a plugin system.
- Whether phase 2 is wanted at all.
