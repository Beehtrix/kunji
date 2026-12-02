"""The stable surface for provider plugins.

A plugin is a separate package that registers an entry point in the `kunji.providers` group.
The entry point names a function that returns a `ProviderPlugin`. Import only from this module:
everything else in kunji is private and can change without notice.

    from kunji.plugin_api import API_VERSION, Provider, ProviderPlugin, ProviderSpec

    def plugin() -> ProviderPlugin:
        return ProviderPlugin(api_version=API_VERSION, spec=SPEC, provider_class=MyProvider)

`API_VERSION` changes its major number only for a breaking change. A plugin built for another
major version is skipped, and `kunji doctor` shows why.
"""

from __future__ import annotations

from kunji.keystore import redact
from kunji.providers.base import (
    API_VERSION,
    Message,
    Provider,
    ProviderError,
    ProviderPlugin,
    ProviderSpec,
    StreamEvent,
    Usage,
    token_count,
)

__all__ = [
    "API_VERSION",
    "Message",
    "Provider",
    "ProviderError",
    "ProviderPlugin",
    "ProviderSpec",
    "StreamEvent",
    "Usage",
    "redact",
    "token_count",
]
