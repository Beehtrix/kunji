# Write a provider plugin

A provider plugin is a separate Python package that adds a provider to kunji. Install it, allow
it, and it works like a built-in provider: `kunji providers`, `kunji keys add`, chat, `ask`,
`compare`, budgets and the cost meter.

A complete, runnable example lives in
[`examples/kunji-provider-example`](../examples/kunji-provider-example). It uses
`httpx.MockTransport`, so it needs no network and no account.

## Use a plugin

```bash
uv tool install kunji --with kunji-provider-bedrock    # or: pipx inject kunji kunji-provider-bedrock
kunji config set plugins.allow bedrock                 # nothing loads until you allow it
kunji providers                                        # the new provider is marked "plugin"
kunji keys add bedrock
kunji doctor                                           # the Plugins row shows loaded, not allowed or failed
```

The plugin must be installed into the same Python environment as kunji. The standalone binary
(`kunji-linux-x86_64`, `kunji-macos-*`, `kunji-windows-*.exe`) cannot load plugins. Use the
`pip`, `pipx` or `uv tool` install.

## Write one

Register an entry point in the `kunji.providers` group. It names a function that returns a
`ProviderPlugin`:

```toml
# pyproject.toml
[project.entry-points."kunji.providers"]
bedrock = "kunji_provider_bedrock:plugin"
```

```python
# kunji_provider_bedrock/__init__.py
from kunji.plugin_api import API_VERSION, Provider, ProviderPlugin, ProviderSpec

SPEC = ProviderSpec(
    id="bedrock", name="Amazon Bedrock", kind="plugin",
    base_url="https://bedrock.example.com", env_vars=("BEDROCK_API_KEY",),
)

class BedrockProvider(Provider):
    def list_models(self) -> list[str]: ...
    def stream(self, model, messages, system="", max_tokens=4096): ...

def plugin() -> ProviderPlugin:
    return ProviderPlugin(api_version=API_VERSION, spec=SPEC, provider_class=BedrockProvider)
```

### The interface

Import only from `kunji.plugin_api`. Everything else in kunji is private and can change without
notice. It exports `Provider`, `ProviderSpec`, `ProviderPlugin`, `Message`, `StreamEvent`,
`Usage`, `ProviderError`, `redact`, `token_count` and `API_VERSION`.

- `spec.kind` must be `"plugin"`. `spec.id` must be lowercase letters, numbers and dashes.
- `list_models() -> list[str]` returns the model ids.
- `stream(model, messages, system, max_tokens)` yields `StreamEvent(text=...)` for each piece of
  the answer, then one final `StreamEvent(usage=Usage(...))`. `input_tokens` and `output_tokens`
  are totals. `cached_tokens`, `cache_write_tokens` and `reasoning_tokens` are subsets of them.
  Set `estimated=True` if the service reports no counts.
- `Provider.__init__(spec, api_key, transport, timeout, proxy)` builds `self.client`, an
  `httpx.Client` with kunji's proxy and timeout settings. Keep those arguments if you override
  `__init__`. Tests pass an `httpx.MockTransport` as `transport`.
  `_url`, `_error_from_response` and `_network_error` are available for HTTP services.

### Errors

Raise `ProviderError(message, status=..., retryable=..., hint=..., retry_after=...)` so retries,
fallback models and budgets behave as they do for built-in providers. Any other exception
escaping a plugin becomes `ProviderError("<name> plugin crashed: ...")`, so chat shows an error
instead of a traceback.

### Version rule

`API_VERSION` is `1`. A new minor or patch change never breaks a plugin. Only a breaking change
raises the major number. A plugin whose `api_version` has a different major number is skipped,
and `kunji doctor` says why.

### Keys

kunji looks up the key (environment variables in `spec.env_vars`, or the OS keychain) and passes
it as `api_key`. `kunji keys add <id>` works unchanged. Never read the keychain yourself, never
log or print a key, and pass any text you put in an error through `redact()`. If the service
needs no key, set `needs_key=False`.

Only providers with one secret fit this interface. Credentials made of several parts (for example
AWS access key, secret and region) are not supported yet. A plugin can read those from the
environment itself, with `needs_key=False`.

## Security

Plugins are arbitrary code with the same access as kunji, including your keys for the provider
they serve.

- Nothing is imported unless its entry point name is in `plugins.allow` (default: empty).
- `kunji config set plugins.enabled false` turns plugins off completely.
- Discovery reads only the metadata of installed packages. Nothing loads from the current
  directory or from a config path.
- A plugin cannot replace a built-in or custom provider id. It is skipped and `doctor` warns.
- The allow list matches the entry point name only. If two installed packages register the same
  name, both count as allowed, so check what is installed (`pip list`) before allowing a name.
- A `ProviderError` raised by a plugin has your API key removed from its message and hint before
  it is shown, but you should still call `redact()` yourself.
- Install plugins only from authors you trust.

## When something goes wrong

Import errors, errors in `plugin()` and an invalid spec are caught. The plugin is skipped and
`kunji doctor` shows `<name> failed: <reason>`. The other providers keep working.

## Not supported yet

Multi-part credentials, a `kunji plugins` command, plugin-supplied prices and context limits,
and signature checks on plugins.
