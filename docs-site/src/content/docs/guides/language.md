---
title: "Change the language"
description: "Show kunji's menu in Hindi with the display.language setting."
sidebar:
  order: 21
---

kunji can show its own text in another language. Today the choices are English (`en`, the
default) and Hindi (`hi`).

```bash
kunji config set display.language hi
kunji config set display.language en     # back to English
```

The setting takes effect straight away. Any other value is refused.

## What is translated

Only the **home menu** (the screen you get from `kunji` on its own) is translated so far. Other
screens, messages and the form for [settings](/docs/guides/settings/) are still in English, and
more are added one at a time.

## What stays English

Commands, flags, setting names, `provider:model` names, the word "kunji" and key names such as
`ctrl+c` and `enter`. This keeps examples and scripts the same in every language.

## Help translate

Each language is a plain dictionary in the kunji source. The steps for adding text or a new
language are in
[TRANSLATING.md](https://github.com/testwithsuraj/kunji/blob/main/docs/TRANSLATING.md).
