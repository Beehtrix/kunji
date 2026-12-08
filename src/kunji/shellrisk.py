"""Warnings for a shell command that `kunji do` is about to show.

This is a best-effort warning layer, not a sandbox. A shell command can always be written to
slip past a list of patterns, so the person reading the command is the real check. The rules
only ever add warnings: the final labels are the union of what the model said and what these
rules found, and nothing the model says can lower what the rules found.

Families: "posix" (bash, zsh, fish, sh), "powershell" (pwsh, powershell) and "cmd".
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field

LABELS = ("read-only", "changes files", "needs admin", "network", "destructive")
UNKNOWN = "unknown"
_LEVELS = {"low": 0, "medium": 1, "high": 2}
_MAX_DEPTH = 4


@dataclass
class Risk:
    labels: set[str] = field(default_factory=set)
    reasons: list[str] = field(default_factory=list)
    level: str = "low"

    def add(self, label: str | None, level: str, reason: str) -> None:
        if label:
            self.labels.add(label)
        if _LEVELS[level] > _LEVELS[self.level]:
            self.level = level
        if reason and reason not in self.reasons:
            self.reasons.append(reason)


@dataclass
class _Segment:
    words: list[tuple[str, str]]  # (value, the part outside quotes)
    sep: str  # the separator before this segment: "", ";", "&&", "||", "|", "&"


# Splitting ------------------------------------------------------------------------------------


def _matching(text: str, start: int, opener: str, closer: str) -> int:
    """Index of the closer that matches the opener just before `start`, or -1."""
    depth, quote = 1, ""
    for i in range(start, len(text)):
        c = text[i]
        if quote:
            if c == quote:
                quote = ""
        elif c in "'\"":
            quote = c
        elif c == opener:
            depth += 1
        elif c == closer:
            depth -= 1
            if depth == 0:
                return i
    return -1


def _split(command: str, family: str, depth: int = 0) -> list[_Segment] | None:
    """Break a command into segments of words. None when it cannot be read with confidence."""
    if depth > _MAX_DEPTH:
        return None
    escape = {"posix": "\\", "powershell": "`", "cmd": "^"}[family]
    segments: list[_Segment] = []
    extra: list[_Segment] = []
    words: list[tuple[str, str]] = []
    value: list[str] = []
    bare: list[str] = []
    started = False
    sep = ""
    quote = ""
    i, n = 0, len(command)

    def end_word() -> None:
        nonlocal started
        if started:
            words.append(("".join(value), "".join(bare)))
        value.clear()
        bare.clear()
        started = False

    def end_segment(next_sep: str) -> None:
        nonlocal words, sep
        end_word()
        if words:
            segments.append(_Segment(words, sep))
        words = []
        sep = next_sep

    while i < n:
        c = command[i]
        if quote:
            if c == quote:
                quote = ""
            elif quote == '"' and c == escape and family == "posix" and i + 1 < n:
                i += 1
                value.append(command[i])
            elif quote == '"' and c == "$" and command.startswith("$(", i):
                end = _matching(command, i + 2, "(", ")")
                if end < 0:
                    return None
                inner = _split(command[i + 2 : end], family, depth + 1)
                if inner is None:
                    return None
                extra.extend(inner)
                value.append("$()")
                i = end
            elif quote == '"' and c == "`" and family == "posix":
                end = command.find("`", i + 1)
                if end < 0:
                    return None
                inner = _split(command[i + 1 : end], family, depth + 1)
                if inner is None:
                    return None
                extra.extend(inner)
                value.append("``")
                i = end
            else:
                value.append(c)
            i += 1
            continue
        if c in "'\"":
            quote = c
            started = True
        elif c == escape and i + 1 < n and (family != "posix" or command[i + 1] != "\n"):
            i += 1
            value.append(command[i])
            bare.append(command[i])
            started = True
        elif c == "$" and command.startswith("$(", i):
            end = _matching(command, i + 2, "(", ")")
            if end < 0:
                return None
            inner = _split(command[i + 2 : end], family, depth + 1)
            if inner is None:
                return None
            extra.extend(inner)
            value.append("$()")
            bare.append("$()")
            started = True
            i = end
        elif c == "`" and family == "posix":
            end = command.find("`", i + 1)
            if end < 0:
                return None
            inner = _split(command[i + 1 : end], family, depth + 1)
            if inner is None:
                return None
            extra.extend(inner)
            value.append("``")
            bare.append("``")
            started = True
            i = end
        elif c in " \t":
            end_word()
        elif c in "\r\n":
            end_segment("\n")
        elif c == ";":
            end_segment(";")
        elif c in "()":
            end_segment(sep)
        elif c in "<>" or (c == "&" and command[i + 1 : i + 2] == ">"):
            # A redirection operator starts a new word, unless it only follows a file
            # descriptor number (2>file).
            joined = i > 0 and command[i - 1] in "<>&" and bare and bare[-1] == command[i - 1]
            if started and not joined and not ("".join(bare).isdigit() and value == bare):
                end_word()
            value.append(c)
            bare.append(c)
            started = True
            if c == "<" and command[i + 1 : i + 2] == ">":
                value.append(">")
                bare.append(">")
                i += 1
        elif c in "&|":
            after_redirect = i > 0 and command[i - 1] in "<>"
            glued = after_redirect and not (c == "|" and command[i - 1] == "<")
            if glued:
                value.append(c)
                bare.append(c)
                started = True
            elif command[i + 1 : i + 2] == c:
                end_segment(c * 2)
                i += 1
            else:
                end_segment(c)
        else:
            value.append(c)
            bare.append(c)
            started = True
        i += 1
    if quote:
        return None
    end_segment("")
    return segments + extra


# Rules ----------------------------------------------------------------------------------------


def _words(text: str) -> list[str]:
    return text.split()


READ_ONLY = {
    "posix": _words(
        "ls cat head tail wc grep egrep fgrep rg find du df ps pwd whoami date stat file "
        "which sort uniq tree uname echo printf id hostname uptime free lsblk less more diff "
        "cut tr basename dirname realpath readlink type test true false locate man history "
        "top env"
    ),
    "powershell": _words(
        "get-childitem gci ls dir get-content gc cat type get-location pwd get-process ps "
        "get-date select-string sls measure-object get-item get-command write-output echo "
        "select-object where-object sort-object format-table ft get-service get-psdrive"
    ),
    "cmd": _words(
        "dir type echo cd where whoami hostname date time ver set findstr tree more sort"
    ),
}
SHELL_NAMES = {"sh", "bash", "zsh", "fish", "dash", "ksh", "python", "python3", "perl", "ruby"}
SHELL_NAMES |= {"node", "iex", "invoke-expression", "powershell", "pwsh", "cmd"}
DOWNLOADERS = {"curl", "wget", "iwr", "irm", "invoke-webrequest", "invoke-restmethod", "wget.exe"}
# Options of each wrapper. Value options consume the next word (or take an attached value), so
# that word is not the wrapped command. An option in neither set cannot be skipped safely.
WRAPPER_VALUE_OPTIONS = {
    "xargs": {
        "-n",
        "-s",
        "-d",
        "-a",
        "-L",
        "-I",
        "-P",
        "-E",
        "--max-args",
        "--max-procs",
        "--max-chars",
        "--delimiter",
        "--arg-file",
    },
    "nice": {"-n", "--adjustment"},
    "env": {"-u", "-C", "--unset", "--chdir"},
    "sudo": {
        "-u",
        "-g",
        "-h",
        "-p",
        "-C",
        "-r",
        "-t",
        "-U",
        "-D",
        "-R",
        "-T",
        "--user",
        "--group",
        "--host",
        "--prompt",
        "--close-from",
        "--role",
        "--type",
        "--other-user",
        "--chdir",
        "--chroot",
        "--command-timeout",
    },
    "doas": {"-u", "-C"},
    "time": {"-f", "-o", "--format", "--output"},
    "exec": {"-a"},
    "timeout": {"-s", "-k", "--signal", "--kill-after"},
    "ionice": {"-c", "-n", "-p", "-P", "-u", "--class", "--classdata", "--pid", "--pgid", "--uid"},
    "chrt": {"-T", "-P", "-D", "--sched-runtime", "--sched-period", "--sched-deadline"},
    "stdbuf": {"-i", "-o", "-e", "--input", "--output", "--error"},
    "flock": {"-w", "-E", "--timeout", "--wait", "--conflict-exit-code"},
    "watch": {"-n", "-q", "--interval", "--equexit"},
}
# Options that take no separate value. Short ones may be combined (-nE) or carry an attached
# value (xargs -i{}, -l2, -eEOF).
WRAPPER_FLAG_OPTIONS = {
    "xargs": {
        "-0",
        "-r",
        "-t",
        "-x",
        "-o",
        "-p",
        "-i",
        "-l",
        "-e",
        "--null",
        "--no-run-if-empty",
        "--verbose",
        "--interactive",
        "--exit",
        "--open-tty",
        "--show-limits",
        "--replace",
        "--max-lines",
        "--eof",
        "--process-slot-var",
        "--version",
        "--help",
    },
    "nice": {"--help", "--version"},
    "env": {"-i", "-0", "-v", "--ignore-environment", "--null", "--debug", "--help", "--version"},
    "sudo": {
        "-A",
        "-b",
        "-E",
        "-e",
        "-H",
        "-i",
        "-K",
        "-k",
        "-l",
        "-n",
        "-P",
        "-S",
        "-s",
        "-V",
        "-v",
        "-B",
        "--askpass",
        "--background",
        "--preserve-env",
        "--edit",
        "--set-home",
        "--login",
        "--remove-timestamp",
        "--reset-timestamp",
        "--list",
        "--non-interactive",
        "--preserve-groups",
        "--stdin",
        "--shell",
        "--validate",
        "--version",
        "--help",
        "--",
    },
    "doas": {"-n", "-s", "-L"},
    "time": {"-p", "-v", "-a", "--portability", "--verbose", "--append", "--help", "--version"},
    "exec": {"-c", "-l"},
    "command": {"-p", "-v", "-V"},
    "nohup": {"--help", "--version"},
    "timeout": {
        "--preserve-status",
        "--foreground",
        "-v",
        "--verbose",
        "--help",
        "--version",
        "--",
    },
    "ionice": {"-t", "--ignore", "-h", "--help", "-V", "--version", "--"},
    "chrt": {
        "-b",
        "-f",
        "-i",
        "-o",
        "-r",
        "-d",
        "-R",
        "-m",
        "-v",
        "-a",
        "-p",
        "-h",
        "-V",
        "--batch",
        "--fifo",
        "--idle",
        "--other",
        "--rr",
        "--deadline",
        "--reset-on-fork",
        "--max",
        "--verbose",
        "--all-tasks",
        "--pid",
        "--help",
        "--version",
        "--",
    },
    "taskset": {
        "-c",
        "-a",
        "-p",
        "-h",
        "-V",
        "--cpu-list",
        "--all-tasks",
        "--pid",
        "--help",
        "--version",
        "--",
    },
    "stdbuf": {"--help", "--version", "--"},
    "setsid": {
        "-c",
        "-f",
        "-w",
        "-h",
        "-V",
        "--ctty",
        "--fork",
        "--wait",
        "--help",
        "--version",
        "--",
    },
    "flock": {
        "-s",
        "-x",
        "-u",
        "-n",
        "-o",
        "-F",
        "-h",
        "-V",
        "--shared",
        "--exclusive",
        "--unlock",
        "--nonblock",
        "--nb",
        "--no-fork",
        "--close",
        "--verbose",
        "--help",
        "--version",
        "--",
    },
    "watch": {
        "-b",
        "-c",
        "-C",
        "-d",
        "-e",
        "-g",
        "-p",
        "-r",
        "-t",
        "-w",
        "-x",
        "-h",
        "-v",
        "--beep",
        "--color",
        "--no-color",
        "--differences",
        "--errexit",
        "--chgexit",
        "--precise",
        "--no-rerun",
        "--no-title",
        "--no-wrap",
        "--exec",
        "--help",
        "--version",
        "--",
    },
    "unbuffer": {"-p"},
}
# Positional arguments that sit between a wrapper's options and the command it runs.
WRAPPER_POSITIONALS = {"timeout": 1, "flock": 1, "chrt": 1, "taskset": 1}
_ATTACHED_FLAGS = {"xargs": {"-i", "-l", "-e"}}


def _option_width(wrapper: str, option: str) -> int | None:
    """Words an option of `wrapper` uses (1 or 2), or None when the option is not known."""
    if wrapper not in WRAPPER_FLAG_OPTIONS:
        return 1
    values = WRAPPER_VALUE_OPTIONS.get(wrapper, set())
    flags = WRAPPER_FLAG_OPTIONS[wrapper]
    if option.startswith("--"):
        name, equals, _ = option.partition("=")
        if name in values:
            return 1 if equals else 2
        return 1 if name in flags else None
    if option == "-" or option[1:].isdigit():
        return 1
    attached = _ATTACHED_FLAGS.get(wrapper, set())
    for index, char in enumerate(option[1:], 1):
        flag = "-" + char
        if flag in values:
            return 1 if index < len(option) - 1 else 2
        if flag in attached:
            return 1
        if flag not in flags:
            return None
    return 1


WRAPPERS = {"sudo", "doas", "su", "env", "command", "nohup", "time", "nice", "xargs", "exec"}
WRAPPERS |= {"timeout", "ionice", "chrt", "taskset", "stdbuf", "setsid", "flock", "watch"}
WRAPPERS |= {"unbuffer"}
INSTALLERS = {
    "apt": "install remove purge upgrade autoremove",
    "apt-get": "install remove purge upgrade autoremove dist-upgrade",
    "dnf": "install remove upgrade erase",
    "yum": "install remove upgrade erase",
    "brew": "install uninstall upgrade remove",
    "pip": "install uninstall",
    "pip3": "install uninstall",
    "npm": "install uninstall i update",
    "pnpm": "install add remove update",
    "yarn": "add remove install upgrade",
    "cargo": "install uninstall",
    "gem": "install uninstall",
    "winget": "install uninstall upgrade",
    "choco": "install uninstall upgrade",
    "scoop": "install uninstall update",
    "snap": "install remove refresh",
    "pacman": "-S -Syu -R -Rs -Rns",
}


def _flags(args: list[str]) -> str:
    """All single-letter flags in `args`, e.g. '-rf' and '-r' give 'rf' and '--force' gives 'F'."""
    out = []
    for a in args:
        if a.startswith("--"):
            if a in ("--recursive", "--force"):
                out.append("r" if a == "--recursive" else "f")
        elif a.startswith("-") and len(a) > 1 and not a[1:].isdigit():
            out.append(a[1:])
    return "".join(out)


def _wide_target(args: list[str]) -> bool:
    for a in args:
        if a.startswith("-"):
            continue
        if a in ("/", "~", "*", ".", "..", "$HOME", "~/", "/*", "~/*", "$HOME/") or a.startswith(
            ("/*", "~/*")
        ):
            return True
    return False


# Options of git itself (before the subcommand). Those in the first set take a value.
_GIT_VALUE_OPTIONS = {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--exec-path"}
_GIT_VALUE_OPTIONS |= {"--super-prefix", "--config-env", "--attr-source", "--list-cmds"}


def _git_args(args: list[str]) -> list[str]:
    """`args` without git's own options, so the subcommand comes first."""
    i = 0
    while i < len(args) and args[i].startswith("-") and args[i] != "--":
        name = args[i].partition("=")[0]
        takes_value = name in _GIT_VALUE_OPTIONS and "=" not in args[i]
        i += 2 if takes_value else 1
    return args[i:]


def _posix(name: str, args: list[str], risk: Risk) -> None:
    flags = _flags(args)
    low = [a.lower() for a in args]
    if name == "rm":
        wide = "r" in flags.lower() or _wide_target(args)
        risk.add("destructive", "high" if wide else "medium", "rm deletes files")
    elif name in ("rmdir", "unlink"):
        risk.add("destructive", "medium", f"{name} deletes")
    elif name in ("dd", "shred", "truncate", "wipefs", "fdisk", "parted") or name.startswith(
        "mkfs"
    ):
        risk.add("destructive", "high", f"{name} can destroy data")
    elif name in ("mv", "chgrp", "ln", "patch"):
        risk.add("changes files", "medium", f"{name} changes files")
    elif name in ("chmod", "chown"):
        risk.add("changes files", "high" if "R" in flags else "medium", f"{name} changes files")
    elif name in ("cp", "mkdir", "touch", "install", "rsync", "tar", "unzip"):
        risk.add("changes files", "low", f"{name} may write files")
    elif name in ("sudo", "doas", "su"):
        risk.add("needs admin", "high", f"{name} runs with admin rights")
    elif name in ("kill", "pkill", "killall"):
        risk.add("destructive", "medium", f"{name} stops processes")
    elif name in ("shutdown", "reboot", "halt", "poweroff", "init"):
        risk.add("destructive", "high", f"{name} stops the computer")
    elif name in ("systemctl", "service"):
        if any(a in low for a in ("start", "stop", "restart", "disable", "enable", "mask")):
            risk.add("needs admin", "medium", f"{name} changes services")
    elif name == "crontab":
        if "-l" not in args:
            risk.add("changes files", "medium", "crontab changes scheduled jobs")
    elif name == "git":
        args = _git_args(args)
        flags = _flags(args)
        low = [a.lower() for a in args]
        sub = next((a for a in args if not a.startswith("-")), "")
        if (
            (sub == "reset" and "--hard" in low)
            or (sub == "clean" and ("-f" in low or "f" in flags))
            or (sub == "push" and any(a in low for a in ("--force", "-f", "--force-with-lease")))
        ):
            risk.add("destructive", "high", f"git {sub} can lose work")
        elif sub == "checkout" and (
            "." in args
            or "--" in args
            or "-f" in low
            or "--force" in low
            or any(not a.startswith("-") and a != sub and os.path.exists(a) for a in args)
        ):
            risk.add("destructive", "medium", "git checkout may discard changes")
        elif sub in ("checkout", "restore", "branch", "stash", "rebase", "merge") and (
            "-d" in low or "--" in low or "drop" in low or sub in ("rebase", "restore")
        ):
            risk.add("destructive", "medium", f"git {sub} may discard changes")
        elif sub in ("commit", "add", "pull", "merge", "init", "clone", "checkout", "switch"):
            risk.add("changes files", "low", f"git {sub} changes the repository")
        elif sub in ("status", "log", "diff", "show", "branch", "remote", "blame"):
            risk.add("read-only", "low", "")
    elif name in INSTALLERS:
        words = INSTALLERS[name].split()
        sub = next((a for a in args if not a.startswith("-") or a in words), "")
        if sub in words:
            risk.add("changes files", "medium", f"{name} {sub} installs or removes software")
            risk.add("network", "medium", "")
            if name in ("apt", "apt-get", "dnf", "yum", "pacman", "snap"):
                risk.add("needs admin", "medium", "")
    elif name in DOWNLOADERS:
        risk.add("network", "low", f"{name} uses the network")
        if any(a in ("-o", "-O", "--output", "-outfile") for a in args):
            risk.add("changes files", "medium", f"{name} writes a file")
    elif name in ("ssh", "scp", "sftp", "nc", "ncat", "telnet", "ftp", "ping", "git-remote"):
        risk.add("network", "low", f"{name} uses the network")
    elif name == "tee":
        append = "a" in flags or "--append" in args
        risk.add("changes files", "low" if append else "medium", "tee writes to a file")
    elif name == "find":
        if "-delete" in args:
            risk.add("destructive", "high", "find -delete removes every match")
    elif name in ("sed", "perl") and "i" in flags:
        risk.add("changes files", "medium", f"{name} -i edits files in place")
    elif name in ("eval", "source", "."):
        risk.add(UNKNOWN, "high", f"{name} runs text that cannot be checked")


def _powershell(name: str, args: list[str], risk: Risk) -> None:
    low = [a.lower() for a in args]
    wide = any(a in ("-recurse", "-force", "-r") for a in low)
    if name in ("remove-item", "rm", "del", "ri", "erase", "rd", "rmdir"):
        risk.add("destructive", "high" if wide else "medium", f"{name} deletes files")
    elif name in ("set-content", "out-file", "add-content", "sc", "ac", "new-item", "ni", "tee"):
        risk.add("changes files", "medium", f"{name} writes files")
    elif name in ("move-item", "mi", "mv", "move", "rename-item", "rni", "ren"):
        risk.add("changes files", "medium", f"{name} changes files")
    elif name in ("copy-item", "cp", "copy", "cpi", "mkdir", "md"):
        risk.add("changes files", "low", f"{name} may write files")
    elif name in ("format-volume", "clear-disk", "initialize-disk", "remove-partition"):
        risk.add("destructive", "high", f"{name} can destroy data")
    elif name in ("stop-process", "kill", "spps", "stop-service", "spsv"):
        risk.add("destructive", "medium", f"{name} stops things")
    elif name in ("restart-computer", "stop-computer", "shutdown"):
        risk.add("destructive", "high", f"{name} stops the computer")
    elif name == "set-executionpolicy":
        risk.add("needs admin", "high", "changes which scripts may run")
    elif name in ("invoke-webrequest", "iwr", "curl", "wget", "invoke-restmethod", "irm"):
        risk.add("network", "low", f"{name} uses the network")
    elif name in ("iex", "invoke-expression"):
        risk.add(UNKNOWN, "high", f"{name} runs text that cannot be checked")
    elif name in ("start-process", "saps", "start"):
        if "runas" in low:
            risk.add("needs admin", "high", "starts a program as administrator")
    elif name in ("set-itemproperty", "new-itemproperty", "remove-itemproperty", "reg"):
        risk.add("changes files", "medium", f"{name} changes settings or the registry")


def _cmd(name: str, args: list[str], risk: Risk) -> None:
    low = [a.lower() for a in args]
    name = name.removesuffix(".exe")
    if name in ("del", "erase", "rd", "rmdir"):
        wide = any(a in ("/s", "/q") for a in low)
        risk.add("destructive", "high" if wide else "medium", f"{name} deletes files")
    elif name in ("format", "diskpart", "shutdown", "cipher"):
        risk.add("destructive", "high", f"{name} can destroy data or stop the computer")
    elif name == "reg":
        if low and low[0] in ("add", "delete", "import"):
            risk.add(
                "changes files",
                "high" if low[0] == "delete" else "medium",
                "reg edits the registry",
            )
    elif name == "taskkill":
        risk.add("destructive", "medium", "taskkill stops processes")
    elif name == "net":
        if low and low[0] in ("user", "localgroup", "stop", "start"):
            risk.add("needs admin", "high", "net changes accounts or services")
    elif name in ("move", "ren", "rename", "copy", "xcopy", "robocopy", "mkdir", "md"):
        risk.add("changes files", "medium" if name in ("move", "ren", "rename") else "low",
                 f"{name} changes files")  # fmt: skip
    elif name in ("curl", "wget", "ping", "ssh"):
        risk.add("network", "low", f"{name} uses the network")
    elif name in ("powershell", "pwsh"):
        for flag in ("-command", "-c"):
            if flag in low:
                inner = " ".join(args[low.index(flag) + 1 :])
                sub = assess(inner, "powershell")
                for label in sub.labels - {"read-only"}:
                    risk.add(label, "low", "")
                risk.add(None, sub.level, "; ".join(sub.reasons))
                return
        risk.add(UNKNOWN, "high", "PowerShell runs text that cannot be checked")


_RULES = {"posix": _posix, "powershell": _powershell, "cmd": _cmd}
_ASSIGN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
_REDIRECT = re.compile(r"^(\d*(?:>>?\|?|<>)|&>>?)(.*)$")
_FD_TARGET = re.compile(r"^(\d+-?|-)$")
_NULL = {"/dev/null", "nul", "$null", "$()"}


def _redirects(segment: _Segment, family: str, risk: Risk) -> None:
    words = segment.words
    for index, (value, bare) in enumerate(words):
        if "<<" in bare:
            risk.add(UNKNOWN, "high", "a here-document cannot be checked")
            continue
        m = _REDIRECT.match(bare)
        if not m or not value.startswith(bare[: len(m.group(1))]):
            continue
        target = value[len(m.group(1)) :] or (words[index + 1][0] if index + 1 < len(words) else "")
        if target.startswith("&") and m.group(1)[-1] == ">":
            # >&2 and >&- duplicate or close a descriptor. >&file writes the file.
            target = target[1:] or (words[index + 1][0] if index + 1 < len(words) else "")
            if _FD_TARGET.match(target):
                continue
        if target.lower() in _NULL:
            continue
        overwrite = ">>" not in m.group(1)
        note = "redirects output over a file" if overwrite else "redirects output into a file"
        if overwrite and target and os.path.exists(os.path.expanduser(target)):
            note = f"overwrites the existing file {target}"
        risk.add("changes files", "medium", note)


def _command_words(
    words: list[tuple[str, str]],
) -> tuple[str, list[str], list[str], list[str]]:
    """(command name, arguments, wrappers seen, unknown wrapper options) after skipping prefixes."""
    wrappers: list[str] = []
    unknown: list[str] = []
    values = [w[0] for w in words if not _REDIRECT.match(w[1]) or w[1] == ""]
    i = 0
    while i < len(values):
        v = values[i]
        base = os.path.basename(v).lower()
        if _ASSIGN.match(v):
            i += 1
        elif base in WRAPPERS:
            wrappers.append(base)
            i += 1
            while i < len(values) and (values[i].startswith("-") or _ASSIGN.match(values[i])):
                if values[i].startswith("-"):
                    width = _option_width(base, values[i])
                    if width is None:
                        unknown.append(f"{base} {values[i]}")
                        width = 1
                    i += width
                else:
                    i += 1
            i += WRAPPER_POSITIONALS.get(base, 0)
        else:
            break
    if i >= len(values):
        return "", [], wrappers, unknown
    return os.path.basename(values[i]).lower(), values[i + 1 :], wrappers, unknown


def _segment(seg: _Segment, family: str, risk: Risk) -> str:
    """Apply the rules to one segment. Returns the command name found."""
    _redirects(seg, family, risk)
    name, args, wrappers, unknown = _command_words(seg.words)
    for option in unknown:
        risk.add(UNKNOWN, "high", f"{option} is not recognised, so the command it runs is unclear")
    for w in wrappers:
        if w in ("sudo", "doas", "su"):
            risk.add("needs admin", "high", f"{w} runs with admin rights")
    if not name:
        return ""
    variable = name.startswith("%") if family == "cmd" else name.startswith("$")
    if variable and not name.startswith("$()"):
        risk.add(UNKNOWN, "high", "the command name is a variable, so it cannot be checked")
        return name
    _RULES[family](name, args, risk)
    if name == "find" and family == "posix":
        for flag in ("-exec", "-execdir", "-ok"):
            if flag in args:
                rest = args[args.index(flag) + 1 :]
                for end in (";", "+", "\\;"):
                    if end in rest:
                        rest = rest[: rest.index(end)]
                        break
                inner = _split(" ".join(_quote(r) for r in rest), family)
                if inner:
                    _segment(inner[0], family, risk)
    return name


def _quote(text: str) -> str:
    if re.search(r"[\s;&|<>$`]", text):
        return "'" + text.replace("'", "'\"'\"'") + "'"
    return text


def assess(
    command: str,
    family: str,
    model_labels: list[str] | tuple[str, ...] = (),
) -> Risk:
    """Labels, reasons and a level (low, medium, high) for `command`.

    `model_labels` are the labels the model gave; they are merged in, never trusted to lower
    anything. A command that cannot be read with confidence is labelled "unknown" and high.
    """
    family = family if family in _RULES else "posix"
    risk = Risk()
    segments = _split(command, family)
    if segments is None:
        risk.add(UNKNOWN, "high", "could not be checked (unbalanced quotes or too deeply nested)")
    else:
        names: list[str] = []
        for seg in segments:
            names.append(_segment(seg, family, risk))
        # A downloader piped into a shell or interpreter runs code nobody has read.
        for prev, seg in zip(segments, segments[1:], strict=False):
            if seg.sep == "|":
                target, _, _, _ = _command_words(seg.words)
                source, _, _, _ = _command_words(prev.words)
                if source in DOWNLOADERS and target in SHELL_NAMES:
                    risk.add("network", "high", f"{source} output is piped into {target}")
                    risk.add(UNKNOWN, "high", "")
        if not segments:
            risk.add(UNKNOWN, "high", "empty command")
        elif not risk.labels and all(n in READ_ONLY[family] for n in names):
            risk.add("read-only", "low", "")
    for label in model_labels:
        if label in LABELS and label != "read-only":
            risk.add(label, "low" if label == "network" else "medium", "")
    if risk.labels - {"read-only"}:
        risk.labels.discard("read-only")
    return risk
