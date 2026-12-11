---
title: "Undo and branch a chat"
description: "Take back your last message with /undo, or try another direction with /branch without losing the original chat."
sidebar:
  order: 4
---

Two chat commands let you change course without starting over.

```text
› /undo       take back your last question and its answer
› /branch     keep this chat and continue in a copy of it
```

## Take back a message with /undo

```
› /undo
✓ Removed your last question and its answer
  Tokens and cost already spent stay in /cost and your usage history (not refunded)
```

- `/undo` removes your last question and the answer to it. Run it again to go back one more
  exchange.
- The saved chat is updated, so resuming it later does not bring the removed messages back.
- Cost is not refunded. The tokens were already sent, so `/cost` and `kunji usage` keep them.
- Files you attached with `/file` for your next message stay attached.
- With nothing to remove, kunji says "Nothing to undo yet."

To change your last message instead of removing it, use `/edit`. It opens the message in your
editor and sends it again.

## Try another direction with /branch

```
› /branch
✓ Branched into a new chat: 7b21e0
  The original stays as 3fa2c1. See it with: kunji history show 7b21e0
```

`/branch` saves the conversation so far, then continues in a new copy of it. The original chat
stays exactly as it was, so you can go back to it later:

```bash
kunji chat --resume 3fa2c1     # the original
kunji chat --resume 7b21e0     # the branch
```

`kunji history show 7b21e0` says which chat the branch came from and after which message.

A good use: `/branch`, then `/undo` and ask a different question in the branch. The original
keeps your first line of questioning.

### When /branch is not available

| Situation | Why |
| --- | --- |
| Chat started with `--no-history` | Nothing is saved, so there is no original to keep |
| `chat.history` is `false` | Same reason. Turn it on with `kunji config set chat.history true` |
| Nothing said yet | There is nothing to branch ("Nothing to branch yet.") |

More about saved chats: [Chat history](/docs/guides/chat-history/). All chat commands:
[Chat commands](/docs/reference/chat-commands/).
