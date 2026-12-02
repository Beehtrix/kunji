import pytest
from typer.testing import CliRunner

from kunji.chat import configured_refs
from kunji.cli import app
from kunji.config import Config
from kunji.engine import fallback_chain
from kunji.providers import BUILTIN, ProviderError, expand_alias, resolve_ref

runner = CliRunner()


def _cfg(**aliases: str) -> Config:
    cfg = Config.load()
    for name, target in aliases.items():
        cfg.set(f"aliases.{name}", target)
    return cfg


def test_resolve_ref_expands_alias():
    spec, model = resolve_ref(_cfg(fast="groq:llama-3.3-70b-versatile"), "fast")
    assert (spec.id, model) == ("groq", "llama-3.3-70b-versatile")


def test_model_id_with_colon_survives():
    cfg = _cfg(local="ollama:llama3:8b")
    assert resolve_ref(cfg, "local")[1] == "llama3:8b"


def test_default_model_can_be_an_alias():
    cfg = _cfg(fast="groq:llama")
    cfg.set("default_model", "fast")
    assert resolve_ref(cfg, None)[1] == "llama"


def test_provider_id_beats_alias():
    cfg = _cfg(groq="openai:gpt-4.1")
    cfg.set("providers.groq", {"default_model": "llama"})
    spec, model = resolve_ref(cfg, "groq")
    assert (spec.id, model) == ("groq", "llama")


def test_full_ref_is_never_an_alias():
    assert expand_alias(_cfg(fast="groq:llama"), "fast:other") == "fast:other"


def test_alias_to_alias_is_an_error():
    cfg = Config.load()
    cfg.data["aliases"] = {"a": "b", "b": "groq:x"}
    with pytest.raises(ProviderError, match="must point to a provider:model"):
        resolve_ref(cfg, "a")


def test_unknown_name_lists_aliases():
    with pytest.raises(ProviderError) as exc:
        resolve_ref(_cfg(fast="groq:llama"), "nope")
    assert "Aliases: fast" in exc.value.hint


def test_fallback_accepts_alias():
    cfg = _cfg(local="ollama:qwen")
    cfg.set("fallback", ["local"])
    chain = fallback_chain(cfg, BUILTIN["openai"], "gpt")
    assert [f"{s.id}:{m}" for s, m in chain] == ["openai:gpt", "ollama:qwen"]


def test_broken_fallback_alias_is_skipped():
    cfg = Config.load()
    cfg.data["aliases"] = {"bad": "nocolon"}
    cfg.set("fallback", ["bad"])
    assert len(fallback_chain(cfg, BUILTIN["openai"], "gpt")) == 1


def test_configured_refs_include_aliases():
    assert "fast" in configured_refs(_cfg(fast="groq:llama"))


def test_config_set_alias_roundtrip():
    result = runner.invoke(app, ["config", "set", "aliases.fast", "groq:llama"])
    assert result.exit_code == 0
    assert Config.load().get("aliases.fast") == "groq:llama"


@pytest.mark.parametrize("name", ["my.fast", "Fast", "a:b", "-x", ""])
def test_config_set_rejects_bad_alias_name(name):
    result = runner.invoke(app, ["config", "set", f"aliases.{name}", "groq:llama"])
    assert result.exit_code == 2


@pytest.mark.parametrize("target", ["groq", "groq:", "other-alias", "5"])
def test_config_set_rejects_bad_alias_target(target):
    result = runner.invoke(app, ["config", "set", "aliases.fast", target])
    assert result.exit_code == 2


def test_config_set_warns_when_alias_shadows_provider():
    result = runner.invoke(app, ["config", "set", "aliases.groq", "openai:gpt-4.1"])
    assert result.exit_code == 0
    assert "provider wins" in result.output


def test_use_stores_resolved_ref():
    Config.load()
    runner.invoke(app, ["config", "set", "aliases.local", "ollama:qwen"])
    assert runner.invoke(app, ["use", "local"]).exit_code == 0
    assert Config.load().get("default_model") == "ollama:qwen"


def test_price_and_context_lookups_use_resolved_ref():
    from kunji.catalog import Catalog

    cfg = _cfg(fast="groq:llama")
    cfg.set("pricing.groq:llama.input", 1.0)
    cfg.set("pricing.groq:llama.output", 2.0)
    spec, model = resolve_ref(cfg, "fast")
    price = Catalog(cfg).price_for(spec.id, model)
    assert price is not None and price.input == 1.0


def test_compare_expands_and_dedupes_aliases(monkeypatch):
    seen = []
    monkeypatch.setattr("kunji.compare.run_compare", lambda cfg, p, refs: seen.append(refs))
    runner.invoke(app, ["config", "set", "aliases.fast", "groq:llama"])
    runner.invoke(app, ["compare", "hi", "-m", "fast", "-m", "groq:llama", "-m", "openai:gpt"])
    assert seen == [["groq:llama", "openai:gpt"]]


def test_default_refs_expand_and_dedupe_default_alias(monkeypatch):
    from kunji.compare import default_refs

    cfg = _cfg(fast="groq:llama")
    cfg.set("default_model", "fast")
    cfg.set("providers.groq", {"default_model": "llama"})
    monkeypatch.setenv("GROQ_API_KEY", "k")
    assert default_refs(cfg) == ["groq:llama"]


def test_models_without_provider_expands_default_alias(monkeypatch):
    seen = []

    def fake_make_provider(spec, cfg=None, **kw):
        seen.append(spec.id)
        raise ProviderError("stop")

    monkeypatch.setattr("kunji.cli.make_provider", fake_make_provider)
    runner.invoke(app, ["config", "set", "aliases.fast", "groq:llama"])
    runner.invoke(app, ["config", "set", "default_model", "fast"])
    runner.invoke(app, ["models"])
    assert seen == ["groq"]


@pytest.mark.parametrize("name", ["on", "off", "123", "yes"])
def test_config_set_default_model_keeps_string(name):
    runner.invoke(app, ["config", "set", f"aliases.{name}", "groq:llama"])
    assert runner.invoke(app, ["config", "set", "default_model", name]).exit_code == 0
    cfg = Config.load()
    assert cfg.get("default_model") == name
    assert resolve_ref(cfg, None)[1] == "llama"


def test_resolve_ref_tolerates_non_string_default():
    cfg = Config.load()
    cfg.set("default_model", 123)
    with pytest.raises(ProviderError):
        resolve_ref(cfg, None)
