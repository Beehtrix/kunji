"""The custom-server guide covers LM Studio, vLLM and llama.cpp, and its commands really work."""

import re
import shlex
from pathlib import Path

import pytest
from typer.testing import CliRunner

from kunji.cli import app
from kunji.config import Config

ROOT = Path(__file__).resolve().parent.parent
GUIDE = ROOT / "docs-site" / "src" / "content" / "docs" / "guides" / "custom-servers.md"
TEXT = GUIDE.read_text(encoding="utf-8")


def _add_commands() -> list[list[str]]:
    """Every `kunji providers add ...` command in the guide, as an argument list."""
    cmds = []
    for block in re.findall(r"```bash\n(.*?)```", TEXT, flags=re.S):
        for line in block.splitlines():
            if line.strip().startswith("kunji providers add"):
                cmds.append(shlex.split(line.strip())[1:])
    return cmds


def test_guide_has_a_section_for_each_server_and_the_common_errors():
    for heading in ("### LM Studio", "### vLLM", "### llama.cpp server", "## Fix common errors"):
        assert heading in TEXT
    for tested in ("llmster", "b12939"):
        assert tested in TEXT  # says which version was tested
    assert "vllm serve" in TEXT
    assert "lms server start" in TEXT
    assert "llama-server" in TEXT


@pytest.mark.parametrize("server_id", ["lmstudio", "vllm", "llamacpp"])
def test_each_server_has_a_working_add_command(server_id):
    commands = [c for c in _add_commands() if c[2] == server_id]
    assert commands, f"no `kunji providers add {server_id}` command in the guide"
    for args in commands:
        result = CliRunner().invoke(app, args)
        assert result.exit_code == 0, result.output
        entry = Config.load().get("custom_providers")[server_id]
        assert entry["base_url"].endswith("/v1")
        assert entry["needs_key"] is ("--no-key" not in args)


def test_every_error_message_in_the_guide_is_one_kunji_prints():
    source = "\n".join(
        p.read_text(encoding="utf-8") for p in (ROOT / "src" / "kunji").rglob("*.py")
    )
    for message in (
        "Could not reach",
        "rejected the API key",
        "No API key found for",
        "No secure OS keychain is available on this system",
        ": not found (",
        "No models matched",
    ):
        assert message.strip(": (") in TEXT, message
        assert message.strip(": (") in source, message


def test_vllm_steps_create_and_activate_an_environment_before_installing():
    steps = TEXT[TEXT.index("### vLLM") : TEXT.index("### llama.cpp server")]
    create = steps.index("uv venv")
    activate = steps.index("source .venv/bin/activate")
    install = steps.index("uv pip install vllm")
    assert create < activate < install < steps.index("vllm serve")


def test_rejected_key_fix_covers_servers_added_with_no_key():
    row = next(line for line in TEXT.splitlines() if "rejected the API key (401)" in line)
    assert "--no-key" in row
    assert "add it again" in row


def test_changing_an_address_keeps_the_original_options():
    tail = TEXT[TEXT.index("To fix the address of a server") :]
    paragraph = tail.split("\n\n", 1)[0]
    assert "--no-key" in paragraph
    assert "--name" in paragraph
