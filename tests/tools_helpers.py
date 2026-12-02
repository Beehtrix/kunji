"""Scripted OpenAI-style streams for the tool tests."""

import json

import httpx


def sse(*events):
    lines = []
    for e in events:
        lines.append("data: " + (e if isinstance(e, str) else json.dumps(e)))
        lines.append("")
    return ("\n".join(lines) + "\n").encode()


def call_step(*calls, text="", prompt=100, out=10):
    """A model step that asks for tools. calls: (id, name, arguments-dict-or-raw-string)."""
    events = []
    if text:
        events.append({"choices": [{"delta": {"content": text}}]})
    deltas = []
    for i, (cid, name, args) in enumerate(calls):
        raw = args if isinstance(args, str) else json.dumps(args)
        deltas.append(
            {
                "index": i,
                "id": cid,
                "type": "function",
                "function": {"name": name, "arguments": raw},
            }
        )
    events.append({"choices": [{"delta": {"tool_calls": deltas}, "finish_reason": "tool_calls"}]})
    events.append({"choices": [], "usage": {"prompt_tokens": prompt, "completion_tokens": out}})
    events.append("[DONE]")
    return sse(*events)


def text_step(text="done", prompt=150, out=5):
    return sse(
        {"choices": [{"delta": {"content": text}}]},
        {"choices": [], "usage": {"prompt_tokens": prompt, "completion_tokens": out}},
        "[DONE]",
    )


class Server:
    """Answers each request with the next scripted body (the last one repeats)."""

    def __init__(self, *bodies, status=None):
        self.bodies = list(bodies)
        self.requests: list[dict] = []
        self.status = status or {}

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(json.loads(request.content))
        n = len(self.requests)
        if n in self.status:
            return httpx.Response(self.status[n], json={"error": {"message": "boom"}})
        body = self.bodies[min(n, len(self.bodies)) - 1]
        return httpx.Response(200, content=body)

    @property
    def transport(self):
        return httpx.MockTransport(self)
