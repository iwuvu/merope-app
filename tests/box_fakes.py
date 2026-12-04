"""Fakes for the agent-computer tests: an in-process box agent (test mode: plain HTTP on 127.0.0.1, no Xvfb, Chrome
or VNC), a fake Claude Code CLI it runs, a throwaway TLS certificate, and a fake noVNC server. Nothing real is
started, paired or sent; every token is made at runtime."""
import datetime
import json
import os
import socket
import ssl
import sys
import tempfile
import textwrap
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from merope.box_agent import config as BC  # noqa: E402
from merope.box_agent.runner import Runner  # noqa: E402
from merope.box_agent.server import serve  # noqa: E402

FAKE_CLAUDE = textwrap.dedent('''
    import json, os, pathlib, sys, time
    args = sys.argv[1:]
    live = "--input-format" in args
    prompt = args[args.index("-p") + 1] if not live else ""
    def out(o):
        sys.stdout.write(json.dumps(o) + "\\n"); sys.stdout.flush()
    if live:
        prompt = json.loads(sys.stdin.readline())["message"]["content"]
    pathlib.Path(".box").mkdir(exist_ok=True)
    pathlib.Path(".box/args.json").write_text(json.dumps(args))
    pathlib.Path(".box/prompt.txt").write_text(prompt, encoding="utf-8")
    out({"type": "system", "subtype": "init", "session_id": "sess-box-1"})
    pathlib.Path("output/sub").mkdir(parents=True, exist_ok=True)
    pathlib.Path("output/report.txt").write_text("made-up fares: 3")
    pathlib.Path("output/sub/note.md").write_text("# made-up note")
    if "[slow]" in prompt:
        while True:
            time.sleep(0.05)
    if "[ask]" in prompt and live:
        out({"type": "control_request", "request_id": "q1", "request": {"subtype": "can_use_tool",
             "tool_name": "Bash", "input": {"command": "echo made-up"}}})
        resp = json.loads(sys.stdin.readline())
        out({"type": "assistant", "message": {"content": [{"type": "text",
             "text": "bash was " + resp["response"]["response"]["behavior"]}]}})
    out({"type": "result", "subtype": "success", "is_error": False,
         "result": "SUMMARY: Found three made-up fares.\\nANSWER: 42 rials, from https://fares.example.test/made-up (quoted: cheapest fare 42)", "session_id": "sess-box-1"})
''')


def wait(cond, timeout=10.0, step=0.02):
    end = time.time() + timeout
    while True:
        v = cond()
        if v:
            return v
        if time.time() > end:
            raise AssertionError("timed out waiting")
        time.sleep(step)


class FakeBox:
    """A box agent on 127.0.0.1 in test mode, with its own temp state and a fresh pairing token."""

    def __init__(self, tls: bool = False, max_jobs: int = 2, lease_s: float = 60):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        fake = root / "fake_claude.py"
        fake.write_text(FAKE_CLAUDE, encoding="utf-8")
        self.cfg = BC.load(None, state_dir=str(root / "state"), bind="127.0.0.1", api_port=0, internal_port=0,
                           test=True, claude=[sys.executable, str(fake)], max_jobs=max_jobs, lease_s=lease_s,
                           allow=[], tls_cert="", tls_key="", name="made-up-box")
        if tls:
            cert, key = make_cert(root)
            self.cfg.update(tls_cert=str(cert), tls_key=str(key))
        self.token = BC.new_token(self.cfg)
        self.runner = Runner(self.cfg)
        self.api, self.internal = serve(self.cfg, self.runner)
        self.port = self.api.server_address[1]
        self.cfg["internal_port"] = self.internal.server_address[1]

    def restart(self):
        """The box agent restarts (its process died): a new Runner over the same state folder."""
        self.close(keep=True)
        self.runner = Runner(self.cfg)
        self.api, self.internal = serve(self.cfg, self.runner)
        self.port = self.api.server_address[1]

    def close(self, keep=False):
        for s in (self.api, self.internal):
            s.shutdown()
            s.server_close()
        self.runner.shutdown()
        if not keep:
            time.sleep(0.1)
            self.tmp.cleanup()


def make_cert(folder: Path):
    """A throwaway self-signed certificate (like the install script's openssl one)."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "made-up-box")])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now - datetime.timedelta(days=1))
            .not_valid_after(now + datetime.timedelta(days=30)).sign(key, hashes.SHA256()))
    c, k = folder / "cert.pem", folder / "key.pem"
    c.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    k.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                    serialization.NoEncryption()))
    return c, k


class FakeNoVNC:
    """A TLS server standing in for the box's websockify + noVNC: answers GET /vnc.html, echoes anything else."""

    def __init__(self, cert, key):
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(str(cert), str(key))
        self.ctx = ctx
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(4)
        self.port = self.sock.getsockname()[1]
        threading.Thread(target=self._loop, daemon=True).start()

    def _loop(self):
        while True:
            try:
                c, _ = self.sock.accept()
            except OSError:
                return
            threading.Thread(target=self._one, args=(c,), daemon=True).start()

    def _one(self, c):
        try:
            s = self.ctx.wrap_socket(c, server_side=True)
            data = s.recv(4096)
            if data.startswith(b"GET /vnc.html"):
                body = b"<html>made-up noVNC</html>"
                s.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: " + str(len(body)).encode() + b"\r\n\r\n" + body)
            else:
                s.sendall(b"echo:" + data)
            s.close()
        except OSError:
            pass

    def close(self):
        self.sock.close()


def bearer(token):
    return {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}


def http(port, method, path, token=None, body=None):
    import http.client
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    c.request(method, path, body=json.dumps(body).encode() if body is not None else None,
              headers=bearer(token) if token else {})
    r = c.getresponse()
    data = r.read()
    c.close()
    try:
        return r.status, json.loads(data.decode() or "{}")
    except ValueError:
        return r.status, data


os.environ.setdefault("MEROPE_IGNORE_QUIET_CONTEXT", "1")
