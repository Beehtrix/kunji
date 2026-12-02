# kunji-provider-example

A minimal [kunji](https://github.com/testwithsuraj/kunji) provider plugin. It answers from a
fake server built with `httpx.MockTransport`, so it needs no network and no account.

```bash
pip install -e examples/kunji-provider-example
kunji config set plugins.allow example
kunji providers                      # "example" is listed with the kind "plugin"
export EXAMPLE_API_KEY=anything      # any non-empty value works
kunji ask -m example:echo-1 "hello"
kunji doctor                         # the Plugins row shows "example 0.1.0 loaded"
```

Copy this folder to start your own plugin, then replace the fake server in
`kunji_provider_example/__init__.py` with real requests. See `docs/PROVIDER_PLUGINS.md`.
