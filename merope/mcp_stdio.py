"""A tiny MCP server over stdio (newline-delimited JSON-RPC 2.0) for Merope's own connectors (mcp_google, mcp_mail).

Claude Code starts these as stdio MCP servers for background jobs and tasks (jobs_core.mcp_servers). They read the
user's sign-ins from Merope's encrypted store (merope/secrets.py, DPAPI: same Windows user only), so they work
whichever Claude account runs the job.

    server = Server("merope-google", "0.1")
    @server.tool("gmail_search", "Search Gmail", {"query": {"type": "string"}}, required=["query"])
    def gmail_search(query): ...
    server.run()
"""
import json
import sys
import traceback

PROTOCOL = "2025-06-18"


class ToolError(Exception):
    """A tool failed in a way the model should read (returned as isError content, not a protocol error)."""


class Server:
    def __init__(self, name: str, version: str = "0.1", instructions: str = ""):
        self.name, self.version, self.instructions = name, version, instructions
        self.tools: dict[str, dict] = {}

    def tool(self, name, description, props: dict, required=(), read_only=True):
        def deco(fn):
            self.tools[name] = {"fn": fn, "spec": {
                "name": name, "description": description,
                "inputSchema": {"type": "object", "properties": props, "required": list(required)},
                "annotations": {"readOnlyHint": bool(read_only)}}}
            return fn
        return deco

    # ---- protocol
    def handle(self, msg: dict):
        """One request -> its response dict (None for notifications)."""
        mid, method, params = msg.get("id"), msg.get("method"), msg.get("params") or {}
        if mid is None:
            return None
        try:
            if method == "initialize":
                res = {"protocolVersion": params.get("protocolVersion") or PROTOCOL,
                       "capabilities": {"tools": {"listChanged": False}},
                       "serverInfo": {"name": self.name, "version": self.version}}
                if self.instructions:
                    res["instructions"] = self.instructions
            elif method == "ping":
                res = {}
            elif method == "tools/list":
                res = {"tools": [t["spec"] for t in self.tools.values()]}
            elif method == "tools/call":
                res = self.call(params.get("name"), params.get("arguments") or {})
            else:
                return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"no method {method}"}}
        except Exception as e:  # noqa: BLE001
            return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32603, "message": str(e)[:300]}}
        return {"jsonrpc": "2.0", "id": mid, "result": res}

    def call(self, name, args):
        t = self.tools.get(name)
        if t is None:
            return {"content": [{"type": "text", "text": f"Unknown tool {name}"}], "isError": True}
        try:
            if (t["spec"].get("annotations") or {}).get("readOnlyHint", True):
                out = t["fn"](**args)
            else:   # inside a job: the side-effect ledger (merope/effects.py) refuses a repeat, logs before/after
                from merope import effects
                try:
                    out = effects.guarded(name, args, lambda: t["fn"](**args))
                except effects.RepeatRefused as e:
                    raise ToolError(str(e)) from None
        except ToolError as e:
            return {"content": [{"type": "text", "text": str(e)}], "isError": True}
        except TypeError as e:
            return {"content": [{"type": "text", "text": f"Bad arguments: {e}"}], "isError": True}
        except Exception as e:  # noqa: BLE001
            traceback.print_exc(file=sys.stderr)
            return {"content": [{"type": "text", "text": f"{type(e).__name__}: {e}"}], "isError": True}
        text = out if isinstance(out, str) else json.dumps(out, ensure_ascii=False, indent=1)
        return {"content": [{"type": "text", "text": text}]}

    def run(self, stdin=None, stdout=None):
        stdin = stdin or sys.stdin
        stdout = stdout or sys.stdout
        for line in stdin:
            line = line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except ValueError:
                continue
            msgs = msg if isinstance(msg, list) else [msg]
            outs = [r for r in (self.handle(m) for m in msgs if isinstance(m, dict)) if r is not None]
            for r in outs:
                stdout.write(json.dumps(r, ensure_ascii=False) + "\n")
            stdout.flush()


def list_tools_stdio(command: str, args: list, env: dict | None = None, timeout: float = 30.0, cwd=None) -> list:
    """Start a stdio MCP server, initialize, tools/list, stop it. Returns the tool specs (Integrations "Test")."""
    import os
    import subprocess
    p = subprocess.Popen([command, *args], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         text=True, encoding="utf-8", env={**os.environ, **(env or {})}, cwd=cwd,
                         creationflags=0x08000000 if os.name == "nt" else 0)
    try:
        def send(o):
            p.stdin.write(json.dumps(o) + "\n")
            p.stdin.flush()

        def recv(want):
            import time
            t0 = time.monotonic()
            while time.monotonic() - t0 < timeout:
                line = p.stdout.readline()
                if not line:
                    break
                try:
                    m = json.loads(line)
                except ValueError:
                    continue
                if m.get("id") == want:
                    if m.get("error"):
                        raise RuntimeError(m["error"].get("message"))
                    return m.get("result") or {}
            raise RuntimeError("the connector didn't answer: " + (p.stderr.read() if p.poll() is not None else "")[-300:])

        send({"jsonrpc": "2.0", "id": 1, "method": "initialize",
              "params": {"protocolVersion": PROTOCOL, "capabilities": {}, "clientInfo": {"name": "Merope", "version": "1"}}})
        recv(1)
        send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        send({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        return recv(2).get("tools", [])
    finally:
        try:
            p.kill()
            p.wait(5)
        except Exception:  # noqa: BLE001
            pass
        for f in (p.stdin, p.stdout, p.stderr):
            try:
                f.close()
            except Exception:  # noqa: BLE001
                pass
