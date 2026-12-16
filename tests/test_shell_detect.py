"""Shell and OS detection, the model reply format and the argv used to run a command."""

import pytest

from kunji import shell, shellrun


def _detect(override=None, platform="linux", env=None, which=None):
    return shell.detect_shell(
        override, platform=platform, env=env or {}, which=which or (lambda name: None)
    )


@pytest.mark.parametrize("name", ["bash", "zsh", "fish", "sh"])
def test_posix_shell_comes_from_shell_variable(name):
    info = _detect(env={"SHELL": f"/usr/bin/{name}"})
    assert (info.name, info.family) == (name, "posix")


def test_macos_and_linux_names():
    assert _detect(platform="darwin", env={"SHELL": "/bin/zsh"}).os_name == "macOS"
    assert _detect(platform="linux", env={"SHELL": "/bin/bash"}).os_name == "Linux"


def test_wsl_is_linux_with_a_note():
    info = shell.detect_shell(
        None,
        platform="linux",
        env={"SHELL": "/bin/bash"},
        which=lambda n: None,
        proc_version="Linux version 5.15 microsoft-standard-WSL2",
    )
    assert info.wsl and info.os_name == "Linux"


def test_override_wins():
    info = _detect("fish", env={"SHELL": "/bin/bash"})
    assert info.name == "fish"
    assert _detect("pwsh").family == "powershell"
    assert _detect("cmd", platform="win32").family == "cmd"


def test_unknown_override_is_rejected():
    with pytest.raises(shell.ShellError):
        _detect("tcsh-but-wrong!")


def test_windows_git_bash():
    info = _detect(platform="win32", env={"MSYSTEM": "MINGW64", "SHELL": "/usr/bin/bash"})
    assert (info.name, info.family) == ("bash", "posix")


def test_windows_cmd_sets_prompt():
    env = {"PROMPT": "$P$G", "PSModulePath": "C:\\Users\\a\\Documents\\WindowsPowerShell"}
    info = _detect(platform="win32", env=env)
    assert (info.name, info.family) == ("cmd", "cmd")


def test_windows_powershell_has_module_path_without_prompt():
    env = {"PSModulePath": "C:\\Users\\a\\Documents\\WindowsPowerShell\\Modules"}
    info = _detect(platform="win32", env=env, which=lambda n: n if n == "pwsh" else None)
    assert (info.name, info.family) == ("pwsh", "powershell")


def test_windows_fallbacks():
    only_ps = _detect(platform="win32", which=lambda n: n if n == "powershell" else None)
    assert only_ps.name == "powershell"
    assert _detect(platform="win32").name == "cmd"


def test_unknown_shell_variable_falls_back_to_sh_family():
    info = _detect(env={"SHELL": "/usr/bin/tcsh"})
    assert info.family == "posix"


def test_argv_per_shell():
    assert shellrun.build_argv("bash", "ls -l") == ["bash", "-c", "ls -l"]
    assert shellrun.build_argv("zsh", "ls") == ["zsh", "-c", "ls"]
    assert shellrun.build_argv("pwsh", "gci") == ["pwsh", "-NoProfile", "-Command", "gci"]
    assert shellrun.build_argv("powershell", "gci")[:2] == ["powershell", "-NoProfile"]
    assert shellrun.build_argv("cmd", "dir") == ["cmd", "/d", "/s", "/c", "dir"]


def test_system_prompt_names_shell_and_os_and_can_hide_paths():
    info = _detect(env={"SHELL": "/bin/bash"})
    text = shell.system_prompt(info, "/work/proj", "/home/ann", share_cwd=True)
    assert "bash" in text and "Linux" in text and "/work/proj" in text and "/home/ann" in text
    hidden = shell.system_prompt(info, "/work/proj", "/home/ann", share_cwd=False)
    assert "/work/proj" not in hidden and "/home/ann" not in hidden


def test_parse_plain_json():
    p = shell.parse_reply('{"command": "ls -la", "explanation": "list", "risk": ["read-only"]}')
    assert (p.command, p.explanation, p.labels) == ("ls -la", "list", ["read-only"])


def test_parse_fenced_json():
    p = shell.parse_reply('```json\n{"command": "pwd", "explanation": "x", "risk": []}\n```')
    assert p is not None and p.command == "pwd"


@pytest.mark.parametrize(
    "reply",
    [
        "just use ls",
        "",
        "{not json",
        '{"explanation": "no command"}',
        '{"command": "", "explanation": "x"}',
        '{"command": "ls\\nrm x", "explanation": "x"}',
        '{"command": 5}',
        "[]",
    ],
)
def test_parse_rejects_bad_replies(reply):
    assert shell.parse_reply(reply) is None


def test_unknown_labels_from_model_are_dropped():
    p = shell.parse_reply('{"command": "ls", "risk": ["read-only", "weird"]}')
    assert p.labels == ["read-only"]


def test_child_env_drops_keys_and_keeps_the_rest(monkeypatch):
    env = shellrun.child_env(
        {
            "PATH": "/bin",
            "HOME": "/h",
            "KUNJI_OPENAI_API_KEY": "secret1",
            "OPENAI_API_KEY": "secret2",
            "MY_CUSTOM_API_KEY": "secret3",
            "my_lower_api_key": "secret4",
            "GEMINI_API_KEY": "secret5",
            "KUNJI_HOME": "/x",
        }
    )
    assert env == {"PATH": "/bin", "HOME": "/h", "KUNJI_HOME": "/x"}
