#!/usr/bin/env bash
# Merope setup on macOS 12+ (Apple Silicon or Intel). Merope.app's setup window runs this hidden; it also works by
# hand:  bash scripts/setup_mac.sh
#   MEROPE_BUNDLE  the folder holding Merope's code (default: this script's merope folder)
#   MEROPE_HOME    where Merope lives and keeps her data (default: the same folder). Merope.app uses
#                  ~/Library/Application Support/Merope, so updates never touch the signed-off app bundle.
# No admin, no Homebrew, no Terminal:
#   copy      the code into MEROPE_HOME (data, models, .venv, config.json are never overwritten)
#   python    uv (one binary in bin/) makes .venv with its own Python 3.12 in python/
#   packages  requirements.txt + kokoro-onnx
#   voice     the Kokoro voice model in models/
#   ears      the speech-recognition model (config stt.model)
#   claude    Claude Code (the CLI Merope answers through), if it isn't installed yet
# Progress goes to stdout as lines the setup window reads: @@STEP id, @@DONE id, @@PCT n, @@INFO text,
# @@WARN text, @@FAIL text, @@OK. Safe to run again: pieces already there are kept.
set -uo pipefail

SRC="${MEROPE_BUNDLE:-$(cd "$(dirname "$0")/.." && pwd)}"
DEST="${MEROPE_HOME:-$SRC}"
STEP=setup
say() { printf '%s\n' "$*"; }
begin() { STEP="$1"; say "@@STEP $1"; }
done_() { say "@@DONE $1"; }
fail() { say "@@FAIL $STEP: $*"; exit 1; }
info_pipe() { while IFS= read -r l; do say "@@INFO $l"; done; }
export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"

fetch() {  # fetch <url> <file> <bytes or 0>
  local url="$1" out="$2" want="$3"
  if [ -f "$out" ] && { [ "$want" = 0 ] || [ "$(stat -f%z "$out")" = "$want" ]; }; then return 0; fi
  curl -fsSL --retry 3 -o "$out.part" "$url" &
  local pid=$! last=-1
  while kill -0 "$pid" 2>/dev/null; do
    if [ "$want" != 0 ] && [ -f "$out.part" ]; then
      local pct=$(( $(stat -f%z "$out.part") * 100 / want ))
      [ "$pct" != "$last" ] && { say "@@PCT $pct"; last=$pct; }
    fi
    sleep 1
  done
  wait "$pid" || { rm -f "$out.part"; return 1; }
  mv "$out.part" "$out"
}

# ------------------------------------------------------------------------------------------------ copy
begin copy
mkdir -p "$DEST" || fail "can't create $DEST"
if [ "$SRC" != "$DEST" ]; then
  # Python imports `merope` case-sensitively; copying into an old "Merope" folder would keep the wrong case
  real="$(ls -1 "$DEST" 2>/dev/null | grep -ix merope | head -1)"
  if [ -n "$real" ] && [ "$real" != "merope" ]; then
    mv "$DEST/$real" "$DEST/merope_tmp_$$" && mv "$DEST/merope_tmp_$$" "$DEST/merope" || fail "couldn't rename $real"
  fi
  say "@@INFO Copying Merope into $DEST"
  # the code package is replaced exactly, so files from older versions can't be imported by mistake
  rsync -a --delete --exclude __pycache__ "$SRC/merope/" "$DEST/merope/" || fail "copying the code failed"
  rsync -a --exclude data --exclude models --exclude .venv --exclude config.json --exclude secrets.bin \
    --exclude bin --exclude python --exclude __pycache__ "$SRC/" "$DEST/" || fail "copying failed"
  xattr -dr com.apple.quarantine "$DEST" 2>/dev/null || true
fi
cd "$DEST" || fail "no $DEST"
mkdir -p data models bin
chmod +x scripts/*.sh scripts/*.command shell/mac/merope-shell 2>/dev/null || true   # the web shell (web_shell.py)
done_ copy

# ------------------------------------------------------------------------------------------------ python
begin python
export UV_PYTHON_INSTALL_DIR="$DEST/python"
UV="$DEST/bin/uv"
if [ ! -x "$UV" ]; then
  say "@@INFO Downloading uv (Python installer)..."
  case "$(uname -m)" in arm64) T=aarch64-apple-darwin ;; *) T=x86_64-apple-darwin ;; esac
  TMP="$(mktemp -d)"
  fetch "https://github.com/astral-sh/uv/releases/latest/download/uv-$T.tar.gz" "$TMP/uv.tar.gz" 0 \
    || fail "couldn't download uv (check the internet connection)"
  tar -xzf "$TMP/uv.tar.gz" -C "$TMP" || fail "couldn't unpack uv"
  mv "$TMP/uv-$T/uv" "$UV" && chmod +x "$UV" || fail "couldn't place uv"
  rm -rf "$TMP"
fi
if [ ! -x .venv/bin/python ]; then
  say "@@INFO Getting Python 3.12..."
  "$UV" venv --seed --python-preference only-managed --python 3.12 .venv 2>&1 | info_pipe
  [ -x .venv/bin/python ] || fail "couldn't make Python's environment"
fi
done_ python

# ------------------------------------------------------------------------------------------------ packages
begin packages
say "@@INFO Installing Python packages (the first time takes a few minutes)..."
"$UV" pip install --python .venv/bin/python -r requirements.txt kokoro-onnx 2>&1 | info_pipe
[ "${PIPESTATUS[0]}" = 0 ] || fail "installing packages failed"
done_ packages

# ------------------------------------------------------------------------------------------------ voice
begin voice
K="https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0"
say "@@INFO Downloading her voice (350 MB)..."
fetch "$K/kokoro-v1.0.onnx" models/kokoro-v1.0.onnx 325532387 || fail "couldn't download the voice model"
fetch "$K/voices-v1.0.bin" models/voices-v1.0.bin 28214398 || fail "couldn't download the voices"
done_ voice

# ------------------------------------------------------------------------------------------------ ears
begin ears
say "@@INFO Downloading speech recognition (about 480 MB)..."
.venv/bin/python - <<'PY' 2>&1 | info_pipe
import json, pathlib
c = pathlib.Path("config.json")
c = c if c.exists() else pathlib.Path("config.default.json")
# the exact model merope.stt loads first on this Mac ("small" on the CPU path), never a different one
from merope.stt import first_model
m = first_model(json.loads(c.read_text(encoding="utf-8")).get("stt", {}))
from faster_whisper import download_model
download_model(m)
print("ready:", m)
PY
[ "${PIPESTATUS[0]}" = 0 ] || say "@@WARN The speech model will download on Merope's first start instead."
done_ ears

# ------------------------------------------------------------------------------------------------ claude
begin claude
if command -v claude >/dev/null 2>&1; then
  say "@@INFO Claude Code is already installed"
else
  say "@@INFO Installing Claude Code..."
  { curl -fsSL https://claude.ai/install.sh | bash; } 2>&1 | info_pipe
  command -v claude >/dev/null 2>&1 || say "@@WARN Claude Code didn't install: get it from claude.com/claude-code later."
fi
done_ claude

say "@@OK"
