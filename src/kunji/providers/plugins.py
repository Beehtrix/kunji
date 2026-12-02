"""Provider plugins found through the `kunji.providers` entry point group.

Plugins are arbitrary code, so nothing is imported unless its entry point name is listed in
`plugins.allow`, and `plugins.enabled = false` turns the whole thing off. Discovery reads only the
metadata of installed packages; nothing is loaded from the current directory or from config paths.
A plugin that fails to import, to build its plugin object or to validate is skipped and the reason
is kept for `kunji doctor`.
"""

from __future__ import annotations

import importlib.metadata
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

from kunji.config import Config
from kunji.keystore import redact
from kunji.providers.base import (
    API_VERSION,
    Message,
    Provider,
    ProviderError,
    ProviderPlugin,
    ProviderSpec,
    StreamEvent,
)

GROUP = "kunji.providers"
KIND = "plugin"

# status values
LOADED = "loaded"
NOT_ALLOWED = "not allowed"
DISABLED = "disabled"
FAILED = "failed"
INCOMPATIBLE = "incompatible"
SKIPPED = "skipped"


@dataclass(frozen=True)
class PluginStatus:
    name: str  # entry point name
    state: str
    detail: str = ""
    version: str = ""
    provider_id: str = ""

    @property
    def problem(self) -> bool:
        return self.state in (FAILED, INCOMPATIBLE, SKIPPED)


@dataclass(frozen=True)
class _Loaded:
    statuses: tuple[PluginStatus, ...]
    plugins: dict[str, ProviderPlugin]  # by provider id


_cache: dict[tuple[bool, tuple[str, ...], tuple[str, ...]], _Loaded] = {}
_last: _Loaded | None = None


def reset_plugins() -> None:
    """Forget everything that was discovered (used by tests)."""
    global _last
    _cache.clear()
    _last = None


def plugin_settings(cfg: Config) -> tuple[bool, tuple[str, ...]]:
    """(enabled, allowed entry point names). `plugins.allow` may be a list or "a,b"."""
    enabled = cfg.get("plugins.enabled", True) is not False
    raw = cfg.get("plugins.allow") or []
    items = raw.split(",") if isinstance(raw, str) else raw if isinstance(raw, list) else []
    allow = tuple(dict.fromkeys(s.strip() for s in items if isinstance(s, str) and s.strip()))
    return enabled, allow


def _reserved_ids(cfg: Config) -> tuple[str, ...]:
    from kunji.providers.registry import BUILTIN

    custom = cfg.get("custom_providers") or {}
    return tuple(sorted({*BUILTIN, *(str(k) for k in custom)}))


def _reason(exc: BaseException) -> str:
    lines = str(exc).strip().splitlines()
    text = lines[0] if lines else ""
    return f"{type(exc).__name__}: {text}" if text else type(exc).__name__


def _major(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        head = value.strip().split(".", 1)[0]
        return int(head) if head.isascii() and head.isdigit() else None
    return None


def _version(ep: Any) -> str:
    dist = getattr(ep, "dist", None)
    return str(getattr(dist, "version", "") or "")


def _check(obj: object) -> str | None:
    """Why this plugin object must be skipped, or None. Raises nothing."""
    from kunji.providers.registry import valid_provider_id

    if not isinstance(obj, ProviderPlugin):
        return "plugin() did not return a ProviderPlugin"
    spec = obj.spec
    if not isinstance(spec, ProviderSpec):
        return "spec is not a ProviderSpec"
    if not isinstance(spec.id, str) or not valid_provider_id(spec.id):
        return f"invalid provider id {spec.id!r} (use lowercase letters, numbers and dashes)"
    if spec.kind != KIND:
        return f"spec.kind must be '{KIND}' (got {spec.kind!r})"
    if not isinstance(spec.name, str) or not spec.name:
        return "spec.name must be a non-empty string"
    if not (isinstance(obj.provider_class, type) and issubclass(obj.provider_class, Provider)):
        return "provider_class must be a subclass of Provider"
    return None


def load_plugins(cfg: Config) -> tuple[PluginStatus, ...]:
    return _load(cfg).statuses


def _load(cfg: Config) -> _Loaded:
    global _last
    enabled, allow = plugin_settings(cfg)
    reserved = _reserved_ids(cfg)
    key = (enabled, allow, reserved)
    cached = _cache.get(key)
    if cached is None:
        cached = _discover(enabled, allow, reserved)
        _cache[key] = cached
    _last = cached
    return cached


def _discover(enabled: bool, allow: tuple[str, ...], reserved: tuple[str, ...]) -> _Loaded:
    if not enabled:
        return _Loaded((PluginStatus("", DISABLED, "plugins.enabled is false"),), {})
    try:
        eps = sorted(importlib.metadata.entry_points(group=GROUP), key=lambda e: e.name)
    except Exception as exc:  # noqa: BLE001 - broken metadata must not stop kunji
        return _Loaded((PluginStatus("", FAILED, f"could not list plugins ({_reason(exc)})"),), {})
    statuses: list[PluginStatus] = []
    plugins: dict[str, ProviderPlugin] = {}
    for ep in eps:
        name, version = ep.name, _version(ep)
        if name not in allow:
            statuses.append(
                PluginStatus(
                    name,
                    NOT_ALLOWED,
                    f"kunji config set plugins.allow {','.join([*allow, name])}",
                    version,
                )
            )
            continue
        try:
            factory = ep.load()
        except BaseException as exc:  # noqa: BLE001 - includes SystemExit from a bad module
            if isinstance(exc, KeyboardInterrupt):
                raise
            statuses.append(PluginStatus(name, FAILED, f"import failed: {_reason(exc)}", version))
            continue
        try:
            obj = factory()
        except BaseException as exc:  # noqa: BLE001 - includes SystemExit from plugin()
            if isinstance(exc, KeyboardInterrupt):
                raise
            statuses.append(PluginStatus(name, FAILED, f"plugin() raised {_reason(exc)}", version))
            continue
        try:
            problem = _check(obj)
            if problem is None:
                major = _major(getattr(obj, "api_version", None))
                if major is None or major != API_VERSION:
                    got = getattr(obj, "api_version", None)
                    statuses.append(
                        PluginStatus(
                            name,
                            INCOMPATIBLE,
                            f"built for plugin API {got!r}, this kunji supports {API_VERSION}",
                            version,
                        )
                    )
                    continue
                spec_id = obj.spec.id
                if spec_id in reserved:
                    problem = f"id '{spec_id}' is already a built-in or custom provider"
                elif spec_id in plugins:
                    problem = f"id '{spec_id}' is already used by another plugin"
        except Exception as exc:  # noqa: BLE001
            problem = f"validation failed: {_reason(exc)}"
        if problem is not None:
            statuses.append(PluginStatus(name, SKIPPED, problem, version))
            continue
        plugins[obj.spec.id] = obj
        statuses.append(PluginStatus(name, LOADED, "", version, obj.spec.id))
    return _Loaded(tuple(statuses), plugins)


def plugin_specs(cfg: Config) -> dict[str, ProviderSpec]:
    return {pid: p.spec for pid, p in _load(cfg).plugins.items()}


def plugin_for(spec: ProviderSpec, cfg: Config | None = None) -> ProviderPlugin:
    loaded = _load(cfg) if cfg is not None else _last
    plugin = loaded.plugins.get(spec.id) if loaded is not None else None
    if plugin is None:
        raise ProviderError(
            f"The plugin for {spec.name} is not loaded.",
            hint="Check it with: kunji doctor",
        )
    return plugin


class GuardedProvider(Provider):
    """Wraps a plugin's provider so a crash becomes a ProviderError instead of a traceback."""

    def __init__(self, inner: Provider, spec: ProviderSpec, api_key: str | None) -> None:
        # The inner provider owns the HTTP client; share it rather than building a second one.
        self._inner = inner
        self.spec = spec
        self.api_key = api_key
        self.client = inner.client
        self.proxy = inner.proxy

    def _clean(self, exc: ProviderError) -> ProviderError:
        """The plugin's error with the API key removed from its text; other fields are kept."""
        exc.message = redact(exc.message, self.api_key)
        exc.hint = redact(exc.hint, self.api_key)
        return exc

    def _crash(self, exc: Exception) -> ProviderError:
        detail = redact(str(exc), self.api_key) or type(exc).__name__
        return ProviderError(
            f"{self.spec.name} plugin crashed: {type(exc).__name__}: {detail}",
            hint="This is a bug in the plugin. Check it with: kunji doctor",
        )

    def close(self) -> None:
        try:
            self._inner.close()
        except Exception as exc:  # noqa: BLE001
            raise self._crash(exc) from None

    def list_models(self) -> list[str]:
        try:
            return list(self._inner.list_models())
        except ProviderError as exc:
            raise self._clean(exc) from None
        except Exception as exc:  # noqa: BLE001
            raise self._crash(exc) from None

    def stream(
        self,
        model: str,
        messages: list[Message],
        system: str = "",
        max_tokens: int = 4096,
    ) -> Iterator[StreamEvent]:
        try:
            yield from self._inner.stream(model, messages, system, max_tokens)
        except ProviderError as exc:
            raise self._clean(exc) from None
        except Exception as exc:  # noqa: BLE001
            raise self._crash(exc) from None


def build_provider(
    plugin: ProviderPlugin, spec: ProviderSpec, api_key: str | None, **kwargs: Any
) -> GuardedProvider:
    """Build the plugin's provider from the effective spec (config overrides applied)."""
    try:
        inner = plugin.provider_class(spec, api_key, **kwargs)
    except ProviderError as exc:
        exc.message = redact(exc.message, api_key)
        exc.hint = redact(exc.hint, api_key)
        raise
    except Exception as exc:  # noqa: BLE001
        raise _setup_crash(spec, api_key, exc) from None
    try:
        return GuardedProvider(inner, spec, api_key)
    except Exception as exc:  # noqa: BLE001 - e.g. a provider that skipped super().__init__()
        raise _setup_crash(spec, api_key, exc) from None


def _setup_crash(spec: ProviderSpec, api_key: str | None, exc: Exception) -> ProviderError:
    detail = redact(str(exc), api_key) or type(exc).__name__
    return ProviderError(
        f"{spec.name} plugin crashed: {type(exc).__name__}: {detail}",
        hint="This is a bug in the plugin. Check it with: kunji doctor",
    )
