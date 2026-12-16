# Roadmap

Public roadmap. Want something? Open a feature request — upvotes (👍) decide priority.

## ✅ 0.1 — Foundations
- Chat, `/model` switching, 10 providers + custom servers
- Keychain key storage, cost meter, daily budgets, usage history
- Compare mode, fallback, `ask` with pipes, doctor

## 🔜 0.2 — Everyday comfort
- [x] Homebrew formula ([packaging/homebrew](packaging/homebrew/)); the tap repository is still to be published (see Next)
- [ ] `winget` and Scoop packages (manifests are in [packaging](packaging/); not published yet)
- [x] Saved prompt shortcuts: `kunji @commit`, `@explain`, `@translate`
- [x] Attach text files and images (PNG, JPEG, WebP, GIF): `/file path`
- [x] Conversation history: list, resume and search past chats
- [x] Interactive home menu
- [x] `/copy` last answer to clipboard
- [x] Light-terminal theme and `display.theme` setting

## 🔭 0.3 — Power features
- [x] Interactive full-screen form for settings (a form for `keys add` is still open)
- [x] Side-by-side compare columns on wide terminals
- [x] Model aliases (`fast`, `smart`, `cheap`) you define once
- [x] `/undo` and `/branch` in chat
- [x] Faster history search (SQLite full-text index)
- [x] Hindi home menu (`display.language`)
- [x] Single-file downloads for Windows, Linux (x64 and ARM64) and macOS (Apple silicon)
- [ ] Shell mode: describe a command, review it, run it
- [ ] Plugin hooks for custom providers

## ☁️ 1.0 — kunji Pro (optional, paid)
Cloud features that need a server. Everything local stays free.
- [ ] Sync settings, prompts and history across devices (end-to-end encrypted)
- [ ] Teams: shared provider keys with per-person budgets and audit log
- [ ] Smart router: picks the cheapest model good enough for each prompt
- [ ] Usage dashboard on the web
