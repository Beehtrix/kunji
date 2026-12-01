# Configuration

Settings live in `config.toml` (find it with `kunji config path`). Edit the file directly
or use `kunji config set <key> <value>`. API keys are never stored here.

```toml
default_model = "anthropic:claude-sonnet-4-5"   # provider:model
fallback = ["groq:llama-3.3-70b-versatile", "ollama:qwen2.5"]

[chat]
system_prompt = ""        # default system prompt
max_tokens = 4096         # max tokens per answer
history = true            # save chats on this computer (kunji history)
keep_days = 0             # delete chats unused for this many days, when starting a chat or the menu (0 = off)

[display]
currency = "USD"          # USD, INR, EUR, GBP, JPY or any code
usd_rate = 1.0            # how many units of your currency per 1 USD
max_width = 100           # cap for content width on wide terminals

[budget.daily]            # in your display currency
all = 5                   # all providers combined
openai = 2

[updates]
check = true              # daily PyPI version check

[network]
catalog = true            # fetch public price lists (24h cache)
max_retry_wait = 10       # on HTTP 429, wait up to this many seconds (Retry-After) and retry once; 0 = never wait/retry
timeout = 180             # max seconds to wait for data from a provider (first token, and between chunks); raise for slow local models
connect_timeout = 10      # seconds to wait for a connection to open

[cloud]
url = ""                  # kunji cloud (empty = off)
checkin = true

[providers.openai]        # written by `kunji keys add`
default_model = "gpt-4o-mini"
added = "2026-11-02T17:00:00+00:00"
# base_url = "https://my-proxy.example.com/v1"   # optional override

[custom_providers.lmstudio]   # written by `kunji providers add`
name = "LM Studio"
base_url = "http://localhost:1234/v1"
needs_key = false

[pricing."openai:gpt-4o-mini"]  # your own price override, USD per 1M tokens
input = 0.15
output = 0.60
# optional: cached input prices, same unit. If left out, cached input is priced at `input`.
# cache_read = 0.075
# cache_write = 0.15

[context_limits]   # your own context window size, in tokens (whole number above 0)
"openai:gpt-4o-mini" = 128000
```

### Rate limits (HTTP 429)
When a provider answers 429 with a `Retry-After` header (whole seconds or an HTTP date) and the wait is no longer than `network.max_retry_wait` seconds (default 10), `kunji chat` shows a countdown ("Rate limited, retrying in 4 s… (ctrl+c to skip)") and repeats the same request once. Press ctrl+c to skip the wait and go straight to your fallback model. A second 429, a longer wait, a missing or invalid header all fall back immediately. A `Retry-After` of 0 (or a date already past) retries once immediately. Set `max_retry_wait = 0` to turn this off: kunji never waits or retries. The `x-ratelimit-reset-*` headers are not used.

### Timeouts
`network.timeout` is the longest kunji waits for a provider to send more data (default 180): the gap before the first token and between later chunks, not a total deadline, so a long answer that keeps streaming is never cut off. Big local models (Ollama on a laptop) can take longer than that before the first token: raise it, e.g. `kunji config set network.timeout 600`. A small value makes kunji give up quickly instead. `network.connect_timeout` (default 10) is how long kunji waits to open the connection. Both must be positive numbers of seconds, at most 86400 (one day); `kunji config set` rejects anything else, and a bad value written into `config.toml` by hand is ignored and the default is used. When a request times out, the error names the setting to raise. These apply to every provider request (for example chat, `kunji ask`, `kunji compare`, `kunji models`, `kunji test` and `kunji keys test`); price lists and update checks keep their own short limits.

### How Prices are Found
Kunji needs to know how much a model costs to track your budgets and display live costs. Because model prices change frequently, Kunji uses a three-tier fallback system to find the price. **The first match wins:**

1. **Your overrides:** You can manually set a price in this config file using the `[pricing."provider:model"]` format (see the example below). This is checked first and overrides everything else.
2. **Kunji's catalog:** If you haven't set an override, Kunji checks its built-in, curated list of prices. This list is maintained by the Kunji team for popular models.
3. **OpenRouter:** If the model isn't in the curated list, Kunji will fetch the public pricing data from OpenRouter's model list. This data is cached locally for 24 hours to avoid constant network requests.

*Note: All prices in the config and catalog are represented in **USD per 1 million tokens**, regardless of the display currency you choose.*

### Context window warning
`kunji chat` warns once when a conversation reaches 75% of the model's context window, for example `! This chat is ~150k tokens; claude-sonnet-4-5's limit is ~200k. /new starts fresh.` It then suggests `/new` or a model with a bigger window. Kunji adds the last answer's real input and output token counts to an estimate for the messages added since. If the provider gave no token count, it estimates from the history. Window sizes come from OpenRouter's public model list, cached with the prices for 24 hours (no extra request). A size in `[context_limits]` overrides that list. When no size is known, for example a local model, there is no warning. `/new` resets the warning.

## Examples

```bash
kunji config set display.currency INR
kunji config set display.usd_rate 84
kunji config set chat.max_tokens 8192
kunji config set fallback '["groq:llama-3.3-70b-versatile"]'
kunji config set updates.check false
kunji config set context_limits.openai:gpt-4.1 100000
kunji config unset chat.system_prompt
```

## Custom OpenAI-compatible servers

See [Custom providers](CUSTOM_PROVIDERS.md) for a short guide on adding LM Studio, vLLM, or any OpenAI-compatible server (URL, provider id, model reference, and API key).

## Environment variables

| Variable | Purpose |
| --- | --- |
| `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, … | Provider keys (override the keychain) |
| `KUNJI_<PROVIDER>_API_KEY` | Key for any provider, e.g. `KUNJI_LMSTUDIO_API_KEY` |
| `KUNJI_HOME` | Keep config, data and cache in one folder |
| `NO_COLOR` | Disable colours |
