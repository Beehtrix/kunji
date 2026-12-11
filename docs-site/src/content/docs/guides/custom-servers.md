---
title: "Custom servers"
description: "Step-by-step setup for LM Studio, vLLM and the llama.cpp server with kunji, plus fixes for the common errors: wrong port, missing /v1 and a server that is not running."
sidebar:
  order: 10
---

Any server that speaks the OpenAI chat-completions API works with kunji: LM Studio, vLLM,
LiteLLM, llama.cpp's server, or a company proxy. The sections below cover LM Studio, vLLM and
the llama.cpp server step by step, then the errors you are most likely to meet.

```bash
kunji providers add lmstudio --base-url http://localhost:1234/v1 --no-key --name "LM Studio"
```

## Add a server

```bash
kunji providers add lmstudio --base-url http://localhost:1234/v1 --no-key --name "LM Studio"
kunji keys add lmstudio
kunji chat -m lmstudio:<model>
```

Running Ollama, LM Studio, llama.cpp, vLLM or Jan? `kunji providers scan` finds them on this
computer (`127.0.0.1` only, and only when you run it), shows how many models each has, and offers
to save each one. `--yes` saves them all.

- **id** (`lmstudio`): your short name, lowercase letters, numbers and dashes.
- **`--base-url`**: the address that ends in `/v1` (the part before `/chat/completions`).
- **`--no-key`**: use this if the server doesn't need a key. Otherwise `kunji keys add <id>`
  asks for one and stores it in the keychain.

From the menu: **Providers and keys → Add a custom server**.

## Set up LM Studio, vLLM or llama.cpp

Each section shows how to start the server, the exact `kunji providers add` command, and how to
check that kunji can reach it.

### LM Studio

Tested with LM Studio's headless build (`llmster` 0.1.2-1 and its `lms` command) on Linux. The
desktop app starts the same server.

1. Download a model in LM Studio. From a terminal, use the `lms` command:

   ```bash
   lms get <model>
   ```

2. Start the server. In the desktop app, open the **Developer** tab and switch on
   **Start server**. Without the app:

   ```bash
   lms daemon up
   lms server start
   ```

   `lms` prints `Success! Server is now running on port 1234`.

3. Add it to kunji:

   ```bash
   kunji providers add lmstudio --base-url http://localhost:1234/v1 --no-key --name "LM Studio"
   kunji keys add lmstudio
   ```

   `kunji keys add` asks the server for its models. A line like
   `Verifying with LM Studio  2 models available` means kunji can reach it.

4. List the models and chat. Use a name from the list (LM Studio calls it the model identifier):

   ```bash
   kunji models lmstudio
   kunji chat -m lmstudio:<model>
   ```

LM Studio lists every downloaded model, including embedding models, which cannot chat.

LM Studio's documentation says that when you switch on **Require Authentication** in the server
settings (LM Studio 0.4.0 or newer), requests need an API token. In that case create a token in
LM Studio, leave out `--no-key`, and paste the token when `kunji keys add lmstudio` asks for it.
This step has not been tested.

### vLLM

Checked against the [vLLM 0.34.0 quickstart](https://docs.vllm.ai/en/stable/getting_started/quickstart/).
These commands have not been run against a live vLLM server, because vLLM needs a GPU or a recent
Linux for its CPU build. Corrections are welcome.

1. Install vLLM in a new virtual environment (Linux, Python 3.11 to 3.14, and an NVIDIA GPU for
   the default build), then start the server with a Hugging Face model:

   ```bash
   uv venv --python 3.12 --seed
   source .venv/bin/activate
   uv pip install vllm --torch-backend=auto
   vllm serve Qwen/Qwen2.5-1.5B-Instruct
   ```

   The server listens on `http://localhost:8000`. Change that with `--host` and `--port`.

2. Add it to kunji. The model name is the Hugging Face name you passed to `vllm serve`:

   ```bash
   kunji providers add vllm --base-url http://localhost:8000/v1 --no-key --name vLLM
   kunji keys add vllm
   kunji chat -m vllm:Qwen/Qwen2.5-1.5B-Instruct
   ```

3. If you started the server with `--api-key <key>` (or set `VLLM_API_KEY`), leave out
   `--no-key` and enter the same key when `kunji keys add vllm` asks for it:

   ```bash
   kunji providers add vllm --base-url http://localhost:8000/v1 --name vLLM
   kunji keys add vllm
   ```

vLLM hosts one model at a time. Chat needs a model with a chat template; without one, the server
answers every chat request with an error.

### llama.cpp server

Tested with llama.cpp build b12939 (`llama-server`, the Linux x86_64 release binary) and the model
`ggml-org/gemma-3-1b-it-GGUF`.

1. Get `llama-server` from the [llama.cpp releases](https://github.com/ggml-org/llama.cpp/releases)
   (or build it from source) and start it. `-hf` downloads the model from Hugging Face the first
   time:

   ```bash
   llama-server -hf ggml-org/gemma-3-1b-it-GGUF
   ```

   Look for `listening on http://127.0.0.1:9931` in its output. **The default port depends on the
   build.** Build b12939 uses `9931`; many guides assume `8080`, the default of earlier builds. Choose a port yourself with
   `--port 8080`, and use the port the server prints in the next step.

2. Add it to kunji:

   ```bash
   kunji providers add llamacpp --base-url http://localhost:9931/v1 --no-key --name "llama.cpp"
   kunji keys add llamacpp
   kunji chat -m llamacpp:ggml-org/gemma-3-1b-it-GGUF
   ```

   The server has one model, named after the model you started it with. `kunji keys add` finds
   it and saves it as the default model for this server.

3. If you started `llama-server` with `--api-key <key>`, leave out `--no-key`, run
   `kunji keys add llamacpp` and enter the same key.

## Fix common errors

| What you see | Cause and fix |
| --- | --- |
| `Could not reach <server>: ... Connection refused` | The server is not running, or the port in `--base-url` is wrong. Start the server and compare the port it prints with your `--base-url`. Windows and macOS word this error differently. |
| `<server>: not found (Not Found)` | Something answered, but not your server: the port belongs to another program, or the path is wrong. The address should end in `/v1`. |
| An empty answer, `No models matched.` from `kunji models`, or `UNVERIFIED` after `kunji keys add` | The address is missing `/v1`. LM Studio replies `Unexpected endpoint or method` with a success code, so kunji has no error to show. Add the server again with `/v1` at the end. llama.cpp also accepts addresses without `/v1`; use it anyway, so the same address works on every server. |
| `<server> rejected the API key (401)` | The server was started with an API key. If you added it with `--no-key`, first add it again without that flag (same `--base-url` and `--name`), because kunji sends no key to a server added with `--no-key`, even one set in `KUNJI_<ID>_API_KEY`. Then run `kunji keys add <id>` and enter the same key. To try a key for one command, set `KUNJI_<ID>_API_KEY`, for example `KUNJI_LLAMACPP_API_KEY`. |
| `No API key found for <server>` | You added the server without `--no-key` but did not store a key. Run `kunji keys add <id>`, or add the server again with `--no-key` if it needs none. |
| `LM Studio error (400): No models loaded` | LM Studio has no model by that name. Copy a name from `kunji models lmstudio`, or load one with `lms load <model>`. |
| `No secure OS keychain is available on this system` (Linux) | Install GNOME Keyring or KWallet, or set `KUNJI_<ID>_API_KEY` instead. |

To fix the address of a server you already added, run the same `kunji providers add` command
again with the new address, and keep the `--no-key` and `--name` options you used the first time.
It replaces the old entry, so leaving an option out resets it. `kunji config show` lists every
address.

## Other servers

Any server that speaks the OpenAI chat-completions API works the same way. Usual addresses:

| Server | Base URL |
| --- | --- |
| LM Studio | `http://localhost:1234/v1` |
| vLLM | `http://localhost:8000/v1` |
| LiteLLM proxy | `http://localhost:4000/v1` |
| llama.cpp server | `http://localhost:9931/v1` (earlier builds: `http://localhost:8080/v1`) |

## Security

Use `https://` for any server that isn't on your own computer or network. kunji warns when
you add a plain `http://` address on the internet, because your key would travel unencrypted.

## Remove a server

```bash
kunji providers remove lmstudio
```

## Point a built-in provider somewhere else

To send a built-in provider through a proxy, set its `base_url`:

```toml
[providers.openai]
base_url = "https://my-proxy.example.com/v1"
```
