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
    assert "vllm serve" in TEXT and "lms server start" in TEXT and "llama-server" in TEXT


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
