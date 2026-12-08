"""English text. This is the source of truth: every key used in the code must exist here.

Keys are `screen.part.name`. `{name}` fields are filled in by `t(key, name=...)` and must appear
in every translation too. `python scripts/check_i18n.py` verifies all of this.
"""

MESSAGES: dict[str, str] = {
    # Shared by every picker
    "picker.hint": "(\u2191/\u2193 enter · ctrl+c back)",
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
    # Chat toolbar
    "chat.ctx": "ctx",
    # Providers status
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
    # Error cards: one title per failure kind, plus the card's own labels
    "errors.try": "Try",
    "errors.details": "Details",
    "errors.provider": "the provider",
    "errors.model": "that model",
    "errors.auth.title": "Key rejected",
    "errors.auth.reason": "{name} rejected your key. Check it with kunji keys.",
    "errors.notfound.title": "Model not found",
    "errors.notfound.reason": "{name} does not have {model}.",
    "errors.notfound.close": "Did you mean: {matches}?",
    "errors.credits.title": "Out of credits",
    "errors.credits.reason": "{name} says this key is out of credits or over its quota.",
    "errors.rate.title": "Rate limit reached",
    "errors.rate.reason": "{name} is rate limiting you right now.",
    "errors.rate.reason_wait": "{name} is rate limiting you. Wait {wait}.",
    "errors.context.title": "Conversation too long",
    "errors.context.reason": "{name} says this conversation is longer than the model allows.",
    "errors.timeout.title": "No answer in time",
    "errors.timeout.reason": "{name} did not answer within {seconds} s.",
    "errors.dns.title": "Cannot find the server",
    "errors.dns.reason": "The name {name} uses could not be looked up. Check your network.",
    "errors.proxy.title": "Proxy problem",
    "errors.proxy.reason": "The proxy refused the request to {name}.",
    "errors.network.title": "Cannot connect",
    "errors.network.reason": "Could not reach {name}.",
    "errors.server.title": "Provider error",
    "errors.server.reason": "{name} returned a server error.",
    "errors.other.title": "Request failed",
    "errors.budget.title": "Daily budget reached",
    "errors.budget.reason": "Today's budget for {scope} is used up: {spent} / {limit}.",
}
