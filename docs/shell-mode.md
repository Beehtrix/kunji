# Shell mode: `kunji do`

Describe what you want in words. Kunji asks your model for **one command** for your shell and
OS, shows it with its risks, and runs it only if you choose **Run**.

```
kunji do "find all files over 100 MB in my home folder"
kunji do -m groq:llama-3.3-70b "show disk usage by folder"
kunji do --shell pwsh "list the five biggest files here"
kunji do --dry-run "delete all .pyc files"      # show it, never offer to run it
```

It needs an interactive terminal. When input or output is piped (`kunji do "…" | sh`, cron,
scripts) it exits with code 2 and runs nothing, also with `--dry-run`.

## The confirm card

```
 Command      find ~ -type f -size +100M -exec ls -lh {} +
 Shell        bash · Linux 6.1
 What it does Lists files larger than 100 MB under your home folder.
 Risk         low · read-only
```

A command with control characters (backspace, escape codes, text-direction overrides, zero-width characters) is
refused, because the card could not show it faithfully. A command kunji has no rule for shows
"not recognised, read it carefully" as its risk, whatever the model says.

Then one question: **Run**, **Edit** or **Cancel**. Cancel is the default, so pressing Enter
does not run anything. Esc, Ctrl+C and end of input all mean Cancel.

- **Run** runs exactly the text you saw, in the shell shown on the card.
- **Edit** opens the command in `$VISUAL` / `$EDITOR`. The edited command is checked again,
  shown again, and needs its own Run. Saving in the editor never runs it.
- A command rated **high** (or one kunji cannot check) asks for a second step: type `run`.

There is no `--yes`, `--run`, environment variable or config key that skips this, at any risk
level.

## Risk labels

The model labels its own command. Kunji also checks it with local rules (`rm`, `dd`, `sudo`,
`> file`, `curl … | sh`, `git reset --hard`, `Remove-Item -Recurse`, `del /s`, and more for
bash, PowerShell and cmd). The card shows both sets together. **The model cannot lower what the
rules found.** Pipes, `;`, `&&`, `$( )` and backticks are checked piece by piece. A command that
cannot be read with confidence (unbalanced quotes, here-documents, `eval`, a variable as the
command name) is shown as "could not be checked" and treated as high.

These rules are a warning layer, not a sandbox. A shell command can always be written to evade
a list of patterns. You reading the command is the real check, which is why it is always shown in
full and never rewritten between review and run.

## Which shell

Detected from `$SHELL` on macOS and Linux (WSL counts as Linux). On Windows kunji uses Git Bash
when `MSYSTEM` is set, cmd when `%PROMPT%` is set, otherwise PowerShell (`pwsh` first). This is a
guess, so the card always names the shell. Override it with `--shell` or
`kunji config set do.shell pwsh`. Commands run as `bash -c "…"`,
`pwsh -NoProfile -Command "…"` or `cmd /d /s /c "…"`, not through `/bin/sh`.

## While it runs

Output, errors and input go straight to your terminal, so colours, progress bars and "continue?
y/n" questions work. Ctrl+C goes to the command; kunji waits for it. At the end you see
`exit 0 in 1.4 s`, `killed by signal 15 (SIGTERM)`, or a hint when the command was not found.
Kunji exits with the command's exit code (128 plus the signal number if a signal ended it).

## Privacy

Sent to the model: your request, the shell and OS names, the current folder and your home
folder. Nothing else from your computer (no environment variables, no file lists). Stop the
folders from being sent with `kunji config set do.share_cwd false`. The first run prints this
once. Usage, cost and daily budgets work as for `kunji ask`.

The command runs with your environment **without** API keys: variables ending in `_API_KEY`
(including `KUNJI_*_API_KEY` and the provider variables) are removed, so a command like
`printenv` cannot print them.

History: the request, the command, its risk, what you chose and the exit code are saved like a
chat (title `do: …`). Command output is never saved. Use `--no-history` or
`kunji config set chat.history false` to turn it off.

## Limits

One command per request. No multi-line scripts, follow-up turns, or feeding output back to the
model. If the model's reply is not a single-line command, kunji shows the text and runs nothing.
There is no automatic retry, since each one costs money.
