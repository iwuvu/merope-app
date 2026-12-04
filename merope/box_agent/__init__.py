"""Merope's box agent: the small service that turns a Linux machine on the LAN into an agent computer.

It runs on the owner's Ubuntu box (installed once by scripts/box/install_linux_box.sh, under its own user
`merope-box`, its own ports and its own systemd unit). Merope's sisters run there instead of on the user's PC, so a
web or research job never takes the user's screen or mouse.

    python3 -m box_agent serve --config /etc/merope-box/box.json     # the service (systemd runs this)
    python3 -m box_agent serve --test --config box.json              # no Xvfb / Chrome / VNC (tests, dev)
    sudo /opt/merope-box/bin/merope-box pair                         # a new pairing code (shown once)

What it runs (desktop.py): Xvfb on its own display, a small window manager (openbox), Chrome with a persistent profile
(sign-ins stay in the box), x11vnc on localhost only and websockify + noVNC over TLS on the LAN, so the owner can
watch the box and take over. Jobs run the Claude Code CLI as the box user (runner.py).

Job API (server.py): HTTPS on the LAN address only, a bearer pairing token (only its hash is stored here), job
leases with fencing tokens (a late call from an old holder is refused), and interrupted -> "uncertain": a job cut off
by a box restart or a lost lease is never run again on its own. Output files go back to Merope.

Safety lives in Merope: every permission question the CLI asks comes back over the job stream as a control
request and is answered by Merope's never-list, permits and approval cards, exactly as on the PC.

Stdlib only (Python 3.10+), no import from the rest of Merope: this folder is copied to the box as it is.
"""
VERSION = "1.0.0"
