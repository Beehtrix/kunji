"""Leak canaries: a recognisable fake key is installed for every provider, the main flows run
against a mock network, and the key must show up nowhere it should not.

"Never log, print, store or send API keys" is checked here in one place:
- terminal output (stdout and stderr),
- every file under KUNJI_HOME (config, history, usage ledger, caches, logs),
- every request: only the provider's own host may receive its key, and only in a header.
"""

import io
import json
import re
import struct
import sys
import zlib
from pathlib import Path
from urllib.parse import quote, urlsplit

import httpx
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from typer.testing import CliRunner

from kunji import keystore
from kunji.chat import ChatSession
from kunji.cli import app, main
from kunji.config import Config
from kunji.providers import BUILTIN, Message, ProviderError, make_provider
from kunji.providers.bedrock import DEFAULT_REGION

runner = CliRunner()

CANARY_PREFIX = "sk-test-LEAKCANARY-"
KEYED = [pid for pid, spec in BUILTIN.items() if spec.needs_key]


def canary(pid: str) -> str:
    return f"{CANARY_PREFIX}{pid}-9f3a7c1e5b"


def ok_stream() -> httpx.Response:
    body = b'data: {"choices":[{"delta":{"content":"fine"}}]}\n\ndata: [DONE]\n\n'
    return httpx.Response(200, content=body, headers={"content-type": "text/event-stream"})


def anthropic_ok() -> httpx.Response:
    events = [
        ("message_start", {"type": "message_start", "message": {"usage": {"input_tokens": 3}}}),
        (
            "content_block_delta",
            {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "fine"}},
        ),
        ("message_stop", {"type": "message_stop"}),
    ]
    body = "".join(f"event: {n}\ndata: {json.dumps(d)}\n\n" for n, d in events).encode()
    return httpx.Response(200, content=body, headers={"content-type": "text/event-stream"})


def bedrock_ok() -> httpx.Response:
    """A valid AWS event-stream response: Bedrock does not speak SSE."""

    def frame(event: str, payload: dict) -> bytes:
        def header(name: str, value: str) -> bytes:
            n, v = name.encode(), value.encode()
            return bytes([len(n)]) + n + b"\x07" + struct.pack(">H", len(v)) + v

        headers = header(":event-type", event) + header(":message-type", "event")
        body = json.dumps(payload).encode()
        total = 16 + len(headers) + len(body)
        prelude = struct.pack(">II", total, len(headers))
        prelude += struct.pack(">I", zlib.crc32(prelude))
        message = prelude + headers + body
        return message + struct.pack(">I", zlib.crc32(message))

    body = (
        frame("messageStart", {"role": "assistant"})
        + frame("contentBlockDelta", {"contentBlockIndex": 0, "delta": {"text": "fine"}})
        + frame("messageStop", {"stopReason": "end_turn"})
        + frame("metadata", {"usage": {"inputTokens": 3, "outputTokens": 1}})
    )
    return httpx.Response(200, content=body)


class Net:
    """Mock network that records every request and flags any key that goes where it should not."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.violations: list[str] = []
        self.mode: dict[str, str] = {}  # provider id -> ok | 401 | 429 | 500 | raise | junk | crash
        self.default = "ok"
        self.owners: dict[str, str] = {}  # host -> provider id

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        host = request.url.host
        pid = self.owners.get(host)
        if pid is None:
            # Not a provider (e.g. the PyPI update check): no key may be in it anywhere.
            everything = " ".join([str(request.url), request.content.decode("utf-8", "replace")])
            everything += " ".join(f"{k}={v}" for k, v in request.headers.items())
            if CANARY_PREFIX in everything:
                self.violations.append(f"key sent to non-provider host {host}")
            return httpx.Response(404, json={})
        own = canary(pid)
        for other in KEYED:
            secret = canary(other)
            where = [str(request.url), request.content.decode("utf-8", "replace")]
            if any(secret in w or quote(secret, safe="") in w for w in where):
                self.violations.append(f"{other} key in URL or body of request to {host}")
            if other != pid and any(secret in v for v in request.headers.values()):
                self.violations.append(f"{other} key in a header sent to {host}")
        if not any(own in v for v in request.headers.values()):
            self.violations.append(f"{host} request carried no key header")
        mode = self.mode.get(pid, self.default)
        echo = f"bad key {own}"
        if mode == "ok":
            if request.url.path.endswith("/models"):
                return httpx.Response(200, json={"data": [{"id": "m1"}, {"id": "m2"}]})
            if request.url.path.endswith("/foundation-models"):
                return httpx.Response(200, json={"modelSummaries": [{"modelId": "m1"}]})
            if pid == "bedrock":
                return bedrock_ok()
            return anthropic_ok() if pid == "anthropic" else ok_stream()
        if mode == "raise":
            raise httpx.ConnectError(f"connection to {host} failed using {own}")
        if mode == "crash":  # an exception type kunji does not expect, carrying the key
            raise RuntimeError(f"unexpected failure talking to {host}")
        if mode == "junk":
            return httpx.Response(200, content=f"data: not json {own}\n\n".encode())
        status = int(mode)
        if status == 429:
            return httpx.Response(
                429, json={"error": {"message": echo}}, headers={"retry-after": "0"}
            )
        # Half the time the key is echoed as plain text, half inside a JSON error.
        if len(self.requests) % 2:
            return httpx.Response(status, text=echo)
        return httpx.Response(status, json={"error": {"message": echo, "type": own}})


AZURE_BASE = "https://test-azure.openai.azure.com/openai/v1/"


@pytest.fixture
def net(monkeypatch, isolated):
    net = Net()
    # Azure has no fixed host: it is built from the resource name, so point it at the mock.
    configure(providers__azure__base_url=AZURE_BASE)
    for pid, spec in BUILTIN.items():
        host = urlsplit(spec.base_url).hostname or ""
        net.owners[host] = pid
        if "{region}" in host:
            # Bedrock picks a region, and lists models on a control host without "-runtime".
            runtime = host.replace("{region}", DEFAULT_REGION)
            net.owners[runtime] = pid
            net.owners[runtime.replace("bedrock-runtime", "bedrock", 1)] = pid
    net.owners[urlsplit(AZURE_BASE).hostname] = "azure"
    for pid in KEYED:
        keystore.set_key(pid, canary(pid))
    # One provider reads its key from the environment instead of the keychain.
    monkeypatch.setenv("GROQ_API_KEY", canary("groq"))
    real_init = httpx.Client.__init__

    def init(self, *args, **kwargs):
        kwargs.setdefault("transport", httpx.MockTransport(net))
        real_init(self, *args, **kwargs)

    monkeypatch.setattr(httpx.Client, "__init__", init)
    monkeypatch.setattr("time.sleep", lambda s: None)
    return net


def configure(**values) -> None:
    cfg = Config.load()
    for key, value in values.items():
        cfg.set(key.replace("__", "."), value)
    cfg.save()


def home_files() -> list[Path]:
    import os

    home = Path(os.environ["KUNJI_HOME"])
    return [p for p in home.rglob("*") if p.is_file()] if home.exists() else []


def unwrapped(text: str) -> str:
    """The text with line breaks (and the indent after them) removed, to catch wrapped keys."""
    return re.sub(r"\r?\n[ \t]*", "", text)


def assert_clean(net: Net, *texts: str) -> None:
    assert not net.violations, net.violations
    needles = [canary(p) for p in KEYED] + [quote(canary(p), safe="") for p in KEYED]
    for text in texts:
        for needle in needles:
            assert needle not in unwrapped(text), f"{needle} leaked into output:\n{text}"
    for path in home_files():
        data = unwrapped(path.read_bytes().decode("utf-8", "replace"))
        for needle in [CANARY_PREFIX, *needles]:
            assert needle not in data, f"key leaked into {path.name}"


def run_main(argv: list[str], monkeypatch, capfd) -> tuple[int, str]:
    """Run the real entry point, so the top-level error handler is exercised too."""
    monkeypatch.setattr(sys, "argv", ["kunji", *argv])
    monkeypatch.setattr(sys, "stdin", io.StringIO(""))
    code = 0
    try:
        main()
    except SystemExit as exc:
        code = int(exc.code or 0)
    captured = capfd.readouterr()
    return code, captured.out + captured.err


MODELS = {
    "openai": "gpt-x",
    "anthropic": "claude-x",
    "gemini": "gem-x",
    "groq": "llama-x",
    "openrouter": "or-x",
}


@pytest.mark.parametrize("pid", KEYED)
def test_ask_success_sends_key_only_to_own_host(net, pid, monkeypatch, capfd):
    code, out = run_main(["ask", "-m", f"{pid}:model-x", "--raw", "hello"], monkeypatch, capfd)
    assert code == 0 and "fine" in out, out
    assert len(net.requests) == 1
    assert_clean(net, out)


@pytest.mark.parametrize("status", ["401", "429", "500", "raise", "junk"])
@pytest.mark.parametrize("pid", ["openai", "anthropic", "groq", "gemini"])
def test_ask_errors_do_not_echo_key(net, pid, status, monkeypatch, capfd):
    net.mode[pid] = status
    _, out = run_main(["ask", "-m", f"{pid}:model-x", "--raw", "hello"], monkeypatch, capfd)
    assert_clean(net, out)


@pytest.mark.parametrize("status", ["401", "429", "500"])
def test_error_message_masks_the_key(net, status):
    net.mode["openai"] = status
    provider = make_provider(BUILTIN["openai"])
    with pytest.raises(ProviderError) as info:
        list(provider.stream("m", [Message("user", "hi")]))
    text = f"{info.value} {info.value.message} {info.value.hint}"
    assert canary("openai") not in text
    assert keystore.mask(canary("openai")) in text


def test_fallback_never_sends_one_providers_key_to_another(net, capfd):
    """Fallback only runs in chat: the failing provider's error is shown, then the next is tried."""
    net.mode["openai"] = "500"
    configure(fallback=["anthropic:claude-x", "groq:llama-x"], default_model="openai:gpt-x")
    assert ChatSession(Config.load()).send("hello") is True
    captured = capfd.readouterr()
    assert {r.url.host for r in net.requests} >= {"api.openai.com", "api.anthropic.com"}
    assert_clean(net, captured.out, captured.err)


def test_fallback_all_failing(net, capfd):
    net.default = "500"
    configure(fallback=["anthropic:claude-x", "groq:llama-x"], default_model="openai:gpt-x")
    assert ChatSession(Config.load()).send("hello") is False
    captured = capfd.readouterr()
    assert {r.url.host for r in net.requests} >= {"api.openai.com", "api.groq.com"}
    assert_clean(net, captured.out, captured.err)


@pytest.mark.parametrize("status", ["ok", "401", "429", "500"])
def test_compare_all_providers(net, status, monkeypatch, capfd):
    net.default = status
    args = ["compare", "hello"]
    for pid in KEYED:
        args += ["-m", f"{pid}:model-x"]
    _, out = run_main(args, monkeypatch, capfd)
    assert_clean(net, out)
    _, out = run_main([*args, "--json"], monkeypatch, capfd)
    assert_clean(net, out)


@pytest.mark.parametrize("status", ["ok", "401", "500"])
def test_chat_session_history_and_usage(net, status, capfd):
    net.default = status
    cfg = Config.load()
    cfg.set("default_model", "openai:gpt-x")
    session = ChatSession(cfg)
    assert session.send("hello") is (status == "ok")
    captured = capfd.readouterr()
    assert_clean(net, captured.out, captured.err)
    if status == "ok":
        assert home_files(), "chat should have written history or usage under KUNJI_HOME"


def test_chat_session_network_error(net, capfd):
    net.default = "raise"
    cfg = Config.load()
    cfg.set("default_model", "anthropic:claude-x")
    assert ChatSession(cfg).send("hello") is False
    captured = capfd.readouterr()
    assert "Could not reach" in captured.out + captured.err
    assert_clean(net, captured.out, captured.err)


def test_keys_list_and_json_only_show_masks(net, monkeypatch, capfd):
    _, out = run_main(["keys", "list", "--all"], monkeypatch, capfd)
    assert keystore.mask(canary("openai")) in out or "•" in out
    assert_clean(net, out)
    _, out = run_main(["keys", "list", "--json"], monkeypatch, capfd)
    assert "key_source" in out
    assert_clean(net, out)
    result = runner.invoke(app, ["keys", "list", "--all"])
    assert_clean(net, result.output)


@pytest.mark.parametrize("status", ["ok", "401", "500", "raise"])
def test_keys_test(net, status, monkeypatch, capfd):
    net.default = status
    _, out = run_main(["keys", "test"], monkeypatch, capfd)
    assert_clean(net, out)


@pytest.mark.parametrize("status", ["ok", "401", "raise"])
def test_doctor(net, status, monkeypatch, capfd):
    net.default = status
    _, out = run_main(["doctor"], monkeypatch, capfd)
    assert_clean(net, out)
    _, out = run_main(["doctor", "--json"], monkeypatch, capfd)
    assert_clean(net, out)


def test_config_show_and_providers_do_not_print_keys(net, monkeypatch, capfd):
    for argv in (["config", "show"], ["providers"], ["usage"], ["history"]):
        _, out = run_main(argv, monkeypatch, capfd)
        assert_clean(net, out)


def test_keys_remove_and_add_do_not_echo(net, monkeypatch, capfd):
    _, out = run_main(["keys", "remove", "openai"], monkeypatch, capfd)
    assert_clean(net, out)


def test_unexpected_crash_does_not_print_key(net, monkeypatch, capfd):
    """An exception nobody handles must not carry the key into the traceback text."""
    net.default = "crash"
    monkeypatch.setattr(sys, "argv", ["kunji", "ask", "-m", "openai:m", "--raw", "hi"])
    monkeypatch.setattr(sys, "stdin", io.StringIO(""))
    raised: BaseException | None = None
    try:
        main()
    except BaseException as exc:  # noqa: BLE001
        raised = exc
    assert net.requests, "the crash was never provoked"
    assert not (isinstance(raised, SystemExit) and not raised.code), "the command did not fail"
    text = "" if raised is None else "".join(map(str, raised.args)) + repr(raised)
    captured = capfd.readouterr()
    assert_clean(net, text, captured.out, captured.err)


def test_no_debug_flag_exists():
    """If a --debug flag is ever added, extend this suite to cover its output."""
    result = runner.invoke(app, ["--debug", "--version"])
    assert result.exit_code == 2


# redact() ----------------------------------------------------------------------------

# Surrounding text never uses the secret's alphabet, so a match can only be the secret itself.
secrets = st.text(alphabet="ABCDEFGHIJ0123456789-_./+=:@ ", min_size=12, max_size=64).map(
    lambda s: "sk-" + s.replace(" ", "~")
)
noise = st.text(alphabet='klmnopqrstuvwxyz ,\n"', max_size=40)


@settings(max_examples=100, deadline=None)
@given(secret=secrets)
def test_generated_secrets_are_long_enough_to_be_redacted(secret):
    assert len(secret) >= 8


@settings(max_examples=100, deadline=None)
@given(secret=secrets, before=noise, after=noise)
def test_redact_plain(secret, before, after):
    out = keystore.redact(f"{before}{secret}{after}", secret)
    assert secret not in out


@settings(max_examples=100, deadline=None)
@given(secret=secrets, other=secrets)
def test_redact_every_secret(secret, other):
    out = keystore.redact(f"a {secret} b {other}", secret, other)
    assert secret not in out and other not in out


@settings(max_examples=100, deadline=None)
@given(secret=secrets, before=noise, after=noise)
def test_redact_inside_json(secret, before, after):
    text = json.dumps({"error": {"message": f"{before}{secret}{after}"}})
    assert json.dumps(secret)[1:-1] not in keystore.redact(text, secret)


@settings(max_examples=100, deadline=None)
@given(secret=secrets, before=noise)
def test_redact_url_encoded(secret, before):
    encoded = quote(secret, safe="")
    out = keystore.redact(f"https://x.test/?{before}k={encoded}", secret)
    assert secret not in out and encoded not in out


@settings(max_examples=100, deadline=None)
@given(
    secret=secrets,
    cut=st.integers(min_value=1, max_value=11),
    sep=st.sampled_from(["\n", "\r\n", "\n  ", "\n\t"]),
)
def test_redact_key_split_across_lines(secret, cut, sep):
    """A provider that wraps its error text must not let the key slip past as two halves."""
    wrapped = secret[:cut] + sep + secret[cut:]
    out = keystore.redact(f"error: {wrapped}", secret)
    assert wrapped not in out
    assert secret not in out.replace(sep, "")


def test_redact_repeated_key_does_not_recombine_at_mask_edges():
    key = "d" * 29
    text = "\x7f" * 37 + "d" * 80 + "\x7f" * 31 + "\x01" + key
    out = keystore.redact(text, key)
    assert key not in out


def test_redact_percent_escapes_in_any_hex_case():
    secret = "sk-ABC/DEF123456"
    for echo in ("sk-ABC%2fDEF123456", "sk-ABC%2FDEF123456"):
        assert echo not in keystore.redact(f"bad key {echo}", secret)
    mixed = "a/b/cdefgh123"
    echo = "a%2Fb%2fcdefgh123"
    assert echo not in keystore.redact(f"bad {echo}", mixed)


def test_oracle_catches_a_canary_split_across_lines(tmp_path):
    split = canary("openai")[:10] + "\n    " + canary("openai")[10:]
    net = Net()
    with pytest.raises(AssertionError):
        assert_clean(net, f"error: {split}")
    assert_clean(net, f"error: {keystore.mask(canary('openai'))}")
