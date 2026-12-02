"""The example plugin in examples/kunji-provider-example works through kunji's plugin system."""

import importlib.machinery
import importlib.metadata
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from typer.testing import CliRunner

from kunji.cli import app
from kunji.config import Config
from kunji.plugin_api import Message
from kunji.providers import all_specs, make_provider
from kunji.providers import plugins as plugin_mod

EXAMPLE = Path(__file__).resolve().parent.parent / "examples" / "kunji-provider-example"
runner = CliRunner()


@pytest.fixture(autouse=True)
def fresh_plugins():
    plugin_mod.reset_plugins()
    yield
    plugin_mod.reset_plugins()


def cfg() -> Config:
    return Config({"plugins": {"allow": ["example"]}}, Config.load().path)


@pytest.fixture
def example_module(monkeypatch):
    """Import the example from its folder, so the test needs no installation."""
    monkeypatch.syspath_prepend(str(EXAMPLE))
    monkeypatch.delitem(sys.modules, "kunji_provider_example", raising=False)
    import kunji_provider_example

    yield kunji_provider_example
    sys.modules.pop("kunji_provider_example", None)


def test_example_streams_without_network(example_module, monkeypatch):
    ep = SimpleNamespace(
        name="example", dist=SimpleNamespace(version="0.1.0"), load=lambda: example_module.plugin
    )
    monkeypatch.setattr(importlib.metadata, "entry_points", lambda **kw: [ep])
    c = cfg()
    spec = all_specs(c)["example"]
    assert spec.kind == "plugin"
    with make_provider(spec, api_key="anything", cfg=c) as prov:
        assert prov.list_models() == ["echo-1", "echo-2"]
        events = list(prov.stream("echo-1", [Message("user", "hello world")]))
    assert "".join(e.text or "" for e in events).strip() == "echo: hello world"
    assert events[-1].usage is not None and events[-1].usage.estimated


def test_installed_example_is_found_by_entry_point(monkeypatch):
    """Needs `pip install -e examples/kunji-provider-example` (CI does this)."""
    try:
        importlib.metadata.distribution("kunji-provider-example")
    except importlib.metadata.PackageNotFoundError:
        pytest.skip("kunji-provider-example is not installed")
    monkeypatch.setenv("EXAMPLE_API_KEY", "anything")
    result = runner.invoke(app, ["config", "set", "plugins.allow", "example"])
    assert result.exit_code == 0, result.output
    providers = runner.invoke(app, ["providers"])
    assert "Example plugin" in providers.output
    answer = runner.invoke(app, ["ask", "-m", "example:echo-1", "--raw", "hello there"])
    assert answer.exit_code == 0, answer.output
    assert "echo: hello there" in answer.output


def test_example_files_exist():
    assert (EXAMPLE / "pyproject.toml").is_file()
    assert importlib.machinery.PathFinder.find_spec("kunji_provider_example", [str(EXAMPLE)])
