"""Merope.app's embedded Python (packaging/mac/Host.swift): turn the base interpreter into the venv's.

The host loads the venv's libpython with PYTHONHOME = the base interpreter and PYTHONPATH = this folder, so Python
imports this file at start-up. It adds the venv's site-packages (with its .pth files, as a venv python would), makes
sys.prefix the venv, and removes PYTHONHOME / PYTHONPATH again so other Pythons started from Merope (uv, a user's
script) don't inherit them. sys.executable stays Merope.app's own executable: children started through it keep
Merope's identity for macOS privacy.
"""
import os
import site
import sys


def boot(environ=os.environ, sys_mod=sys, site_mod=site):
    venv = environ.get("MEROPE_VENV", "")
    if venv:
        sp = os.path.join(venv, "lib", "python%d.%d" % sys_mod.version_info[:2], "site-packages")
        if os.path.isdir(sp):
            before = list(sys_mod.path)
            site_mod.addsitedir(sp)
            added = [p for p in sys_mod.path if p not in before]
            # the venv's packages come before the base interpreter's own, as in a venv python
            rest = [p for p in sys_mod.path if p not in added]
            base = next((i for i, p in enumerate(rest) if p.endswith("site-packages")), len(rest))
            sys_mod.path[:] = rest[:base] + added + rest[base:]
        sys_mod.prefix = sys_mod.exec_prefix = venv
    for k in ("PYTHONHOME", "PYTHONPATH"):
        environ.pop(k, None)
    host = environ.get("MEROPE_HOST", "")
    if host:
        sys_mod.executable = host


if __name__ != "__main__":
    try:
        boot()
    except Exception as e:  # noqa: BLE001 - never stop Python from starting
        sys.stderr.write("[merope-host] sitecustomize: %s\n" % e)
