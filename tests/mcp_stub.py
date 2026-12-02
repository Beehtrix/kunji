"""A tiny MCP server over stdio for the tests (plain JSON-RPC lines, no SDK, no network).

Usage: python mcp_stub.py [--marker FILE] [--exit-early]
Tools: echo, env_names, hang, crash, fail.
"""

import json
import os
import sys
import time

args = sys.argv[1:]
if "--marker" in args:
    with open(args[args.index("--marker") + 1], "w", encoding="utf-8") as marker:
        marker.write("started")
if "--exit-early" in args:
    sys.stderr.write("stub: cannot start\n")
    sys.exit(2)

TOOLS = [
    {
        "name": name,
        "description": f"stub tool {name}",
        "inputSchema": {"type": "object", "properties": {"text": {"type": "string"}}},
    }
    for name in ("echo", "env_names", "hang", "crash", "fail")
]


def reply(msg_id, result):
    sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": msg_id, "result": result}) + "\n")
    sys.stdout.flush()


def text(value, error=False):
    return {"content": [{"type": "text", "text": value}], "isError": error}


for line in sys.stdin:
    if not line.strip():
        continue
    msg = json.loads(line)
    method, msg_id = msg.get("method"), msg.get("id")
    if msg_id is None:
        continue  # notifications
    if method == "initialize":
        reply(
            msg_id,
            {
                "protocolVersion": msg["params"]["protocolVersion"],
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "stub", "version": "0"},
            },
        )
    elif method == "tools/list":
        reply(msg_id, {"tools": TOOLS})
    elif method == "tools/call":
        name = msg["params"]["name"]
        given = msg["params"].get("arguments") or {}
        if name == "echo":
            reply(msg_id, text("echo: " + str(given.get("text", ""))))
        elif name == "env_names":
            reply(msg_id, text(",".join(sorted(os.environ))))
        elif name == "hang":
            time.sleep(60)
        elif name == "crash":
            os._exit(3)
        else:
            reply(msg_id, text("it broke", error=True))
    else:
        reply(msg_id, {})
