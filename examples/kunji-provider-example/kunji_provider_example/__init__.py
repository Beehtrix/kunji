"""A minimal kunji provider plugin.

It talks HTTP like a real provider, but to a fake server built with `httpx.MockTransport`, so it
runs with no network and no account. Copy it as a starting point for a real provider: replace
`_fake_server` with real requests to your service and set `base_url` in `SPEC`.
"""

from __future__ import annotations

import json
from collections.abc import Iterator

import httpx

from kunji.plugin_api import (
    API_VERSION,
    Message,
    Provider,
    ProviderError,
    ProviderPlugin,
    ProviderSpec,
    StreamEvent,
    Usage,
    redact,
)

SPEC = ProviderSpec(
    id="example",
    name="Example plugin",
    kind="plugin",
    base_url="http://example.invalid/v1",
    env_vars=("EXAMPLE_API_KEY",),
)

MODELS = ["echo-1", "echo-2"]


def _fake_server(request: httpx.Request) -> httpx.Response:
    """Stands in for the provider's HTTP API. Requires a bearer key, like a real one."""
    if not request.headers.get("authorization", "").startswith("Bearer "):
        return httpx.Response(401, json={"error": "missing key"})
    if request.url.path.endswith("/models"):
        return httpx.Response(200, json={"models": MODELS})
    body = json.loads(request.content)
    last = body["messages"][-1]["content"] if body["messages"] else ""
    return httpx.Response(200, json={"text": f"echo: {last}"})


class ExampleProvider(Provider):
    def __init__(self, spec: ProviderSpec, api_key: str | None, **kwargs: object) -> None:
        # Ignore the transport kunji passes in: this plugin always talks to the fake server.
        # A real plugin keeps `transport` and `timeout` and passes them on unchanged.
        timeout = kwargs.get("timeout")
        super().__init__(
            spec,
            api_key,
            transport=httpx.MockTransport(_fake_server),
            timeout=timeout if isinstance(timeout, httpx.Timeout) else None,
        )

    def _headers(self) -> dict[str, str]:
        return {"authorization": f"Bearer {self.api_key}"}

    def list_models(self) -> list[str]:
        response = self.client.get(self._url("/models"), headers=self._headers())
        if response.status_code != 200:
            raise ProviderError(redact(f"HTTP {response.status_code}"), status=response.status_code)
        return list(response.json()["models"])

    def stream(
        self,
        model: str,
        messages: list[Message],
        system: str = "",
        max_tokens: int = 4096,
    ) -> Iterator[StreamEvent]:
        payload = {
            "model": model,
            "messages": [{"role": m.role, "content": m.content} for m in messages],
        }
        response = self.client.post(self._url("/chat"), headers=self._headers(), json=payload)
        if response.status_code != 200:
            raise ProviderError(redact(f"HTTP {response.status_code}"), status=response.status_code)
        text = response.json()["text"]
        for word in text.split(" "):
            yield StreamEvent(text=word + " ")
        # Final event: totals for the whole answer. `estimated=True` because the fake server
        # reports no token counts.
        yield StreamEvent(
            usage=Usage(
                input_tokens=sum(len(m.content.split()) for m in messages),
                output_tokens=len(text.split()),
                estimated=True,
            )
        )


def plugin() -> ProviderPlugin:
    return ProviderPlugin(api_version=API_VERSION, spec=SPEC, provider_class=ExampleProvider)
