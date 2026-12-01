---
title: "Saved prompts"
description: "Use kunji's saved prompts like @commit, @explain and @review, and create your own reusable AI prompts for the terminal."
sidebar:
  order: 3
---

Saved prompts are instructions you use often, saved under a short name. Run them with `@name`.

```bash
kunji @commit                                # write a commit message
kunji @explain "TypeError: x is undefined"   # explain an error
git diff | kunji @review                     # review changes
```

## Built-in prompts

| Prompt | What it does |
| --- | --- |
| `@commit` | Writes a git commit message from your staged changes (or unstaged, if nothing is staged) |
| `@explain` | Explains code, an error or a concept in plain language |
| `@review` | Reviews code for bugs, security issues and readability |
| `@fix` | Finds the bug and shows corrected code |
| `@summarize` | Summarizes text in 3–7 bullet points |
| `@translate` | Translates text; start with `to Hindi:` (or any language) to choose |
| `@grammar` | Fixes spelling and grammar, keeping your meaning and tone; replies with the corrected text only |
| `@tests` | Generates pytest unit tests for your code, covering happy paths and edge cases |
| `@docstring` | Adds docstrings and comments in the language's usual style (Python docstrings, JSDoc, Go doc comments), leaving the logic unchanged |

## Giving prompts something to work on

Anything you type after the name, anything you pipe in, and any files you attach with `-f`
are all passed to the prompt:

```bash
kunji @explain "what does async/await do?"
cat error.log | kunji @explain
kunji @fix -f src/app.py
kunji @summarize -f meeting-notes.txt
kunji @translate "to Hindi: see you tomorrow"
```

Use `-m` to run a prompt with a different model: `kunji @review -m openai:gpt-4o -f app.py`.

## Writing commit messages with @commit

Inside a git project:

```bash
git add .
kunji @commit
```

kunji runs `git diff --staged` on your computer and asks the model for a short commit message
(a subject line plus a short body). Copy it into your commit, or save it straight away:

```bash
git commit -m "$(kunji @commit --raw)"
```

## Using prompts inside a chat

Start a message with `@name`:

```
› @explain this regex: ^[\w.+-]+@\w+\.\w+$
```

Type `@` and press **Tab** to see prompt names. `/prompts` lists them all. To send a message
that really starts with `@`, type `@@`.

## Create your own

From the menu: **Run a saved prompt → Create a new prompt…**

Or in one line:

```bash
kunji prompts add standup -t "Turn these notes into a short standup update: {input}" -d "Standup update"
kunji @standup "fixed login bug, started on payments"
```

Without `-t`, `kunji prompts add standup` opens your text editor.

### Placeholders

| Placeholder | Replaced with |
| --- | --- |
| `{input}` | The text you give, plus piped input and attached files |
| `{git_diff}` | Your staged git changes (or unstaged ones if nothing is staged) |

If your prompt has no `{input}`, your text is added at the end.

## Manage prompts

```bash
kunji prompts                  # list
kunji prompts show review      # see a prompt's text
kunji prompts edit explain     # change one (editing a built-in saves your own copy)
kunji prompts remove standup   # delete yours
kunji prompts path             # folder where your prompts are stored
```

Your prompts are plain Markdown files in that folder, so you can edit them with any editor,
back them up or share them. A file with a built-in's name replaces the built-in; delete it to
get the original back.

## Share prompts

Export your own prompts to a TOML file and send it to a teammate or paste it in a Discussion:

```bash
kunji prompts export standup review-pr > my-prompts.toml   # named prompts
kunji prompts export -o all-mine.toml                      # all of yours
kunji prompts import my-prompts.toml
```

Only prompts you created are exported. A built-in is exported only after you have edited it.
The file looks like this:

```toml
[standup]
description = "Standup update"
template = "Turn these notes into a short standup update: {input}"
```

Import checks every prompt first. If any name is not lowercase letters, numbers and dashes
(max 32), or a template is empty, or there is a key other than `description` and `template`,
nothing is imported. Then kunji lists what it will add, replace and leave unchanged, and asks
before replacing anything (default no). Use `--yes` in scripts; without it, replacing needs an
interactive terminal. A prompt named like a built-in replaces that built-in for you.

Import reads local files only. Importing from a URL is not supported; download the file first
and read it before you import it.
