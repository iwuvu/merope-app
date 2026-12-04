"""Model providers. Every provider streams plain text chunks; the line protocol is parsed by the caller.

stream(system, history, text, images, cancelled) where images is a list of (base64 JPEG, caption).

Kinds:
  openai      any OpenAI-compatible /chat/completions server: Ollama, OpenAI, Gemini, OpenRouter, vLLM, a rented GPU
  anthropic   Claude through the official Anthropic SDK
  claude_cli  your Claude subscription through the official Claude Code CLI, personal use, fixed monthly cost
  codex_cli   your ChatGPT subscription through the official Codex CLI, personal use, fixed monthly cost
"""
import base64
import json
import re
import os
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path

import requests

from . import secrets
from .oshelp import NO_WINDOW

PRESETS = {
    "Local (Ollama)": {
        "kind": "openai", "id": "ollama", "coords": "norm1000", "base_url": "http://localhost:11434/v1", "model": "qwen3-vl:8b-instruct",
        "needs_key": False,
        "note": "Free, runs on your GPU. Start Ollama first. Turns take ~3 s once the model is loaded.",
    },
    "Rented GPU / custom server": {
        "kind": "openai", "id": "custom", "coords": "norm1000", "base_url": "http://YOUR-SERVER:8000/v1", "model": "Qwen/Qwen3-VL-8B-Instruct",
        "needs_key": False,
        "note": "Any OpenAI-compatible server, e.g. `vllm serve Qwen/Qwen3-VL-8B-Instruct --api-key KEY` on a rented GPU. "
                "Flat hourly cost.",
    },
    "OpenRouter": {
        "kind": "openai", "id": "openrouter", "coords": "norm1000", "base_url": "https://openrouter.ai/api/v1",
        "model": "qwen/qwen3-vl-32b-instruct", "needs_key": True,
        "note": "Pay per token. Open vision models cost well under a cent per turn; frontier models are listed too.",
    },
    "OpenAI": {
        "kind": "openai", "id": "openai", "base_url": "https://api.openai.com/v1", "model": "gpt-6.1-sol",
        "needs_key": True, "max_tokens_field": "max_completion_tokens", "send_temperature": False,
        "reasoning_effort": "low",
        "note": "gpt-6.1-sol is the model HeyClicky used for your turns. Pay per token (~$2 in / $10 out per "
                "million). Click Fetch to list the models your key can use.",
    },
    "Google Gemini": {
        "kind": "openai", "id": "gemini", "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
        "model": "", "needs_key": True, "usage_in_stream": False,
        "note": "Free tier: get a key at aistudio.google.com/apikey (no card). Fast, and it sees your screen. "
                "Leave the model empty and Merope picks the newest Flash model.",
    },
    "xAI (Grok)": {
        "kind": "openai", "id": "xai", "base_url": "https://api.x.ai/v1", "model": "", "needs_key": True,
        "note": "Grok through xAI's OpenAI-compatible API, pay per token. Click Fetch to list models; pick one "
                "that takes images so it can see your screen.",
    },
    "Mistral": {
        "kind": "openai", "id": "mistral", "base_url": "https://api.mistral.ai/v1", "model": "", "needs_key": True,
        "note": "Mistral's API, pay per token. Click Fetch to list models; pick one that takes images.",
    },
    "DeepSeek": {
        "kind": "openai", "id": "deepseek", "base_url": "https://api.deepseek.com/v1", "model": "", "needs_key": True,
        "note": "DeepSeek's API, pay per token and cheap. If the model can't take images, set Screenshots to "
                "Never below.",
    },
    "Groq": {
        "kind": "openai", "id": "groq", "coords": "norm1000", "base_url": "https://api.groq.com/openai/v1",
        "model": "", "needs_key": True,
        "note": "Open models on Groq's very fast hardware, pay per token. Click Fetch to list models.",
    },
    "Anthropic (Claude API)": {
        "kind": "anthropic", "id": "anthropic", "model": "claude-opus-5-5", "effort": "low", "needs_key": True,
        "note": "Claude through the official SDK, pay per token. Effort 'low' keeps voice replies fast. "
                "Refusal fallbacks are on for models that support them.",
    },
    "Claude subscription (Claude Code)": {
        "kind": "claude_cli", "id": "claude_cli", "model": "sonnet", "effort": "low", "needs_key": False,
        "note": "Fixed cost: uses your Claude Pro/Max plan through the official `claude` CLI on this PC (personal use "
                "only; counts toward your plan's usage limits). Merope keeps one CLI process started in advance, "
                "replaces Claude Code's coding prompt with its own short one, and turns off tools and MCP to save "
                "tokens. ANTHROPIC_API_KEY is removed for this route so it never bills the API.",
    },
    "ChatGPT subscription (Codex CLI)": {
        "kind": "codex_cli", "id": "codex_cli", "model": "", "needs_key": False,
        "note": "Fixed cost: uses your ChatGPT plan through the official `codex` CLI (install with "
                "`npm i -g @openai/codex`, then `codex login`). Personal use only, slower, no token streaming. "
                "OPENAI_API_KEY is removed for this route so it uses your plan.",
    },
}


def settings_for(cfg: dict, name: str) -> dict:
    s = dict(PRESETS.get(name, PRESETS["Local (Ollama)"]))
    s.update(cfg.get("providers", {}).get(name, {}))
    return s


def make_provider(cfg: dict, name: str):
    s = settings_for(cfg, name)
    kind = s["kind"]
    if kind == "openai":
        return OpenAICompatible(s)
    if kind == "anthropic":
        return AnthropicProvider(s)
    if kind == "claude_cli":
        return ClaudeCodeCLI(s)
    if kind == "codex_cli":
        return CodexCLI(s)
    raise ValueError(f"unknown provider kind {kind}")


def _history_text(history):
    return [{"role": h["role"], "content": h["content"]} for h in history]


# ---------------------------------------------------------------------------------------------------------
class OpenAICompatible:
    WARM_EVERY_S = 45

    def __init__(self, s: dict):
        self.s = s
        self.key = secrets.get_key(s["id"]) or ("ollama" if s["id"] == "ollama" else "none")
        self.usage = {}
        self.http = requests.Session()   # one kept-alive connection: no new TLS handshake every turn
        self._warmed = 0.0

    def prewarm(self):
        """Called on key-down (HeyClicky's /brain/prewarm): Ollama loads the model into the GPU and keeps it there;
        a cloud endpoint gets its connection opened, so the turn starts on a warm socket."""
        if time.time() - self._warmed < self.WARM_EVERY_S:
            return
        self._warmed = time.time()
        base = self.s["base_url"].rstrip("/")
        try:
            if self.s["id"] == "ollama":
                self.http.post(base.rsplit("/v1", 1)[0] + "/api/generate",
                               json={"model": self.s["model"], "keep_alive": "30m"}, timeout=(2, 60))
            else:
                self.http.get(base + "/models", headers=self._headers(), timeout=(3, 5))
        except Exception:  # noqa: BLE001 - a warm-up only
            pass

    def _auto_model(self):
        """Gemini's free tier with no model picked: the newest fast "flash" model that takes images."""
        if self.s.get("model") or self.s["id"] != "gemini":
            return
        try:
            names = [m for m in self.list_models() if "flash" in m and not re.search(r"image|tts|live|audio|embed", m)]
        except Exception:  # noqa: BLE001
            names = []
        if names:
            pick = sorted(names, key=lambda m: ("lite" in m, "preview" in m or "exp" in m, m), reverse=False)
            pick = sorted(pick, key=lambda m: [int(x) for x in re.findall(r"\d+", m)[:2]] or [0], reverse=True)
            self.s["model"] = pick[0].removeprefix("models/")
            print(f"[llm] gemini: using {self.s['model']}", flush=True)

    def _headers(self):
        return {"Authorization": f"Bearer {self.key}"}

    def stream(self, system, history, text, images, cancelled=lambda: False):
        self._auto_model()
        s = self.s
        content = []
        for b64, caption in images:
            content += [{"type": "text", "text": caption},
                        {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}}]
        content.append({"type": "text", "text": text})
        body = {
            "model": s["model"],
            "stream": True,
            "messages": [{"role": "system", "content": system}, *_history_text(history),
                         {"role": "user", "content": content}],
            s.get("max_tokens_field", "max_tokens"): int(s.get("max_tokens", 400)),
        }
        if s.get("send_temperature", True):
            body["temperature"] = float(s.get("temperature", 0.3))
        if s.get("usage_in_stream", True):
            body["stream_options"] = {"include_usage": True}
        if s.get("reasoning_effort"):
            body["reasoning_effort"] = s["reasoning_effort"]
        if s["id"] == "ollama":
            body["keep_alive"] = "30m"     # stay loaded between turns (a cold load costs seconds)
        url = s["base_url"].rstrip("/") + "/chat/completions"
        r = self.http.post(url, headers=self._headers(), json=body, stream=True, timeout=(10, 120))
        optional = [k for k in ("stream_options", "reasoning_effort", "temperature") if k in body]
        if r.status_code == 400 and optional:  # some servers/models reject optional fields: retry without them
            for k in optional:
                body.pop(k)
            r = self.http.post(url, headers=self._headers(), json=body, stream=True, timeout=(10, 120))
        if r.status_code >= 400:
            raise RuntimeError(f"{r.status_code}: {r.text[:300]}")
        self.usage = {}
        r.encoding = "utf-8"   # SSE is UTF-8; without this requests guesses ISO-8859-1 and "that's" comes out "thatâ€™s"
        with r:
            for raw in r.iter_lines(decode_unicode=True):
                if cancelled():
                    return
                if not raw or not raw.startswith("data:"):
                    continue
                data = raw[5:].strip()
                if data == "[DONE]":
                    break
                try:
                    ev = json.loads(data)
                except json.JSONDecodeError:
                    continue
                if ev.get("usage"):
                    self.usage = {"in": ev["usage"].get("prompt_tokens"), "out": ev["usage"].get("completion_tokens")}
                for ch in ev.get("choices") or []:
                    piece = (ch.get("delta") or {}).get("content")
                    if piece:
                        yield piece

    def list_models(self):
        r = requests.get(self.s["base_url"].rstrip("/") + "/models", headers=self._headers(), timeout=15)
        r.raise_for_status()
        return sorted(m["id"].removeprefix("models/") for m in r.json().get("data", []))

    def close(self):
        pass


# ---------------------------------------------------------------------------------------------------------
_EFFORT_MODELS = ("claude-opus-5", "claude-sonnet-5", "claude-haiku-5", "claude-fable-5", "claude-mythos-5")
_FALLBACK_MODELS = ("claude-opus-5", "claude-sonnet-5-5", "claude-fable-5", "claude-mythos-5")


def _claude_content(images, text):
    content = []
    for b64, caption in images:
        content += [{"type": "text", "text": caption},
                    {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": b64}}]
    content.append({"type": "text", "text": text})
    return content


class AnthropicProvider:
    def __init__(self, s: dict):
        import anthropic

        self.anthropic = anthropic
        self.s = s
        key = secrets.get_key("anthropic")
        self.client = anthropic.Anthropic(api_key=key) if key else anthropic.Anthropic()
        self.usage = {}

    def stream(self, system, history, text, images, cancelled=lambda: False):
        a, s = self.anthropic, self.s
        model = s["model"]
        kwargs = dict(
            model=model,
            max_tokens=64000,
            # the system prompt is identical turn to turn (main.add_prompt_extra dynamic=False), so cache it:
            # later turns read it from the cache (faster first token, ~10x cheaper input)
            system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
            messages=[*_history_text(history), {"role": "user", "content": _claude_content(images, text)}],
        )
        if model.startswith(_EFFORT_MODELS):
            kwargs["output_config"] = {"effort": s.get("effort", "low")}
        betas = []
        if model.startswith(_FALLBACK_MODELS):
            betas.append("server-side-fallback-2026-07-01")
            kwargs["fallbacks"] = "default"
        try:
            with self.client.beta.messages.stream(betas=betas, **kwargs) as st:
                for piece in st.text_stream:
                    if cancelled():
                        return
                    yield piece
                final = st.get_final_message()
        except a.AuthenticationError:
            raise RuntimeError("Anthropic rejected the API key. Set it in Models.") from None
        except a.NotFoundError:
            raise RuntimeError(f"Model {model!r} not found. Click Fetch to list models.") from None
        except a.RateLimitError:
            raise RuntimeError("Anthropic rate limit hit; try again shortly.") from None
        except a.APIStatusError as e:
            raise RuntimeError(f"Anthropic API error {e.status_code}: {e.message}") from None
        except a.APIConnectionError:
            raise RuntimeError("Can't reach the Anthropic API (network).") from None
        self.usage = {"in": final.usage.input_tokens, "out": final.usage.output_tokens}
        if final.stop_reason == "refusal":
            yield "\nSAY: Sorry, I can't help with that one.\n"
        elif final.stop_reason == "max_tokens":
            yield "\n"

    def list_models(self):
        return [m.id for m in self.client.models.list()]

    def close(self):
        pass


# ---------------------------------------------------------------------------------------------------------
_WORK = Path(tempfile.gettempdir()) / "merope"


def _history_block(history):
    past = "\n".join(f"{h['role']}: {h['content']}" for h in history)
    return f"Earlier in this conversation:\n{past}\n\n" if past else ""


class ClaudeCodeCLI:
    """Your own Claude plan through the official CLI's headless mode, tuned for a voice assistant:

    - one `claude -p` process is started ahead of time and waits for input, hiding CLI start-up
    - the screenshot goes inside the message (stream-json input), so no tool round trip is needed
    - Claude Code's long coding system prompt is replaced by Merope's short one; tools, MCP servers,
      slash commands and user/project settings are off, which keeps each turn small
    """

    def __init__(self, s: dict):
        from .protocol import SYSTEM_PX

        self.s = s
        self.system = SYSTEM_PX
        self.exe = shutil.which("claude")
        if not self.exe:
            raise RuntimeError("Claude Code CLI not found. Install it from claude.com/claude-code and sign in.")
        _WORK.mkdir(exist_ok=True)
        self.usage = {}
        self._lock = threading.Lock()
        self._standby = {}      # system prompt -> warm process started with it (insertion order = least recent first)
        self._spawn_standby(self.system)

    # The system prompt is a CLI flag, so a warm process only fits one prompt. The drive alternates its step prompt
    # with the verifier's (and the companion's own turn prompt in between), so one warm process per distinct prompt,
    # at most MAX_WARM, least recently used dropped first: no step pays a CLI cold start.
    MAX_WARM = 3
    _sync = False           # tests: start standbys inline instead of on a thread

    @staticmethod
    def _prompt_file(text):
        """The system prompt as a file: on Windows a command line is capped at 32,767 characters (WinError 206), and
        her prompt (profile, tools, skills) can pass that. One file per distinct prompt, named by its hash."""
        import hashlib
        _WORK.mkdir(exist_ok=True)
        f = _WORK / ("system-" + hashlib.sha256(text.encode("utf-8")).hexdigest()[:16] + ".md")
        if not f.exists():
            tmp = f.with_suffix(".tmp")
            tmp.write_text(text, encoding="utf-8")
            os.replace(tmp, f)
        return str(f)

    def _spawn(self, system=None):
        cmd = [self.exe, "-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose",
               "--include-partial-messages", "--system-prompt-file", self._prompt_file(system or self.system),
               "--tools", "",
               "--strict-mcp-config", "--disable-slash-commands", "--no-session-persistence",
               "--setting-sources", "local"]
        if self.s.get("model"):
            cmd += ["--model", self.s["model"]]
        if self.s.get("effort"):
            cmd += ["--effort", self.s["effort"]]
        env = {k: v for k, v in os.environ.items()
               if k not in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAUDECODE")}
        return subprocess.Popen(cmd, cwd=_WORK, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True, encoding="utf-8", env=env,
                                creationflags=NO_WINDOW)  # CREATE_NO_WINDOW (0 off Windows)

    @staticmethod
    def _kill(p):
        if p is not None and p.poll() is None:
            try:
                p.kill()
            except Exception:  # noqa: BLE001
                pass

    def _spawn_standby(self, system):
        def run():
            try:
                p = self._spawn(system)
            except Exception:  # noqa: BLE001 - the next _take spawns in the foreground
                return
            with self._lock:
                old = self._standby.pop(system, None)
                self._standby[system] = p
                evict = []
                while len(self._standby) > self.MAX_WARM:
                    evict.append(self._standby.pop(next(iter(self._standby))))
            for q in [old] + evict:
                self._kill(q)
        if self._sync:
            run()
        else:
            threading.Thread(target=run, daemon=True).start()

    def _take(self, system=None):
        system = system or self.system
        with self._lock:
            p = self._standby.pop(system, None)
        self.last_warm = p is not None and p.poll() is None   # main.timing_line: warm process or a cold start
        if not self.last_warm:
            p = self._spawn(system)
        self._spawn_standby(system)  # the next call with this prompt finds a warm process
        return p

    def prewarm(self):
        """Key-down: make sure a warm process for the current system prompt is starting (no cold start later)."""
        with self._lock:
            p = self._standby.get(self.system)
        if p is None or p.poll() is not None:
            self._spawn_standby(self.system)

    def _drop_standbys(self):
        with self._lock:
            olds, self._standby = list(self._standby.values()), {}
        for q in olds:
            self._kill(q)

    def stream(self, system, history, text, images, cancelled=lambda: False):
        if system:
            self.system = system   # the last prompt used (tools, plugin notes); others stay warm
        p = self._take(self.system)
        msg = {"type": "user", "message": {"role": "user",
                                           "content": _claude_content(images, _history_block(history) + text)}}
        p.stdin.write(json.dumps(msg) + "\n")
        p.stdin.close()
        saw_delta, final_text = False, ""
        t0 = time.perf_counter()
        try:
            for raw in p.stdout:
                if cancelled():
                    p.kill()
                    return
                try:
                    ev = json.loads(raw)
                except json.JSONDecodeError:
                    continue
                if ev.get("type") == "rate_limit_event":     # plan usage (merope/usage.py)
                    try:
                        from . import usage
                        usage.record(ev.get("rate_limit_info") or {})
                    except Exception:  # noqa: BLE001
                        pass
                    continue
                if ev.get("type") == "stream_event":
                    e = ev.get("event", {})
                    if e.get("type") == "content_block_delta" and e.get("delta", {}).get("type") == "text_delta":
                        saw_delta = True
                        yield e["delta"]["text"]
                    elif e.get("type") == "content_block_stop" and saw_delta:
                        yield "\n"
                elif ev.get("type") == "result":
                    final_text = ev.get("result") or ""
                    u = ev.get("usage") or {}
                    self.usage = {
                        "in": (u.get("input_tokens") or 0) + (u.get("cache_read_input_tokens") or 0)
                              + (u.get("cache_creation_input_tokens") or 0),
                        "out": u.get("output_tokens"),
                        "api_equivalent_usd": ev.get("total_cost_usd"),
                        "seconds": round(time.perf_counter() - t0, 2),
                    }
                    if ev.get("is_error"):
                        # the warm standby may carry the same stale state (e.g. started while signed out):
                        # drop them all so the next turn starts a fresh CLI after a sign-in
                        self._drop_standbys()
                        if "not logged in" in final_text.lower():
                            raise RuntimeError("Claude isn't signed in. Open Settings › Models and click Sign in "
                                               "on the Account row.")
                        raise RuntimeError(f"claude CLI: {final_text[:300]}")
                    break
            if not saw_delta and final_text:
                yield final_text
        finally:
            if p.poll() is None:
                try:
                    p.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    p.kill()
            if p.returncode not in (0, None) and not saw_delta and not final_text:
                err = p.stderr.read() if p.stderr else ""
                raise RuntimeError(f"claude CLI exited {p.returncode}: {err[:300]}")

    def list_models(self):
        return ["haiku", "sonnet", "opus"]

    def close(self):
        self._drop_standbys()


class CodexCLI:
    """Your own ChatGPT plan via the official Codex CLI. Untested here (Codex is not installed on this PC)."""

    def __init__(self, s: dict):
        self.s = s
        self.exe = shutil.which("codex")
        if not self.exe:
            raise RuntimeError("Codex CLI not found. Install it (npm i -g @openai/codex), then run `codex login`.")
        _WORK.mkdir(exist_ok=True)
        self.usage = {}

    def stream(self, system, history, text, images, cancelled=lambda: False):
        paths, captions = [], []
        for i, (b64, caption) in enumerate(images):
            path = _WORK / f"img-{int(time.time() * 1000)}-{i}.jpg"
            path.write_bytes(base64.b64decode(b64))
            paths.append(path)
            captions.append(f"Image {i + 1}: {caption}")
        prompt = system + "\n\n" + "\n".join(captions) + "\n\n" + _history_block(history) + text
        cmd = [self.exe, "exec", "--json", "--skip-git-repo-check", "--sandbox", "read-only"]
        for path in paths:
            cmd += ["-i", str(path)]
        if self.s.get("model"):
            cmd += ["-m", self.s["model"]]
        cmd.append(prompt)
        env = {k: v for k, v in os.environ.items() if k != "OPENAI_API_KEY"}
        p = subprocess.Popen(cmd, cwd=_WORK, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env,
                             text=True, encoding="utf-8", creationflags=NO_WINDOW)
        got = False
        try:
            for raw in p.stdout:
                if cancelled():
                    p.kill()
                    return
                try:
                    ev = json.loads(raw)
                except json.JSONDecodeError:
                    continue
                item = ev.get("item") or ev.get("msg") or {}
                if item.get("type") in ("agent_message", "assistant_message") and item.get("text"):
                    got = True
                    yield item["text"] + "\n"
            p.wait(timeout=10)
            if not got:
                raise RuntimeError(f"codex CLI gave no answer: {(p.stderr.read() or '')[:300]}")
        finally:
            for path in paths:
                path.unlink(missing_ok=True)

    def list_models(self):
        return []

    def close(self):
        pass
