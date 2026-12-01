---
title: "Example config files"
description: "Ready-to-copy config.toml examples for kunji: free only, costs in rupees, local only with Ollama, and a multi-provider power setup."
sidebar:
  order: 13
---

Copy the example closest to your setup into your `config.toml`, then change the model names
to the ones you use. Find the file with `kunji config path`. Every setting is explained in
[Configuration](/docs/reference/configuration/).

API keys are never stored in `config.toml`. Add them with `kunji keys add <provider>`.
After editing, run `kunji doctor` to check the setup. A missing key or an Ollama that is not
running shows up there; that is expected until you finish setting them up.

## Free only

Gemini on its free tier first, Groq on its free tier if Gemini is rate-limited, and
[Ollama](/docs/guides/local-models-ollama/) on your own computer as the last resort.

```toml
default_model = "gemini:gemini-2.0-flash"
fallback = ["groq:llama-3.3-70b-versatile", "ollama:llama3.2"]

[chat]
max_tokens = 2048
```

Add the keys with `kunji keys add gemini` and `kunji keys add groq`, and run
`ollama pull llama3.2` once. Free tiers have rate limits, so the
[fallback](/docs/guides/fallback/) matters here. Model names and limits change, so check the
provider's page for what is free today.

## India

Costs in rupees, with a daily limit in rupees. `usd_rate` is how many rupees one US dollar
buys, so update it now and then.

```toml
default_model = "openai:gpt-4o-mini"

[display]
currency = "INR"
usd_rate = 84

[budget.daily]
all = 200
```

kunji warns you at 80% of the limit. See [Costs and budgets](/docs/guides/costs-and-budgets/).

## Local only

Only Ollama, and nothing else leaves your computer. This turns off the daily price list
download and the daily update check.

```toml
default_model = "ollama:llama3.2"

[updates]
check = false

[network]
catalog = false
```

With the price list off, models that are not in kunji's built-in prices show an unknown cost.
Turning off the update check only stops the notices; you can still run `kunji upgrade`.

## Power user

Several providers, a fallback chain, a daily limit for each provider plus one for everything
together, and a custom context window and price for one model.

```toml
default_model = "anthropic:claude-sonnet-4-5"
fallback = [
  "openai:gpt-4o",
  "groq:llama-3.3-70b-versatile",
  "ollama:llama3.2",
]

[chat]
system_prompt = "Answer briefly. Show code before explanation."
max_tokens = 8192
history = true

[display]
currency = "USD"
max_width = 100

[budget.daily]
all = 10
anthropic = 5
openai = 3
groq = 1

[context_limits]
"groq:llama-3.3-70b-versatile" = 128000

[pricing."groq:llama-3.3-70b-versatile"]
input = 0.59
output = 0.79
```

Prices under `[pricing]` are in US dollars per 1 million tokens. Budgets are in your display
currency, here US dollars.
