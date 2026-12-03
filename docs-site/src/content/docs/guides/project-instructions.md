---
title: "Project instructions"
description: "Give kunji the same background in every chat inside a repo with a KUNJI.md or AGENTS.md file: language, style rules and what the project is."
sidebar:
  order: 2
---

When you use kunji inside a project, you often repeat the same context: the language, the
style rules, what the project does. Write it once in a `KUNJI.md` file and kunji adds it to
the system prompt of every `kunji chat` and `kunji ask` you run in that project.

```markdown
<!-- KUNJI.md at the root of your repo -->
This is a Django 5 app for booking clinic appointments.
Use Python 3.12, type hints and pytest. Keep answers short.
```

## Where kunji looks

kunji starts in the current folder and walks up to the git root (the folder with `.git`).
The nearest folder with a project file wins. In each folder:

1. `KUNJI.md` is used if it exists.
2. Otherwise `AGENTS.md` is used, so a file you already keep for other AI tools works too.

Only one file is loaded. kunji never reads anything outside the git root: outside a git
repo it only checks the current folder, and a file that is a link to somewhere outside the
repo is ignored.

## What gets sent

The file is added after your own system prompt (from `-s`, `--system-file`, `/system` or
`chat.system_prompt`), under the heading `Project instructions (KUNJI.md):`. Your own
prompt stays as you set it; `/system` shows and changes only your part.

The file counts toward the conversation size shown by `/tokens` and the context window
warning, and its tokens are paid for with every message. Keep it short.

Only the first 32 KB of the file is used. If it is bigger, kunji warns you when the chat or
question starts.

## See what was loaded

The chat header names the file and its size:

```
  using KUNJI.md (1.2k tokens)
```

Type `/context` in a chat to see the file name, its path, size and token count, and the text
that was loaded.

## Turn it off

For one run:

```bash
kunji chat --no-project
kunji ask --no-project "hello"
```

For every run, in **Settings → Project instructions** or:

```bash
kunji config set chat.project_file false
```
