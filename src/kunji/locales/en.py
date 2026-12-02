"""English text. This is the source of truth: every key used in the code must exist here.

Keys are `screen.part.name`. `{name}` fields are filled in by `t(key, name=...)` and must appear
in every translation too. `python scripts/check_i18n.py` verifies all of this.
"""

MESSAGES: dict[str, str] = {
    # Shared by every picker
    "picker.hint": "(↑/↓ enter · ctrl+c back)",
    # Home menu: header
    "home.tagline": "your keys · every model · one terminal",
    "home.header.default_model": "Default model",
    "home.header.provider": "Provider",
    "home.header.providers": "Providers",
    "home.header.today": "Today",
    "home.header.state": "State",
    "home.header.not_set": "not set",
    "home.state.ready": "READY",
    "home.state.setup": "SETUP",
    # Home menu: first run
    "home.welcome": (
        "Welcome! Add your first provider to get started. Free options: Groq, Gemini, or Ollama "
        "(local)."
    ),
    # Home menu: the list
    "home.menu.question": "What would you like to do?",
    "home.menu.add_provider": "Add a provider",
    "home.menu.add_provider_note": "start here",
    "home.menu.new_chat": "Start a new chat",
    "home.menu.continue": "Continue last chat",
    "home.menu.history": "Open a saved chat",
    "home.menu.prompt": "Run a saved prompt",
    "home.menu.compare": "Compare models",
    "home.menu.model": "Change default model",
    "home.menu.providers": "Providers and keys",
    "home.menu.usage": "Usage and budgets",
    "home.menu.settings": "Settings",
    "home.menu.doctor": "Check setup (doctor)",
    "home.menu.upgrade": "Upgrade kunji",
    "home.menu.upgrade_note": "{version} is ready",
    "home.menu.exit": "Exit",
    "do.question": "Run this command?",
    "do.choice.run": "Run",
    "do.choice.run_twice": "Run (asks once more)",
    "do.choice.edit": "Edit",
    "do.choice.cancel": "Cancel",
    "do.confirm_word": "This looks dangerous. Type run to run it, anything else cancels",
    "do.card.title": "Proposed command",
    "do.card.command": "Command",
    "do.card.shell": "Shell",
    "do.card.why": "What it does",
    "do.card.risk": "Risk",
    "do.card.checks": "Checks",
    "do.risk.none": "not recognised, read it carefully",
    "do.unknown": "Could not be checked, treat as dangerous.",
    "do.thinking": "Thinking of a command…",
    "do.empty_reply": "(the model sent no text)",
    "do.no_command": "No usable command in that reply. Nothing was run. Try rephrasing.",
    "do.dry_run": "Dry run: nothing was run.",
    "do.cancelled": "Cancelled. Nothing was run.",
    "do.unchanged": "No change made.",
    "do.one_line": "The command must be a single line with no control characters.",
    "do.privacy": (
        "Sent to the model: your request, the shell and OS names, this folder and your home "
        "folder. Turn off the folders: kunji config set do.share_cwd false"
    ),
    "do.privacy_no_cwd": "Sent to the model: your request and the shell and OS names.",
    "do.run.not_found": "command not found for {shell}. The model may have picked a tool you lack.",
    "do.run.signal": "killed by signal {signal} after {seconds}",
    "do.run.not_started": "could not start {shell}: {error}",
    "do.menu": "Run a command from a description",
    "home.bye": "bye",
    "project.using": "using {name} ({tokens} tokens)",
    "project.truncated": "{name} is longer than {kb} KB; only the first {kb} KB are used.",
    "project.none": (
        "No project instructions loaded "
        "(KUNJI.md or AGENTS.md in this folder or a parent up to the git root)."
    ),
    "project.edit_note": (
        "Changes to the file apply to the next chat. /system replaces these instructions."
    ),
    "chat.ctx": "ctx",
    "providers.status.title": "Provider status",
    "providers.status.none": "No providers to check. Add one: kunji keys add",
    "providers.status.col.provider": "Provider",
    "providers.status.col.status": "Status",
    "providers.status.col.latency": "Latency",
    "providers.status.col.reason": "Reason",
    "providers.status.no_key": "no key",
    "providers.status.key_rejected": "key rejected",
    "providers.status.rate_limited": "rate limited",
    "providers.status.server_error": "server error",
    "providers.status.timeout": "timeout",
    "providers.status.http_error": "error",
    "providers.status.unreachable": "unreachable",
}
