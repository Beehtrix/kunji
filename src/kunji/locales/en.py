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
    # Key stores: the encrypted key file and moving keys between stores
    "keys.where.file": "file",
    "keys.remove.deleted": "Key deleted from {store}.",
    "keys.remove.none": "There was no key to delete.",
    "keys.migrate.opt_to": "Where to keep your keys: file or keychain",
    "keys.migrate.unknown": "Unknown store '{to}'.",
    "keys.migrate.unknown_hint": "Use --to file or --to keychain.",
    "keys.migrate.already": "Your keys are already in {store}.",
    "keys.migrate.none_found": "There were no keys to move.",
    "keys.migrate.kept_old": "Old copies are still there for: {names}",
    "keys.migrate.removed_old": "Old copies were removed.",
    "keys.migrate.moved_one": "Moved 1 key to {store}.",
    "keys.migrate.moved": "Moved {count} keys to {store}.",
    "keys.migrate.missing": "No key found for: {names}",
    "keys.migrate.choose_passphrase": "Choose a passphrase for the key file.",
    "keys.migrate.or_set_env": "Or set {env} to skip this question.",
    "keys.backend.invalid": 'keys.backend must be "keychain" or "file" (got {value}).',
    "doctor.keys.file_label": "Key file",
    "doctor.keys.file_perms": "{path} can be read by other users.",
    "doctor.keys.recommend_file": (
        "No keychain found. Keep keys in an encrypted file: kunji keys migrate --to file"
    ),
    "keystore.unknown_store": "Unknown store '{target}'.",
    "keystore.no_keychain": "No keychain is available on this system.",
    "keystore.no_keychain_migrate_hint": "Use --to file to keep keys in an encrypted file.",
    "keystore.keychain_read_failed": "Could not read the key for {name}: {error}",
    "keystore.keychain_save_failed": "Could not save the key to the keychain: {error}",
    "keystore.passphrase_needed": "The key file needs a passphrase.",
    "keystore.passphrase_needed_hint": "Set {env} or run kunji keys migrate to choose one.",
    "keystore.prompt": "Passphrase: ",
    "keystore.prompt_repeat": "Passphrase again: ",
    "keystore.passphrase_empty": "The passphrase cannot be empty.",
    "keystore.passphrase_mismatch": "The two passphrases are different.",
    "keystore.wrong": "Wrong passphrase.",
    "keystore.unchanged_file": "Nothing changed in {path}.",
    "keystore.read_failed": "Could not read the key file: {error}",
    "keystore.bad_format": "This is not a kunji key file.",
    "keystore.save_failed": "Could not save the key: {error}",
    "keystore.key_empty": "The key cannot be empty.",
    "keystore.readback_file": "The key did not read back the same from the file.",
    "keystore.readback_keychain": "The key did not read back the same from the keychain.",
}
