---
title: "The settings form"
description: "Change currency, theme, chat saving, system prompt and update checks on one full-screen form in kunji."
sidebar:
  order: 20
---

Choose **Settings** in the [menu](/docs/getting-started/menu/) and kunji opens one screen with
the common settings. No typing of commands.

```bash
kunji          # open the menu, then choose Settings
```

## What is on the form

| Field | Setting | Notes |
| --- | --- | --- |
| Currency | `display.currency` | Any 3-letter code, such as USD, INR, EUR, GBP, AED or JPY |
| Rate per 1 USD | `display.usd_rate` | A number above 0. Ignored for USD |
| Colour theme | `display.theme` | Dark, light or auto |
| Save chats | `chat.history` | On or off |
| Delete chats after | `chat.keep_days` | Days to keep saved chats. `0` keeps them for ever |
| System prompt | `chat.system_prompt` | Sent at the start of every new chat. Empty for none |
| Update check | `updates.check` | Look for a new release once a day |
| Price list | `network.catalog` | Download the model price list so costs can be shown |

API keys are not on this form. Add and manage them under **Providers and keys** in the menu, or
with `kunji keys add`.

## Keys

| Key | Action |
| --- | --- |
| ↑ / ↓, Tab / Shift+Tab | Move between fields |
| Space, ← / → | Switch a toggle, or step through a list such as the theme |
| Enter | Go to the next field, or press the focused button |
| Ctrl+S | Save |
| Esc, Ctrl+C | Cancel. Nothing is written |

Text fields show an error as you type, for example a currency code that is not three letters.
Save is refused until every field is valid. kunji tells you how many settings it saved, and
"Settings unchanged." if you cancelled.

## Small or basic terminals

The form works from 40 to 200 columns and follows your colour theme. If there is no terminal,
the terminal is "dumb", or it is smaller than 40 columns by 12 rows, kunji asks the same
questions one at a time instead.

## Settings that are not on the form

Everything else, such as aliases, fallback models, timeouts, the proxy and the interface
language, is set with `kunji config set` or by editing `config.toml`. See the full list in
[Configuration](/docs/reference/configuration/).

```bash
kunji config show                          # every setting
kunji config set display.theme light       # same as the form
```
