---
title: "Troubleshooting"
description: "Fixes for common kunji problems, such as pip not recognized, kunji not recognized, invalid API key, rate limits, keychain errors and Ollama not running."
sidebar:
  order: 1
---

Start with:

```bash
kunji doctor
```

It checks Python, your settings folder, the keychain and your providers, and says what's
wrong.

## Installing

The easiest fix for almost every install problem is the one-line installer. It doesn't need
Python or pip and adds `kunji` to your PATH for you:

- Windows (PowerShell): `irm https://kunji.iamsuraj.me/install.ps1 | iex`
- macOS / Linux: `curl -fsSL https://kunji.iamsuraj.me/install.sh | sh`

### `kunji` isn't found right after the installer

Your terminal was open before the PATH changed. Close it and open a new one. On macOS and
Linux you can also run the `export PATH=…` line the installer printed. The command is
lowercase: `kunji`.

### `Could not find platform independent libraries` or `No module named 'encodings'`

An older kunji, from an earlier `pip install kunji`, runs instead of the one the installer
set up, and the Python it belongs to is broken. See which copies you have:

```bash
where kunji
```

Delete every line that isn't `...\.local\bin\kunji.exe`, for example:

```bash
del "%LOCALAPPDATA%\Programs\Python\Python314\Scripts\kunji.exe"
```

Then run the installer again. It now puts its own copy first on your PATH and warns about
older copies.

### `irm` or `iex` is not recognized

You're in Command Prompt, not PowerShell. Run:
`powershell -ExecutionPolicy ByPass -c "irm https://kunji.iamsuraj.me/install.ps1 | iex"`.

### The installer says it couldn't download uv

Something blocks `astral.sh` (a firewall, proxy or no internet). Try another network, or
install with pip below.

### `'pip' is not recognized` or `Fatal error in launcher`

Your `pip` command points to a Python that's missing or moved. Run pip through Python:

```bash
python -m pip install kunji
```

If `python` isn't found either, try `py -m pip install kunji`, or reinstall Python from
[python.org](https://www.python.org/downloads/) with **"Add python.exe to PATH"** ticked.

### `'kunji' is not recognized`

pip installed kunji but put it in a folder that isn't on your PATH. Use the one-line
installer above, or run it through Python, which always works:

```bash
python -m kunji
```

To fix it for good on Windows, find the folder with `python -m pip show -f kunji` (look for
`Scripts\kunji.exe`) and add that `Scripts` folder to PATH, or reinstall Python with the PATH
box ticked.

### `error: externally-managed-environment` (Linux)

Your system Python is managed by the OS, so pip won't install into it. Use the installer
(`curl -fsSL https://kunji.iamsuraj.me/install.sh | sh`) or `pipx install kunji`.

## Keys and providers

### `rejected the API key (401)`

The key is wrong, expired or has no credit. Create a new key on the provider's site and run
`kunji keys add <provider>` again. Check with `kunji keys test`.

### `rate limit or quota reached (429)`

You've hit the provider's limit or run out of credit. Wait a minute, check your billing on
the provider's site, or set a [fallback model](/docs/guides/fallback/).

### `not found (404)`

The model name is wrong or not available to your account. List real names with
`kunji models <provider>`.

### `No API key found for …`

Add one with `kunji keys add <provider>`, or set the provider's
[environment variable](/docs/reference/environment-variables/).

### `No secure OS keychain is available` or `No OS keychain found`

kunji stores keys in your OS keychain. Headless Linux, servers, containers and often WSL
have none. `kunji doctor` then shows:

```text
! No OS keychain found  use environment variables for keys
```

The simplest fix is to give kunji the key through an environment variable instead. On
Linux with a desktop you can also install a keyring. Both are below.

**Use an environment variable.** kunji reads these names, first match wins:

- The provider's own variable: `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `GROQ_API_KEY`,
  `OPENROUTER_API_KEY`, `DEEPSEEK_API_KEY`, `MISTRAL_API_KEY`, `XAI_API_KEY`,
  `TOGETHER_API_KEY`, `DEEPINFRA_API_KEY`. Gemini accepts `GEMINI_API_KEY` or
  `GOOGLE_API_KEY`.
- `KUNJI_<PROVIDER>_API_KEY` for any provider: the provider id in capitals, with `-` turned
  into `_`. Examples: `KUNJI_GROQ_API_KEY`, `KUNJI_LAB_API_KEY`. A custom server added with
  `kunji providers add` has no variable of its own, so this is the one to use for it.

Environment variables win over the keychain. Try one for a single run:

```bash
GROQ_API_KEY=your-key kunji doctor
```

`kunji doctor` still prints `No OS keychain found`, but the provider now shows up, and
`kunji keys list` shows the variable name under Source. To make it permanent, add the line
to your shell's startup file, then open a new terminal:

```bash
echo 'export GROQ_API_KEY=your-key' >> ~/.bashrc
```

The file is plain text, so keep it private (`chmod 600 ~/.bashrc` if others can read your
home folder). Never commit it. If you log in through a login shell (for example over SSH)
and the key is missing, make sure `~/.bash_profile` loads `~/.bashrc`. It does if it
contains `source ~/.bashrc`. Other shells use their own file, such as `~/.zshrc`.

`kunji keys add` can't save a key without a keychain, so you don't need it on such a
system.

**Check the result.** Run `kunji doctor`. Under providers you should see the one you set.
`kunji keys test` sends a small request to confirm the key is accepted.

**Install a keyring (Linux with a desktop).** Install a Secret Service provider such as
GNOME Keyring or KWallet, log in to the desktop so it is unlocked, then run `kunji doctor`.
When the `Keychain:` line shows a ✓ (for example `✓ Keychain: <backend>`), `kunji keys add <provider>`
works. A ✗ after the backend name means the keychain was found but saving a key failed.
This route and WSL are not covered by the tests below.

*Tested on:* Amazon Linux 2023 in a container, as root, with Python 3.11 and kunji 0.1.4.
There was no keychain. The environment variable steps above, including `~/.bashrc` with
`bash -ic` and `bash -lc`, behaved as described. A keyring could not be installed there
(no package access), so that part is untested.

### `Could not reach Ollama`

Start Ollama (open the app or run `ollama serve`) and check `ollama list` shows a model.

### `Could not reach …` (any provider)

Check your internet connection, VPN or proxy. If you're behind a company proxy, tell kunji
about it in one of two ways:

- Set the environment variable before you run kunji, for example
  `export HTTPS_PROXY=http://proxy.example.com:8080` (Windows PowerShell:
  `$env:HTTPS_PROXY = "http://proxy.example.com:8080"`). This works for every provider, the price
  lists and the update check. Also set `NO_PROXY=localhost,127.0.0.1,::1` so a local Ollama or
  LM Studio doesn't go through the proxy. A login goes in the URL:
  `http://user:password@proxy.example.com:8080`.
- Or set it only for kunji: `kunji config set network.proxy http://proxy.example.com:8080`.
  This wins over the environment variables. It has to be an `http://` or `https://` URL
  (SOCKS isn't supported) and cannot contain a password, because `config.toml` is plain text.
  If your proxy needs a password, use the environment variable (`HTTPS_PROXY` for `https://`
  addresses, `HTTP_PROXY` for `http://` ones, or `ALL_PROXY` for both). An unusable value is
  ignored, with a warning on stderr.

With `network.proxy`, requests to loopback addresses (`localhost`, `127.0.0.1`, `::1` and the rest
of `127.0.0.0/8`) never go through the proxy, and neither do hosts in `NO_PROXY`. With only
environment variables, list those hosts in `NO_PROXY` yourself. To switch a proxy off, unset the
setting and the variables, or set `NO_PROXY=*`. Run `kunji doctor` to see which proxy kunji uses
for HTTPS requests and where it comes from; passwords are shown as `****`. `kunji upgrade` uses
the installer, which reads `HTTPS_PROXY` but not the kunji setting.

## Chatting

### Colours look wrong or boxes are broken

Use **Windows Terminal** instead of the old Command Prompt window, and a font with box
characters (Cascadia Mono is the default). To turn colours off: `set NO_COLOR=1`.

### `Daily budget reached`

You've hit a limit you set. Raise it (`kunji budget set openai 5`) or remove it
(`kunji budget clear openai`).

### Costs show `—`

kunji doesn't know that model's price. See
[When a price is unknown](/docs/guides/costs-and-budgets/#when-a-price-is-unknown).

## Upgrading

### `kunji upgrade` says I'm up to date, but there's a new version

The check is cached for a day. Run the installer again, or `uv tool upgrade kunji`
(pip installs: `python -m pip install --upgrade kunji`).

### Upgrade fails on Windows with a "file in use" error

Close every kunji window and run `kunji upgrade` again from a new terminal.

## Still stuck?

[Open an issue](https://github.com/testwithsuraj/kunji/issues/new/choose) with the output of
`kunji doctor` and `kunji version`. **Never paste your API key.**
