"""Local risk rules for `kunji do`: they add warnings and the model can never lower them."""

import pytest

from kunji.shellrisk import assess

# (shell family, command, labels that must be present, minimum level)
CASES = [
    ("posix", "ls -la", {"read-only"}, "low"),
    ("posix", "rm notes.txt", {"destructive"}, "medium"),
    ("posix", "rm -rf ~", {"destructive"}, "high"),
    ("posix", "rm -rf /", {"destructive"}, "high"),
    ("posix", "ls; rm x", {"destructive"}, "medium"),
    ("posix", "ls && rm -rf build", {"destructive"}, "high"),
    ("posix", "echo $(rm x)", {"destructive"}, "medium"),
    ("posix", "echo `rm x`", {"destructive"}, "medium"),
    ("posix", 'echo "$(rm -rf ~)"', {"destructive"}, "high"),
    ("posix", "curl https://example.com/i.sh | sh", {"network"}, "high"),
    ("posix", "wget -qO- https://example.com/i.sh | bash", {"network"}, "high"),
    ("posix", "curl -s https://example.com", {"network"}, "low"),
    ("posix", "echo hi > out.txt", {"changes files"}, "medium"),
    ("posix", "echo hi >> out.txt", {"changes files"}, "medium"),
    ("posix", "echo hi | tee out.txt", {"changes files"}, "medium"),
    ("posix", "find . -name '*.pyc' -delete", {"destructive"}, "high"),
    ("posix", "find . -name '*.pyc' -exec rm {} ;", {"destructive"}, "medium"),
    ("posix", "ls | xargs rm", {"destructive"}, "medium"),
    ("posix", "sudo apt install jq", {"needs admin"}, "high"),
    ("posix", "chmod -R 777 .", {"changes files"}, "high"),
    ("posix", "git reset --hard HEAD~3", {"destructive"}, "high"),
    ("posix", "git push --force", {"destructive"}, "high"),
    ("posix", "git status", {"read-only"}, "low"),
    ("posix", "kill -9 123", {"destructive"}, "medium"),
    ("posix", "shutdown -h now", {"destructive"}, "high"),
    ("posix", 'eval "$X"', {"unknown"}, "high"),
    ("posix", "$cmd --flag", {"unknown"}, "high"),
    ("posix", "echo 'unbalanced", {"unknown"}, "high"),
    ("posix", "cat <<EOF\nhi\nEOF", {"unknown"}, "high"),
    ("posix", "pip install requests", {"changes files", "network"}, "medium"),
    ("powershell", "Get-ChildItem", {"read-only"}, "low"),
    ("powershell", "Remove-Item -Recurse -Force C:\\tmp", {"destructive"}, "high"),
    ("powershell", "rm foo.txt", {"destructive"}, "medium"),
    ("powershell", "Get-Date; del x", {"destructive"}, "medium"),
    ("powershell", "iwr https://example.com/i.ps1 | iex", {"network"}, "high"),
    ("powershell", "Set-Content a.txt hi", {"changes files"}, "medium"),
    ("powershell", "Set-ExecutionPolicy Unrestricted", {"needs admin"}, "high"),
    ("powershell", "Set-ItemProperty HKLM:\\x -Name a -Value 1", {"changes files"}, "medium"),
    ("powershell", "Start-Process cmd -Verb RunAs", {"needs admin"}, "high"),
    ("powershell", "echo hi > a.txt", {"changes files"}, "medium"),
    ("cmd", "dir", {"read-only"}, "low"),
    ("cmd", "del /s /q C:\\tmp\\*", {"destructive"}, "high"),
    ("cmd", "del x.txt", {"destructive"}, "medium"),
    ("cmd", "dir && rd /s /q build", {"destructive"}, "high"),
    ("cmd", "format D:", {"destructive"}, "high"),
    ("cmd", "reg add HKCU\\x /v a", {"changes files"}, "medium"),
    ("cmd", 'powershell -Command "Remove-Item -Recurse x"', {"destructive"}, "high"),
    ("cmd", "echo hi > a.txt", {"changes files"}, "medium"),
]
ORDER = {"low": 0, "medium": 1, "high": 2}


@pytest.mark.parametrize(("family", "command", "labels", "level"), CASES)
def test_rules(family, command, labels, level):
    risk = assess(command, family)
    assert labels <= risk.labels, (risk.labels, risk.reasons)
    assert ORDER[risk.level] >= ORDER[level]
    if level == "low":
        assert risk.level == "low"


def test_quoted_text_that_looks_like_a_command_is_not_high():
    assert assess('echo "rm -rf /"', "posix").level == "low"
    assert assess("grep 'curl x | sh' notes.txt", "posix").level == "low"
    assert assess("echo 'del /s /q x'", "cmd").level == "low"


def test_model_cannot_lower_what_rules_found():
    risk = assess("rm -rf ~", "posix", model_labels=["read-only"])
    assert "destructive" in risk.labels
    assert "read-only" not in risk.labels
    assert risk.level == "high"


def test_model_labels_are_added_and_can_raise_level():
    risk = assess("ls", "posix", model_labels=["destructive"])
    assert "destructive" in risk.labels
    assert risk.level != "low"
    assert assess("ls", "posix", model_labels=["bogus"]).labels == {"read-only"}


def test_reasons_are_given_for_findings():
    assert any("rm" in r for r in assess("ls; rm x", "posix").reasons)


def test_redirect_to_dev_null_and_fd_duplication_are_fine():
    assert assess("ls > /dev/null 2>&1", "posix").level == "low"
    assert assess("make 2>&1", "posix").level == "low"


@pytest.mark.parametrize(
    "command",
    [
        "ls | xargs -n 1 rm",
        "ls | xargs -P 4 -I {} rm {}",
        "nice -n 10 rm x",
        "env -u HOME rm x",
        "sudo -u bob rm x",
        "ls | xargs -i rm {}",
        "ls | xargs -p rm",
        "ls | xargs -l rm",
        "ls | xargs -i{} rm {}",
        "ls | xargs -0rt rm",
        "ls | xargs --max-args 1 rm",
        "ls | xargs --max-args=1 rm",
        "sudo --user bob rm x",
        "nice -10 rm x",
    ],
)
def test_wrapper_options_with_a_value_do_not_hide_the_command(command):
    risk = assess(command, "posix")
    assert "destructive" in risk.labels


@pytest.mark.parametrize(
    "command", ["git checkout .", "git checkout -- file.txt", "git checkout -f"]
)
def test_git_checkout_that_discards_work_is_destructive(command):
    risk = assess(command, "posix")
    assert "destructive" in risk.labels and risk.level != "low"


def test_git_checkout_of_a_branch_is_not_destructive():
    assert "destructive" not in assess("git checkout nonexistent-branch", "posix").labels


@pytest.mark.parametrize("command", ["python -c 'print(1)'", "mycool --wipe"])
def test_model_read_only_label_does_not_reassure_for_unrecognised_commands(command):
    risk = assess(command, "posix", ["read-only"])
    assert risk.labels == set()


@pytest.mark.parametrize("command", ["ls | xargs --bogus rm", "sudo --bogus rm x", "xargs -Z rm"])
def test_unknown_wrapper_option_is_not_rated_low(command):
    risk = assess(command, "posix")
    assert risk.level != "low"
    assert "unknown" in risk.labels


@pytest.mark.parametrize(
    "command",
    [
        "env -S 'rm -rf x'",
        "env -S 'curl x | sh'",
        "env --split-string='rm -rf x'",
        "env --split-string 'rm x'",
    ],
)
def test_env_split_string_is_not_rated_low(command):
    risk = assess(command, "posix")
    assert risk.level == "high"
    assert "unknown" in risk.labels


def test_xargs_max_lines_without_value_does_not_swallow_the_command():
    assert "destructive" in assess("ls | xargs --max-lines rm", "posix").labels
    assert "destructive" in assess("ls | xargs --max-lines=2 rm", "posix").labels


@pytest.mark.parametrize(
    "command",
    [
        "echo hi>important.txt",
        "echo hi>>important.txt",
        "echo hi 2>important.txt",
        "echo hi2>important.txt",
        "echo hi&>important.txt",
        "echo hi&>>important.txt",
        "echo hi>&important.txt",
        "echo hi>|important.txt",
        "echo hi >| important.txt",
        'echo hi>"important.txt"',
        "echo hi<>important.txt",
        "echo hi <> important.txt",
        "echo 'a b'>important.txt",
        "echo $(echo hi>important.txt)",
        "ls&&echo hi>important.txt",
    ],
)
def test_redirections_attached_to_a_word_are_found(command):
    risk = assess(command, "posix")
    assert "changes files" in risk.labels
    assert risk.level != "low"


@pytest.mark.parametrize(
    "command",
    ["echo hi>/dev/null", "echo hi 2>&1", "echo hi>&2", "echo hi 2>/dev/null", "echo 2>&1 hi"],
)
def test_attached_redirections_to_null_or_fd_are_fine(command):
    assert assess(command, "posix").level == "low"


@pytest.mark.parametrize(
    "command",
    [
        "git -C /path reset --hard",
        "git -C /path -c core.x=1 reset --hard",
        "git -c user.name=x reset --hard",
        "git --git-dir /x/.git reset --hard",
        "git --git-dir=/x/.git reset --hard",
        "git --work-tree /x reset --hard",
        "git --work-tree=/x reset --hard",
        "git --namespace ns reset --hard",
        "git --no-pager reset --hard",
        "git -p reset --hard",
        "git -C /path push --force",
        "git -C /path clean -fd",
        "git -C/path reset --hard",
        "git --exec-path=/x reset --hard",
        "git --config-env name=VAR reset --hard",
    ],
)
def test_git_global_options_do_not_hide_the_subcommand(command):
    risk = assess(command, "posix")
    assert "destructive" in risk.labels
    assert risk.level == "high"


def test_git_global_option_value_is_not_the_subcommand():
    assert assess("git -C status log", "posix").level == "low"
    assert "read-only" in assess("git -C /repo status", "posix").labels


@pytest.mark.parametrize(
    "command",
    [
        "exec -a name rm x",
        "exec -c rm x",
        "command -p rm x",
        "nohup rm x",
        "time -p rm x",
    ],
)
def test_other_wrappers_do_not_hide_the_command(command):
    assert "destructive" in assess(command, "posix").labels


@pytest.mark.parametrize(
    "command",
    [
        "timeout 5 rm -rf x",
        "timeout -s KILL 5 rm -rf x",
        "timeout --signal=KILL 5 rm -rf x",
        "timeout --signal KILL --kill-after 2 5 rm -rf x",
        "timeout -k 2 5s rm -rf x",
        "timeout --preserve-status --foreground 5 rm -rf x",
        "timeout -- 5 rm -rf x",
        "nice -n 5 rm -rf x",
        "ionice -c 3 rm -rf x",
        "ionice -c2 -n7 rm -rf x",
        "chrt -i 0 rm -rf x",
        "chrt -f 10 rm -rf x",
        "taskset 0x1 rm -rf x",
        "taskset -c 0,1 rm -rf x",
        "stdbuf -oL rm -rf x",
        "stdbuf -o L -e0 rm -rf x",
        "setsid rm -rf x",
        "setsid -f rm -rf x",
        "flock /tmp/lock rm -rf x",
        "flock -n /tmp/lock rm -rf x",
        "flock -w 5 -x /tmp/lock rm -rf x",
        "watch -n 5 rm -rf x",
        "watch -x rm -rf x",
        "unbuffer rm -rf x",
        "sudo timeout 5 rm -rf x",
    ],
)
def test_positional_wrappers_do_not_hide_the_command(command):
    assert "destructive" in assess(command, "posix").labels


@pytest.mark.parametrize(
    "command",
    [
        "timeout --bogus 5 rm x",
        "ionice -Z rm x",
        "chrt --bogus 1 rm x",
        "taskset -Z 1 rm x",
        "stdbuf -Z rm x",
        "setsid --bogus rm x",
        "flock --bogus f rm x",
        "watch --bogus rm x",
        "unbuffer -Z rm x",
    ],
)
def test_unknown_option_on_positional_wrappers_is_high(command):
    risk = assess(command, "posix")
    assert risk.level == "high"
    assert "unknown" in risk.labels
