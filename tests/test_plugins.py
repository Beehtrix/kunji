"""Provider plugins found through the `kunji.providers` entry point group."""

import importlib.metadata
import json
from types import SimpleNamespace

import httpx
import pytest
from typer.testing import CliRunner

from kunji import checkin
from kunji.cli import app
from kunji.config import Config, ConfigError, validate_setting
from kunji.plugin_api import (
    API_VERSION,
    Message,
    Provider,
    ProviderError,
    ProviderPlugin,
    ProviderSpec,
    StreamEvent,
    Usage,
)
from kunji.providers import BUILTIN, all_specs, make_provider, resolve_ref
from kunji.providers import plugins as plugin_mod

runner = CliRunner()
SECRET = "sk-plugin-secret-1234567890"


class EchoProvider(Provider):
    """Talks to a fake HTTP server through the transport kunji hands in."""

    def list_models(self) -> list[str]:
        return [m["id"] for m in self.client.get("http://echo.test/models").json()]

    def stream(self, model, messages, system="", max_tokens=4096):
        body = self.client.post("http://echo.test/chat", json={"model": model}).json()
        yield StreamEvent(text=body["text"])
        yield StreamEvent(usage=Usage(input_tokens=3, output_tokens=2))


def echo_transport() -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/models":
            return httpx.Response(200, json=[{"id": "echo-1"}])
        return httpx.Response(200, json={"text": "hello from plugin"})

    return httpx.MockTransport(handler)


def make_spec(pid="echo", kind="plugin", **kw) -> ProviderSpec:
    return ProviderSpec(pid, kw.pop("name", "Echo"), kind, "http://echo.test", **kw)


def ok_factory(spec=None, cls=EchoProvider, api_version=API_VERSION):
    def plugin():
        return ProviderPlugin(api_version=api_version, spec=spec or make_spec(), provider_class=cls)

    return plugin


class FakeEP:
    def __init__(self, name, factory=None, version="0.1.0", load_error=None):
        self.name = name
        self.dist = SimpleNamespace(version=version)
        self._factory = factory
        self._load_error = load_error
        self.loaded = 0

    def load(self):
        self.loaded += 1
        if self._load_error:
            raise self._load_error
        return self._factory


@pytest.fixture(autouse=True)
def fresh_plugins():
    plugin_mod.reset_plugins()
    yield
    plugin_mod.reset_plugins()


@pytest.fixture
def install(monkeypatch):
    """install(*eps) makes those entry points visible; returns how often discovery ran."""
    calls = []

    def _install(*eps):
        def fake_entry_points(**kw):
            calls.append(kw)
            assert kw == {"group": "kunji.providers"}
            return list(eps)

        monkeypatch.setattr(importlib.metadata, "entry_points", fake_entry_points)
        return calls

    return _install


def cfg(allow=("echo",), enabled=True, **extra) -> Config:
    data = {"plugins": {"enabled": enabled, "allow": list(allow)}, **extra}
    return Config(data, Config.load().path)


def only_status(c: Config):
    (st,) = plugin_mod.load_plugins(c)
    return st


# Loading -------------------------------------------------------------------------


def test_allowed_plugin_loads_and_streams(install):
    install(FakeEP("echo", ok_factory(), version="2.3.4"))
    c = cfg()
    st = only_status(c)
    assert (st.state, st.version, st.provider_id) == ("loaded", "2.3.4", "echo")
    spec = all_specs(c)["echo"]
    assert spec.kind == "plugin"
    assert resolve_ref(c, "echo:echo-1")[0].id == "echo"
    with make_provider(spec, api_key="k", transport=echo_transport(), cfg=c) as prov:
        assert prov.list_models() == ["echo-1"]
        events = list(prov.stream("echo-1", [Message("user", "hi")]))
    assert events[0].text == "hello from plugin"
    assert events[-1].usage == Usage(input_tokens=3, output_tokens=2)


def test_plugin_gets_key_through_key_for(install, monkeypatch):
    seen = {}

    class KeyProvider(EchoProvider):
        def __init__(self, spec, api_key, **kw):
            seen["key"] = api_key
            super().__init__(spec, api_key, **kw)

    install(FakeEP("echo", ok_factory(make_spec(env_vars=("ECHO_API_KEY",)), KeyProvider)))
    monkeypatch.setenv("ECHO_API_KEY", SECRET)
    c = cfg()
    prov = make_provider(all_specs(c)["echo"], transport=echo_transport(), cfg=c)
    prov.close()
    assert seen["key"] == SECRET


def test_missing_key_for_plugin_is_a_provider_error(install):
    install(FakeEP("echo", ok_factory()))
    c = cfg()
    with pytest.raises(ProviderError, match="No API key"):
        make_provider(all_specs(c)["echo"], cfg=c)


def test_not_allowed_plugin_is_never_imported(install):
    ep = FakeEP("echo", ok_factory())
    install(ep)
    c = cfg(allow=())
    st = only_status(c)
    assert st.state == "not allowed"
    assert "kunji config set plugins.allow echo" in st.detail
    assert ep.loaded == 0
    assert "echo" not in all_specs(c)


def test_disabled_does_not_even_list_entry_points(install):
    calls = install(FakeEP("echo", ok_factory()))
    c = cfg(enabled=False)
    assert only_status(c).state == "disabled"
    assert calls == []
    assert "echo" not in all_specs(c)


def test_import_error_is_recorded(install):
    install(FakeEP("echo", load_error=ImportError("no module named boto3")))
    c = cfg()
    st = only_status(c)
    assert st.state == "failed" and "ImportError" in st.detail and "boto3" in st.detail
    assert "echo" not in all_specs(c)


def test_plugin_call_raising_is_recorded(install):
    def boom():
        raise RuntimeError("bad init")

    install(FakeEP("echo", boom))
    st = only_status(cfg())
    assert st.state == "failed" and "bad init" in st.detail


def test_wrong_api_major_is_skipped_with_reason(install):
    install(FakeEP("echo", ok_factory(api_version=API_VERSION + 1)))
    c = cfg()
    st = only_status(c)
    assert st.state == "incompatible" and str(API_VERSION + 1) in st.detail
    assert "echo" not in all_specs(c)


def test_same_major_with_minor_is_accepted(install):
    install(FakeEP("echo", ok_factory(api_version=f"{API_VERSION}.4")))
    assert only_status(cfg()).state == "loaded"


def test_not_a_plugin_object_is_skipped(install):
    install(FakeEP("echo", lambda: object()))
    st = only_status(cfg())
    assert st.state == "skipped" and "ProviderPlugin" in st.detail


@pytest.mark.parametrize("pid", sorted(BUILTIN)[:2])
def test_id_clash_with_builtin_is_skipped(install, pid):
    install(FakeEP("echo", ok_factory(make_spec(pid))))
    c = cfg()
    st = only_status(c)
    assert st.state == "skipped" and "built-in" in st.detail
    assert all_specs(c)[pid] == BUILTIN[pid]


def test_id_clash_with_custom_provider_is_skipped(install):
    install(FakeEP("echo", ok_factory(make_spec("mine"))))
    c = cfg(custom_providers={"mine": {"base_url": "http://localhost:1/v1"}})
    assert only_status(c).state == "skipped"
    assert all_specs(c)["mine"].custom is True


@pytest.mark.parametrize("pid", ["Bad_ID", "has space", "", "x" * 40])
def test_invalid_id_is_skipped(install, pid):
    install(FakeEP("echo", ok_factory(make_spec(pid))))
    st = only_status(cfg())
    assert st.state == "skipped" and "invalid provider id" in st.detail


def test_plugin_spec_must_have_kind_plugin(install):
    install(FakeEP("echo", ok_factory(make_spec(kind="openai"))))
    st = only_status(cfg())
    assert st.state == "skipped" and "kind" in st.detail


def test_provider_class_must_subclass_provider(install):
    install(FakeEP("echo", ok_factory(cls=dict)))
    assert only_status(cfg()).state == "skipped"


def test_two_plugins_with_the_same_id(install):
    install(FakeEP("a", ok_factory()), FakeEP("b", ok_factory()))
    states = [s.state for s in plugin_mod.load_plugins(cfg(allow=("a", "b")))]
    assert states == ["loaded", "skipped"]


def test_base_url_override_keeps_plugin_kind(install):
    install(FakeEP("echo", ok_factory()))
    c = cfg(providers={"echo": {"base_url": "http://other.test"}})
    spec = all_specs(c)["echo"]
    assert (spec.kind, spec.base_url) == ("plugin", "http://other.test")
    with make_provider(spec, api_key="k", transport=echo_transport(), cfg=c) as prov:
        assert prov.list_models() == ["echo-1"]


def test_base_url_override_reaches_the_plugin_provider(install):
    seen = []

    class UrlProvider(Provider):
        def list_models(self):
            seen.append(self.spec.base_url)
            return []

        def stream(self, model, messages, system="", max_tokens=4096):
            yield StreamEvent(text="")

    install(FakeEP("echo", ok_factory(cls=UrlProvider)))
    c = cfg(providers={"echo": {"base_url": "http://other.test"}})
    with make_provider(all_specs(c)["echo"], api_key="k", cfg=c) as prov:
        prov.list_models()
    assert seen == ["http://other.test"]


# Crashes -------------------------------------------------------------------------


class CrashProvider(Provider):
    def list_models(self):
        raise KeyError(f"lookup failed for {SECRET}")

    def stream(self, model, messages, system="", max_tokens=4096):
        yield StreamEvent(text="partial")
        raise ValueError(f"bad response, key was {SECRET}")


def _crash_provider(install, cls=CrashProvider):
    install(FakeEP("echo", ok_factory(cls=cls)))
    c = cfg()
    return make_provider(all_specs(c)["echo"], api_key=SECRET, transport=echo_transport(), cfg=c)


def test_crash_in_stream_becomes_redacted_provider_error(install):
    prov = _crash_provider(install)
    with pytest.raises(ProviderError) as info:
        list(prov.stream("m", [Message("user", "hi")]))
    assert "Echo plugin crashed" in info.value.message
    assert SECRET not in info.value.message and SECRET not in info.value.hint


def test_crash_in_list_models_becomes_redacted_provider_error(install):
    prov = _crash_provider(install)
    with pytest.raises(ProviderError) as info:
        prov.list_models()
    assert "Echo plugin crashed" in info.value.message
    assert SECRET not in info.value.message


def test_crash_in_constructor_becomes_provider_error(install):
    class Bad(EchoProvider):
        def __init__(self, *a, **kw):
            raise RuntimeError(f"cannot start with {SECRET}")

    install(FakeEP("echo", ok_factory(cls=Bad)))
    c = cfg()
    with pytest.raises(ProviderError) as info:
        make_provider(all_specs(c)["echo"], api_key=SECRET, cfg=c)
    assert "plugin crashed" in info.value.message and SECRET not in info.value.message


def test_provider_error_from_plugin_passes_through(install):
    class Limited(EchoProvider):
        def list_models(self):
            raise ProviderError("slow down", status=429, retryable=True, retry_after=3)

    prov = _crash_provider(install, Limited)
    with pytest.raises(ProviderError) as info:
        prov.list_models()
    assert (info.value.message, info.value.status, info.value.retry_after) == ("slow down", 429, 3)


def test_provider_error_from_plugin_is_redacted(install):
    class Leaky(EchoProvider):
        def list_models(self):
            raise ProviderError(f"bad key {SECRET}", status=401, hint=f"try {SECRET}")

        def stream(self, model, messages, system="", max_tokens=4096):
            raise ProviderError(f"bad key {SECRET}", status=401)
            yield  # pragma: no cover

    prov = _crash_provider(install, Leaky)
    with pytest.raises(ProviderError) as info:
        prov.list_models()
    assert SECRET not in info.value.message and SECRET not in info.value.hint
    assert info.value.status == 401
    with pytest.raises(ProviderError) as info:
        list(prov.stream("m", [Message("user", "hi")]))
    assert SECRET not in info.value.message


def test_provider_without_super_init_is_a_provider_error(install):
    class NoInit(EchoProvider):
        def __init__(self, *a, **k):
            pass

    install(FakeEP("echo", ok_factory(cls=NoInit)))
    c = cfg()
    with pytest.raises(ProviderError) as info:
        make_provider(all_specs(c)["echo"], api_key=SECRET, transport=echo_transport(), cfg=c)
    assert "plugin crashed" in info.value.message or "client" in info.value.message


def test_plugin_factory_calling_sys_exit_is_failed(install):
    def factory():
        raise SystemExit(3)

    install(FakeEP("echo", factory))
    st = only_status(cfg())
    assert st.state == "failed" and "plugin() raised" in st.detail


# Cache and config ------------------------------------------------------------------


def test_discovery_is_cached_and_reset(install):
    ep = FakeEP("echo", ok_factory())
    calls = install(ep)
    c = cfg()
    for _ in range(3):
        all_specs(c)
    assert len(calls) == 1 and ep.loaded == 1
    plugin_mod.reset_plugins()
    all_specs(c)
    assert len(calls) == 2


def test_changing_allow_list_takes_effect(install):
    ep = FakeEP("echo", ok_factory())
    install(ep)
    assert "echo" not in all_specs(cfg(allow=()))
    assert "echo" in all_specs(cfg(allow=("echo",)))


def test_allow_accepts_comma_separated_string(install):
    install(FakeEP("echo", ok_factory()))
    c = Config({"plugins": {"allow": " echo , other "}}, Config.load().path)
    assert "echo" in all_specs(c)


def test_defaults_load_nothing(install):
    ep = FakeEP("echo", ok_factory())
    install(ep)
    c = Config.load()
    assert c.get("plugins.enabled") is True and c.get("plugins.allow") == []
    assert "echo" not in all_specs(c) and ep.loaded == 0


def test_all_specs_unchanged_without_plugins(install):
    install()
    c = Config.load()
    assert all_specs(c) == BUILTIN


def test_config_validation():
    validate_setting("plugins.enabled", False)
    validate_setting("plugins.allow", "a,b")
    validate_setting("plugins.allow", ["a", "b"])
    with pytest.raises(ConfigError):
        validate_setting("plugins.enabled", "maybe")
    with pytest.raises(ConfigError):
        validate_setting("plugins.allow", 5)


def test_config_set_plugins_allow_via_cli(install):
    result = runner.invoke(app, ["config", "set", "plugins.allow", "a,b"])
    assert result.exit_code == 0, result.output
    assert plugin_mod.plugin_settings(Config.load()) == (True, ("a", "b"))
    result = runner.invoke(app, ["config", "set", "plugins.enabled", "false"])
    assert result.exit_code == 0, result.output
    assert plugin_mod.plugin_settings(Config.load())[0] is False


# CLI -----------------------------------------------------------------------------


def test_providers_marks_plugin_rows(install):
    install(FakeEP("echo", ok_factory()))
    Config.load().save()
    c = Config.load()
    c.set("plugins.allow", ["echo"])
    c.save()
    out = runner.invoke(app, ["providers"], terminal_width=160).output
    row = next(line for line in out.splitlines() if "echo" in line)
    assert "plugin" in row and "Echo" in row


def test_providers_unchanged_without_plugins(install):
    install()
    out = runner.invoke(app, ["providers"], terminal_width=160).output
    assert "plugin" not in out.lower()
    assert "openai" in out


def _doctor_json(monkeypatch):
    monkeypatch.setattr(checkin, "check_updates", lambda cfg, force=False: None)
    result = runner.invoke(app, ["doctor", "--json"])
    assert result.exit_code == 0, result.output
    return json.loads(result.stdout)


def test_doctor_shows_plugin_rows(install, monkeypatch):
    install(
        FakeEP("bedrock", ok_factory(make_spec("bedrock")), version="0.1.0"),
        FakeEP("foo", ok_factory(make_spec("foo"))),
        FakeEP("bar", load_error=ImportError("broken dependency")),
    )
    c = Config.load()
    c.set("plugins.allow", ["bedrock", "bar"])
    c.save()
    rows = [r for r in _doctor_json(monkeypatch) if r["name"].startswith("plugin")]
    text = json.dumps(rows)
    assert "bedrock 0.1.0" in text and "foo 0.1.0 not allowed" in text
    assert "bar 0.1.0 failed: import failed: ImportError: broken dependency" in text
    assert next(r for r in rows if "bar" in str(r["detail"]))["status"] == "warn"


def test_doctor_without_plugins_has_a_plugins_row(install, monkeypatch):
    install()
    rows = _doctor_json(monkeypatch)
    (row,) = [r for r in rows if r["name"] == "plugins"]
    assert row["status"] == "ok"


def test_doctor_text_output_for_plugins(install, monkeypatch):
    install(FakeEP("bedrock", ok_factory(make_spec("bedrock"))), FakeEP("foo", ok_factory()))
    monkeypatch.setattr(checkin, "check_updates", lambda cfg, force=False: None)
    c = Config.load()
    c.set("plugins.allow", ["bedrock"])
    c.save()
    out = runner.invoke(app, ["doctor"], terminal_width=160).output
    assert "bedrock 0.1.0 loaded" in out
    flat = " ".join(out.split())
    assert "foo 0.1.0 not allowed" in flat and "kunji config set plugins.allow bedrock,foo" in flat
