"""network.proxy and the HTTPS_PROXY / NO_PROXY environment variables. No real network."""

import json

import httpcore
import httpx
import pytest
from typer.testing import CliRunner

from kunji import catalog, checkin
from kunji.cli import app
from kunji.config import Config, ConfigError, validate_setting
from kunji.network import client_options, redact_proxy, redact_url
from kunji.providers import BUILTIN, make_provider

runner = CliRunner()
PROXY = "http://proxy.example.com:8080"
SECRET = "s3cr3t-pa55"
PROXY_WITH_PASSWORD = f"http://alice:{SECRET}@proxy.example.com:8080"


def route(client: httpx.Client, url: str) -> str | None:
    """The proxy URL this client would use for `url`, or None for a direct connection."""
    pool = client._transport_for_url(httpx.URL(url))._pool
    if isinstance(pool, httpcore.HTTPProxy):
        url = pool._proxy_url
        return f"{url.scheme.decode()}://{url.host.decode()}:{url.port}"
    assert isinstance(pool, httpcore.ConnectionPool)
    return None


def config_with_proxy(value: str | None = PROXY) -> Config:
    cfg = Config.load()
    if value:
        cfg.set("network.proxy", value)
    return cfg


class SpyClient(httpx.Client):
    """Records every client kunji creates and fails requests instead of sending them."""

    created: list = []

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        SpyClient.created.append(self)

    def send(self, request, **kwargs):
        raise httpx.ConnectError("no network in tests")


@pytest.fixture
def spy(monkeypatch):
    SpyClient.created = []
    monkeypatch.setattr(httpx, "Client", SpyClient)
    return SpyClient.created


# Setting passed to every kind of client -------------------------------------------------


@pytest.mark.parametrize("spec", [s for s in BUILTIN.values() if s.id != "ollama"])
def test_setting_is_used_by_every_provider(spec):
    with make_provider(spec, api_key="k", cfg=config_with_proxy()) as provider:
        assert route(provider.client, spec.base_url) == "http://proxy.example.com:8080"


def test_provider_without_setting_does_not_force_a_proxy():
    with make_provider(BUILTIN["openai"], api_key="k", cfg=config_with_proxy(None)) as provider:
        assert route(provider.client, BUILTIN["openai"].base_url) is None


def test_price_list_fetch_uses_setting(spy, real_fetch_json):
    with pytest.raises(httpx.ConnectError):
        real_fetch_json("https://example.com/prices.json", proxy=PROXY)
    assert route(spy[0], "https://example.com/prices.json") == "http://proxy.example.com:8080"


def test_catalog_refresh_passes_setting(monkeypatch):
    seen = []
    monkeypatch.setattr(
        catalog, "_fetch_json", lambda url, timeout=6.0, proxy=None: seen.append(proxy) or {}
    )
    catalog.refresh(config_with_proxy(), force=True)
    assert seen == [PROXY, PROXY]


def test_update_check_uses_setting(spy):
    assert checkin.check_updates(config_with_proxy(), force=True) is None
    assert route(spy[0], checkin.PYPI_JSON_URL) == "http://proxy.example.com:8080"


def test_checkin_uses_setting(spy):
    cfg = config_with_proxy()
    cfg.set("cloud.url", "https://cloud.example.com")
    checkin.checkin(cfg)
    assert route(spy[0], "https://cloud.example.com/v1/checkin") == "http://proxy.example.com:8080"


# Environment variables keep working ----------------------------------------------------------


@pytest.mark.parametrize("name", ["HTTPS_PROXY", "ALL_PROXY"])
def test_env_proxy_is_honoured_by_every_provider(monkeypatch, name):
    monkeypatch.setenv(name, "http://envproxy.example.com:3128")
    for spec in BUILTIN.values():
        if spec.id == "ollama":
            continue
        with make_provider(spec, api_key="k", cfg=Config.load()) as provider:
            assert route(provider.client, spec.base_url) == "http://envproxy.example.com:3128"


def test_env_proxy_is_honoured_for_prices_and_update_check(monkeypatch, spy, real_fetch_json):
    monkeypatch.setenv("HTTPS_PROXY", "http://envproxy.example.com:3128")
    with pytest.raises(httpx.ConnectError):
        real_fetch_json("https://example.com/prices.json")
    checkin.check_updates(Config.load(), force=True)
    cfg = Config.load()
    cfg.set("cloud.url", "https://cloud.example.com")
    checkin.checkin(cfg)
    assert len(spy) == 3
    for client in spy:
        assert route(client, "https://example.com/") == "http://envproxy.example.com:3128"


def test_env_no_proxy_is_honoured_without_setting(monkeypatch):
    monkeypatch.setenv("HTTPS_PROXY", "http://envproxy.example.com:3128")
    monkeypatch.setenv("NO_PROXY", "internal.example.com")
    with make_provider(BUILTIN["openai"], api_key="k", cfg=Config.load()) as provider:
        assert route(provider.client, "https://internal.example.com/v1") is None
        assert route(provider.client, "https://api.openai.com/v1") is not None


def test_setting_overrides_env_proxy(monkeypatch):
    monkeypatch.setenv("HTTPS_PROXY", "http://envproxy.example.com:3128")
    with make_provider(BUILTIN["openai"], api_key="k", cfg=config_with_proxy()) as provider:
        assert route(provider.client, "https://api.openai.com/v1") == (
            "http://proxy.example.com:8080"
        )


# Localhost and NO_PROXY bypass the setting ------------------------------------------------


def test_loopback_never_uses_the_proxy():
    with make_provider(BUILTIN["ollama"], cfg=config_with_proxy()) as provider:
        for url in (
            BUILTIN["ollama"].base_url,
            "http://localhost:11434/v1",
            "http://127.0.0.1:1234/v1",
            "http://[::1]:8000/v1",
        ):
            assert route(provider.client, url) is None, url
        assert route(provider.client, "http://models.example.com/v1") is not None


def test_no_proxy_env_bypasses_the_setting(monkeypatch):
    monkeypatch.setenv("NO_PROXY", "internal.example.com, .corp.test,10.1.2.3")
    with make_provider(BUILTIN["openai"], api_key="k", cfg=config_with_proxy()) as provider:
        for url in (
            "https://internal.example.com/v1",
            "https://llm.internal.example.com/v1",
            "https://gpu.corp.test/v1",
            "http://10.1.2.3:8000/v1",
        ):
            assert route(provider.client, url) is None, url
        assert route(provider.client, "https://api.openai.com/v1") is not None
        assert (
            route(provider.client, "https://corp.test/v1") is not None
        )  # ".corp.test" is subdomains


def test_no_proxy_star_disables_the_setting(monkeypatch):
    monkeypatch.setenv("no_proxy", "*")
    with make_provider(BUILTIN["openai"], api_key="k", cfg=config_with_proxy()) as provider:
        assert route(provider.client, "https://api.openai.com/v1") is None


def test_test_transport_is_not_replaced_by_the_proxy():
    transport = httpx.MockTransport(lambda request: httpx.Response(200))
    with make_provider(
        BUILTIN["openai"], api_key="k", transport=transport, cfg=config_with_proxy()
    ) as provider:
        assert provider.client._transport_for_url(httpx.URL("https://x.test/")) is transport


def test_client_options_empty_without_proxy():
    assert client_options(None) == {}
    assert client_options("") == {}


# Validation ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "value",
    [
        "proxy.example.com:8080",
        "socks5://proxy.example.com:1080",
        "ftp://proxy.example.com",
        "http://",
        "http://proxy.example.com:99999",
        "http://proxy.example.com:abc",
        "http://proxy.example.com/path",
        5,
        True,
    ],
)
def test_validate_rejects_bad_proxy(value):
    with pytest.raises(ConfigError, match="network.proxy"):
        validate_setting("network.proxy", value)


@pytest.mark.parametrize("value", [PROXY, "https://proxy.example.com", PROXY_WITH_PASSWORD, ""])
def test_validate_accepts_good_proxy(value):
    validate_setting("network.proxy", value)


def test_config_set_proxy_validates_and_hides_password():
    ok = runner.invoke(app, ["config", "set", "network.proxy", PROXY])
    assert ok.exit_code == 0
    assert Config.load().get("network.proxy") == PROXY
    bad = runner.invoke(app, ["config", "set", "network.proxy", f"socks5://u:{SECRET}@h:1080"])
    assert bad.exit_code == 2
    assert "network.proxy" in bad.output and SECRET not in bad.output
    assert Config.load().get("network.proxy") == PROXY


def test_config_commands_hide_proxy_password():
    result = runner.invoke(app, ["config", "set", "network.proxy", PROXY_WITH_PASSWORD])
    assert result.exit_code == 0
    assert Config.load().get("network.proxy") == PROXY_WITH_PASSWORD  # stored as given
    assert "alice:****@proxy.example.com" in result.output
    for args in (["get", "network.proxy"], ["show"]):
        out = runner.invoke(app, ["config", *args])
        assert out.exit_code == 0 and SECRET not in out.output, args
        assert "alice:****@proxy.example.com" in " ".join(out.output.split()), args
    assert SECRET not in result.output


def test_invalid_proxy_in_config_toml_is_ignored():
    cfg = Config.load()
    cfg.set("network.proxy", "not a url")
    assert cfg.proxy is None
    with make_provider(BUILTIN["openai"], api_key="k", cfg=cfg) as provider:
        assert route(provider.client, "https://api.openai.com/v1") is None


# Redaction ------------------------------------------------------------------------------------


def test_redact_url():
    assert redact_url(PROXY_WITH_PASSWORD) == "http://alice:****@proxy.example.com:8080"
    assert redact_url(PROXY) == PROXY
    assert redact_url("http://alice@proxy.example.com") == "http://alice@proxy.example.com"
    assert SECRET not in redact_url(f"http://:{SECRET}@proxy.example.com")


def test_redact_proxy_in_text():
    text = f"cannot connect to {PROXY_WITH_PASSWORD} (password {SECRET})"
    out = redact_proxy(text, PROXY_WITH_PASSWORD)
    assert SECRET not in out and "alice:****@proxy.example.com" in out


def test_network_errors_do_not_leak_proxy_password():
    def handler(request):
        raise httpx.ConnectError(f"tunnel to {PROXY_WITH_PASSWORD} failed")

    provider = make_provider(
        BUILTIN["openai"],
        api_key="k",
        transport=httpx.MockTransport(handler),
        cfg=config_with_proxy(),
    )
    provider.proxy = PROXY_WITH_PASSWORD
    err = provider._network_error(httpx.ConnectError(f"tunnel to {PROXY_WITH_PASSWORD} failed"))
    assert SECRET not in err.message and "alice:****@" in err.message


# kunji doctor -------------------------------------------------------------------------------


@pytest.fixture
def offline(monkeypatch):
    monkeypatch.setattr(checkin, "check_updates", lambda cfg, force=False: None)


def doctor_json() -> dict:
    result = runner.invoke(app, ["doctor", "--json"])
    assert result.exit_code == 0
    return {"checks": {c["name"]: c for c in json.loads(result.stdout)}, "raw": result.output}


def test_doctor_proxy_none(offline):
    out = doctor_json()
    assert out["checks"]["proxy"]["detail"] == "none"
    assert "Proxy: none" in runner.invoke(app, ["doctor"]).output


def test_doctor_shows_setting_and_hides_password(offline):
    cfg = Config.load()
    cfg.set("network.proxy", PROXY_WITH_PASSWORD)
    cfg.save()
    live = runner.invoke(app, ["doctor"])
    text = " ".join(live.output.split())
    assert "alice:****@proxy.example.com:8080" in text
    assert "network.proxy setting" in text
    assert SECRET not in live.output
    out = doctor_json()
    assert "alice:****@proxy.example.com:8080" in out["checks"]["proxy"]["detail"]
    assert "network.proxy setting" in out["checks"]["proxy"]["detail"]
    assert SECRET not in out["raw"]


def test_doctor_shows_env_proxy_and_hides_password(offline, monkeypatch):
    monkeypatch.setenv("HTTPS_PROXY", PROXY_WITH_PASSWORD)
    live = runner.invoke(app, ["doctor"])
    text = " ".join(live.output.split())
    assert "alice:****@proxy.example.com:8080" in text
    assert "HTTPS_PROXY environment variable" in text
    out = doctor_json()
    assert "HTTPS_PROXY environment variable" in out["checks"]["proxy"]["detail"]
    assert SECRET not in live.output + out["raw"]


def test_doctor_json_scrubs_ip_proxy_hosts(offline):
    cfg = Config.load()
    cfg.set("network.proxy", "http://bob:pw123456@10.9.8.7:3128")
    cfg.save()
    detail = doctor_json()["checks"]["proxy"]["detail"]
    assert "10.9.8.7" not in detail and "pw123456" not in detail


def test_doctor_warns_about_invalid_proxy_setting(offline):
    cfg = Config.load()
    cfg.set("network.proxy", f"socks5://u:{SECRET}@h:1080")
    cfg.save()
    out = doctor_json()
    assert out["checks"]["proxy"]["status"] == "warn"
    assert SECRET not in out["raw"]
