# ADR 0003: WhatsApp as a linked device through neonize

Date: 2026-12-04. Status: accepted.

## Context
WhatsApp was driven on screen (Tier 3, `merope/macros/whatsapp.py`). The user approved linking a device so sends can
go through an API (Tier 1) with the screen as the fallback. It must install and run on Windows x64 and macOS
(arm64 and x64) with no compiler on the user's machines.

## Options
- `lharries/whatsapp-mcp` (MIT): a whatsmeow bridge in Go plus a Python MCP server. Needs the Go toolchain, and on
  Windows CGO (gcc) for go-sqlite3. Neither is on this PC, and neither should be required of users.
- Baileys (Node): Node isn't guaranteed on the Mac, and it's a second runtime to supervise.
- **neonize** (`krypton-byte/neonize`, Apache-2.0): Python bindings for the same whatsmeow core, with the compiled Go
  library inside the wheel for win_amd64, win_arm64, macosx arm64 and x86_64 (about 7 MB each). pip only.

## Decision
neonize 0.12.4 (pinned in `wa_bridge.PACKAGE`), installed on first "Link WhatsApp" into `data/wa-bridge/py`
(pip --target; uv as the fallback). It is never added to requirements.txt, so its protobuf pin can't clash with
Merope's packages. It runs as a supervised worker (`python -m merope.wa_bridge serve`) serving a token-protected
REST API on 127.0.0.1, with the session in `data/wa-bridge/session.sqlite3`. One worker per session: a second Merope
process attaches through `data/wa-bridge/bridge.json`. The worker exits when its parent does.

Shims: `typing.Self` for Python 3.10 (the Windows venv); a `magic` stand-in when libmagic is missing (the Mac has
no Homebrew libmagic by default; MIME types are passed explicitly).

## Consequences
- Sends skip the screen when linked, and the evidence says "sent via linked WhatsApp (API)". If the bridge is not
  linked, is switched off (`whatsapp.bridge: "off"`) or fails, the screen recipe runs unchanged.
- The Mac path is untested here: the wheel, the magic stand-in, and pip inside the Mac venv.
