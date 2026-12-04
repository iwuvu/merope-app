"""A tiny stdio MCP server inside each box job: one tool, `handoff`, that asks the user to step in.

The sister calls mcp__box__handoff {"instruction": "Sign in to your airline account"} when a sign-in, a code or a
captcha blocks her. The call goes to the box agent (127.0.0.1, with this job's own secret), Merope shows the
hand-off card ("Sign in here, then say done") and the live box screen, and the call returns once the user said
done. Like Grok Bot's box hand-off (request -> instruction -> end); no Grok Bot code.

Speaks MCP's JSON-RPC over stdio (newline-delimited): initialize, tools/list, tools/call, ping.
"""
from __future__ import annotations

import json
import os
import sys
import urllib.request

TOOL = {
    "name": "handoff",
    "description": ("Ask the user to take over the box screen for something only a person should do: sign in, "
                    "enter a code, solve a captcha, accept a prompt. Waits until they say done."),
    "inputSchema": {"type": "object", "properties": {"instruction": {
        "type": "string", "description": "One short plain instruction, e.g. 'Sign in to your bank'"}},
        "required": ["instruction"]},
}
PROTOCOL = "2025-06-18"


def ask(instruction: str, post=None) -> str:
    body = json.dumps({"job": os.environ.get("MEROPE_BOX_JOB", ""), "secret": os.environ.get("MEROPE_BOX_SECRET", ""),
                       "reason": instruction}).encode("utf-8")
    url = os.environ.get("MEROPE_BOX_INTERNAL", "http://127.0.0.1:8766") + "/internal/handoff"
    if post is not None:
        return post(url, body)
    req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=3600) as r:  # noqa: S310 - 127.0.0.1 only
        return json.loads(r.read().decode("utf-8")).get("result", "")


def handle(msg: dict, post=None) -> dict | None:
    mid, method = msg.get("id"), msg.get("method")
    if mid is None:
        return None                     # notifications (initialized, cancelled)
    if method == "initialize":
        res = {"protocolVersion": (msg.get("params") or {}).get("protocolVersion") or PROTOCOL,
               "capabilities": {"tools": {}}, "serverInfo": {"name": "merope-box", "version": "1.0.0"}}
    elif method == "tools/list":
        res = {"tools": [TOOL]}
    elif method == "ping":
        res = {}
    elif method == "tools/call":
        p = msg.get("params") or {}
        if p.get("name") != "handoff":
            return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32602, "message": "unknown tool"}}
        try:
            text = ask(str((p.get("arguments") or {}).get("instruction") or "Please take over"), post)
            res = {"content": [{"type": "text", "text": text}]}
        except Exception as e:  # noqa: BLE001
            res = {"content": [{"type": "text", "text": f"The hand-off failed ({e}). Ask the user in your final "
                                                        "message instead."}], "isError": True}
    else:
        return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": "method not found"}}
    return {"jsonrpc": "2.0", "id": mid, "result": res}


def main():
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            out = handle(json.loads(line))
        except ValueError:
            continue
        if out is not None:
            sys.stdout.write(json.dumps(out) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
