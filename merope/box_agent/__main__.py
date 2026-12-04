"""python3 -m box_agent serve|pair|code|fingerprint [--config /etc/merope-box/box.json] [--test]"""
from __future__ import annotations

import argparse
import signal
import sys
import threading

from . import VERSION
from . import config as C


def main(argv=None):
    ap = argparse.ArgumentParser(prog="box_agent", description="Merope's box agent " + VERSION)
    ap.add_argument("cmd", choices=["serve", "pair", "fingerprint"])
    ap.add_argument("--config", default="/etc/merope-box/box.json")
    ap.add_argument("--test", action="store_true", help="no Xvfb/Chrome/VNC; plain HTTP allowed")
    a = ap.parse_args(argv)
    cfg = C.load(a.config, test=True if a.test else None)
    if a.cmd == "pair":
        tok = C.new_token(cfg)
        print("Pairing code (shown once; type it into Merope > Settings > Helpers > Where agents work):")
        print("  " + C.pairing_code(cfg, tok))
        return 0
    if a.cmd == "fingerprint":
        print(C.fingerprint(cfg["tls_cert"]))
        return 0
    from .desktop import Desktop
    from .runner import Runner
    from .server import serve
    runner = Runner(cfg)
    if runner.recovered:
        print(f"[box] {len(runner.recovered)} job(s) cut off by a restart are marked uncertain", flush=True)
    desktop = Desktop(cfg).start()
    runner.start_sweeper()
    serve(cfg, runner, desktop)
    print(f"[box] {cfg['name']} listening on {cfg['bind']}:{cfg['api_port']}", flush=True)
    done = threading.Event()
    for s in (signal.SIGINT, signal.SIGTERM):
        signal.signal(s, lambda *_: done.set())
    done.wait()
    runner.shutdown()
    desktop.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
