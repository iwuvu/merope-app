"""Integrations: a catalog of apps with an official remote MCP server, connected with one click (no Qt here;
merope/ui/integrations_backend.py wraps this for the UI).

HeyClicky lists CONNECTED / AVAILABLE apps and connects them through hosted OAuth (Composio, via its Worker). Merope
has no server, so it does what HeyClicky does for custom connectors, locally: standard MCP OAuth 2.1.

    connect: probe the MCP endpoint (JSON-RPC initialize; a 401 carries WWW-Authenticate resource_metadata)
          -> protected-resource metadata (RFC 9728) -> authorization-server metadata (RFC 8414 / OIDC discovery)
          -> dynamic client registration (RFC 7591) -> PKCE S256 + state -> system browser -> loopback callback
             http://127.0.0.1:<random port>/callback (state checked) -> token exchange (with the RFC 8707 resource)
    store:   access token in secrets.bin (DPAPI) under "mcp:<id>" (what jobs_core puts in the job's environment),
             refresh token / expiry / token endpoint / client under "mcp-oauth:<id>" (JSON)
    config:  jobs.connections gets {"name": <id>, "type": "http", "url", "enabled": true, "integration": <id>}, so
             background jobs see it in data/jobs/mcp.json with no jobs code changes
    refresh: a background thread refreshes tokens REFRESH_MARGIN_S before they expire; ensure_fresh(id) on demand
    test:    MCP initialize + tools/list over streamable HTTP (counts tools; reads no data)

Token apps (a pasted API key or personal access token) skip OAuth: connect_token(id, key).
"""
import base64
import hashlib
import html
import http.server
import json
import re
import secrets as _rand
import socketserver
import threading
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from pathlib import Path

from .config import ROOT

CATALOG_PATH = ROOT / "data" / "integrations_catalog.json"   # optional override / additions (same fields)
PROTOCOL_VERSION = "2025-06-18"
CLIENT_NAME = "Merope"
CALLBACK_HOST = "127.0.0.1"
SIGN_IN_TIMEOUT_S = 300
REFRESH_MARGIN_S = 300           # refresh this long before expiry
REFRESH_PERIOD_S = 60            # background check interval
HTTP_TIMEOUT_S = 15
USER_AGENT = "Merope/0.9 (MCP client)"

# --------------------------------------------------------------------------------------------- catalog
# Each: id (also the MCP server name jobs see), name, category, url (streamable HTTP MCP endpoint), auth "oauth" |
# "token", docs, source (where the endpoint was confirmed), description, and for token apps token_hint / token_url.
# Only vendor-run endpoints confirmed on the vendor's own documentation are listed.
def _app(iid, name, category, url, auth, docs, description, source=None, **extra):
    return {"id": iid, "name": name, "category": category, "url": url, "auth": auth, "docs": docs,
            "source": source or docs, "description": description, **extra}


# Verified 2026-11-28 on the vendors' docs plus an anonymous GET of each server's OAuth metadata (a
# registration_endpoint means dynamic client registration). Left out because their OAuth needs a pre-registered
# or reviewed client (no generic DCR): Asana v2, HubSpot, Slack, Box, Figma, Vercel. SSE-only servers are left out
# (jobs_core writes type "http" = streamable HTTP).
DEFAULT_CATALOG = [
    _app("notion", "Notion", "Notes & docs", "https://mcp.notion.com/mcp", "oauth",
         "https://developers.notion.com/docs/get-started-with-mcp", "Read and update your Notion pages and databases"),
    _app("linear", "Linear", "Project management", "https://mcp.linear.app/mcp", "oauth",
         "https://linear.app/docs/mcp", "Find, create and update Linear issues and projects"),
    _app("github", "GitHub", "Developer", "https://api.githubcopilot.com/mcp/", "token",
         "https://docs.github.com/en/copilot/how-tos/provide-context/use-mcp/set-up-the-github-mcp-server",
         "Work with repositories, issues and pull requests",
         token_url="https://github.com/settings/personal-access-tokens/new",
         token_hint="A personal access token (fine-grained is best) with access to the repositories jobs may use. "
                    "GitHub's OAuth needs a pre-registered app, so a token is the way in."),
    _app("atlassian", "Atlassian", "Project management", "https://mcp.atlassian.com/v2/mcp", "oauth",
         "https://support.atlassian.com/atlassian-rovo-mcp-server/docs/getting-started-with-the-atlassian-remote-mcp-server/",
         "Search and update Jira issues and Confluence pages"),
    _app("sentry", "Sentry", "Developer", "https://mcp.sentry.dev/mcp", "oauth", "https://mcp.sentry.dev/",
         "Look into errors, issues and releases in Sentry"),
    _app("stripe", "Stripe", "Payments", "https://mcp.stripe.com", "oauth", "https://docs.stripe.com/mcp",
         "Look up customers, payments and invoices in Stripe"),
    _app("zapier", "Zapier", "Automation", "https://mcp.zapier.com/api/v1/connect", "oauth",
         "https://docs.zapier.com/mcp/overview/how-connections-work", "Run the Zapier actions you have set up"),
    _app("cloudflare", "Cloudflare", "Developer", "https://mcp.cloudflare.com/mcp", "oauth",
         "https://developers.cloudflare.com/agents/model-context-protocol/mcp-servers-for-cloudflare/",
         "Manage Workers, DNS, storage and logs on your Cloudflare account", monogram="CF"),
    _app("cloudflare-docs", "Cloudflare Docs", "Developer", "https://docs.mcp.cloudflare.com/mcp", "none",
         "https://developers.cloudflare.com/agents/model-context-protocol/mcp-servers-for-cloudflare/",
         "Search Cloudflare's developer documentation", monogram="CF"),
    _app("intercom", "Intercom", "Customer support", "https://mcp.intercom.com/mcp", "oauth",
         "https://developers.intercom.com/docs/guides/mcp", "Search conversations, contacts and tickets in Intercom"),
    _app("paypal", "PayPal", "Payments", "https://mcp.paypal.com/mcp", "oauth",
         "https://developer.paypal.com/docsai/developer/tools/ai/mcp-quickstart",
         "Manage invoices, orders and disputes in PayPal"),
    _app("square", "Square", "Payments", "https://mcp.squareup.com/mcp", "oauth", "https://developer.squareup.com/docs/mcp",
         "Look up orders, payments and catalog items in Square"),
    _app("webflow", "Webflow", "Websites", "https://mcp.webflow.com/mcp", "oauth",
         "https://developers.webflow.com/mcp/reference/getting-started", "Edit Webflow sites, pages and CMS items"),
    _app("canva", "Canva", "Design", "https://mcp.canva.com/mcp", "oauth",
         "https://www.canva.dev/docs/connect/canva-mcp-server-setup/", "Find, create and export your Canva designs"),
    _app("supabase", "Supabase", "Developer", "https://mcp.supabase.com/mcp", "oauth",
         "https://supabase.com/docs/guides/getting-started/mcp", "Query and manage your Supabase projects"),
    _app("huggingface", "Hugging Face", "AI", "https://huggingface.co/mcp?login", "oauth",
         "https://huggingface.co/docs/hub/hf-mcp-server", "Search models, datasets, papers and Spaces"),
    _app("neon", "Neon", "Developer", "https://mcp.neon.tech/mcp", "oauth", "https://neon.com/docs/ai/neon-mcp-server",
         "Run SQL and manage branches in your Neon databases"),
    _app("monday", "monday.com", "Project management", "https://mcp.monday.com/mcp", "oauth",
         "https://developer.monday.com/api-reference/docs/mcp-dynamic-client-registration",
         "Read and update boards and items in monday.com"),
    _app("netlify", "Netlify", "Websites", "https://mcp.netlify.com/mcp", "oauth",
         "https://docs.netlify.com/build/build-with-ai/netlify-mcp-server/", "Deploy and manage your Netlify sites"),
    _app("wix", "Wix", "Websites", "https://mcp.wix.com/mcp", "oauth",
         "https://dev.wix.com/docs/sdk/articles/use-the-wix-mcp/about-the-wix-mcp", "Manage your Wix sites and their content"),
    _app("airtable", "Airtable", "Databases", "https://mcp.airtable.com/mcp", "oauth",
         "https://airtable.com/developers/agents/mcp/getting-started", "Read and update records in your Airtable bases"),
    _app("clickup", "ClickUp", "Project management", "https://mcp.clickup.com/mcp", "oauth",
         "https://developer.clickup.com/docs/connect-an-ai-assistant-to-clickups-mcp-server",
         "Find, create and update ClickUp tasks"),
    _app("todoist", "Todoist", "Tasks", "https://ai.todoist.net/mcp", "oauth",
         "https://www.todoist.com/help/articles/connect-todoist-to-an-ai-assistant", "Add, find and complete your Todoist tasks"),
    _app("granola", "Granola", "Meetings", "https://mcp.granola.ai/mcp", "oauth",
         "https://docs.granola.ai/help-center/sharing/integrations/mcp", "Search your meeting notes and transcripts"),
    _app("jam", "Jam", "Developer", "https://mcp.jam.dev/mcp", "oauth", "https://jam.dev/docs/debug-a-jam/mcp",
         "Read bug reports, console logs and network requests from Jams"),
    _app("exa", "Exa", "Search", "https://mcp.exa.ai/mcp?login", "oauth", "https://exa.ai/docs/reference/exa-mcp",
         "Search the web and fetch pages with Exa"),
    _app("deepwiki", "DeepWiki", "Developer", "https://mcp.deepwiki.com/mcp", "none",
         "https://docs.devin.ai/work-with-devin/deepwiki-mcp", "Ask questions about public GitHub repositories"),
]

# Merope's own connectors and local apps (stdio MCP servers on this PC). Sign-ins are the user's own and live in
# Merope's encrypted store, so they work whichever Claude account runs the job.
#   auth "google": the user's own Google Cloud OAuth client (Desktop app), PKCE in the browser, refresh token kept
#   auth "setup":  a small form (fields), secret fields stored encrypted under "setup:<id>"
# server: "py:<module>" (runs with Merope's Python) or "npx:<package>" (args may use {field} placeholders)
GOOGLE_SETUP = [
    "Open the Google Cloud console (button below) and create a project (any name).",
    "APIs & Services > Library: enable Gmail API, Google Calendar API, Google Drive API, Google Docs API and "
    "Google Sheets API.",
    "OAuth consent screen: External, add your own address as a test user, then Publish app (In production) so "
    "the sign-in doesn't expire after 7 days. Google will warn it's unverified: that's your own app.",
    "Credentials > Create credentials > OAuth client ID > Desktop app. Copy the Client ID and Client secret here.",
]
LOCAL_CATALOG = [
    _app("google", "Gmail & Google", "Email & calendar", "", "google",
         "https://console.cloud.google.com/apis/credentials",
         "Your own Gmail, Google Calendar, Drive, Docs and Sheets: search and read mail, write drafts, see and add "
         "events, find and read files, write docs and fill in sheets", server="py:merope.mcp_google", logo="gmail",
         setup_steps=GOOGLE_SETUP),
    _app("mail", "Email (any provider)", "Email & calendar", "", "setup",
         "https://myaccount.google.com/apppasswords",
         "Any mailbox over IMAP/SMTP with an app password: Gmail, Outlook, iCloud, Yahoo. Search, read, draft, send",
         server="py:merope.mcp_mail", glyph="mail", secret_key="setup:mail",
         fields=[{"key": "email", "label": "Email address", "placeholder": "you@gmail.com"},
                 {"key": "password", "label": "App password", "secret": True,
                  "hint": "Not your normal password: create an app password (Gmail: Google Account > Security > "
                          "App passwords; needs 2-step verification)."},
                 {"key": "imap", "label": "IMAP server (optional)", "placeholder": "found from your address"},
                 {"key": "smtp", "label": "SMTP server (optional)", "placeholder": "found from your address"}]),
    _app("files", "A folder on this PC", "This PC", "", "setup",
         "https://github.com/modelcontextprotocol/servers/tree/main/src/filesystem",
         "Let jobs read and write the files in one folder you choose", glyph="folder",
         server="npx:@modelcontextprotocol/server-filesystem", args=["{folder}"],
         fields=[{"key": "folder", "label": "Folder", "placeholder": "C:\\Users\\you\\Documents", "folder": True}]),
    _app("obsidian", "Obsidian vault", "Notes & docs", "", "setup", "https://obsidian.md",
         "Read, search and write the notes in your Obsidian vault",
         server="npx:@modelcontextprotocol/server-filesystem", args=["{folder}"],
         fields=[{"key": "folder", "label": "Vault folder", "placeholder": "C:\\Users\\you\\Obsidian\\Vault",
                  "folder": True}]),
    _app("memory-graph", "Knowledge graph memory", "This PC", "", "setup",
         "https://github.com/modelcontextprotocol/servers/tree/main/src/memory",
         "A local knowledge graph jobs can remember facts in, across runs", glyph="memory",
         server="npx:@modelcontextprotocol/server-memory", fields=[]),
    _app("fetch", "Web pages to Markdown", "Search", "", "setup",
         "https://github.com/modelcontextprotocol/servers/tree/main/src/fetch",
         "Fetch any web page as clean text for jobs (no account)", glyph="globe",
         server="uvx:mcp-server-fetch", fields=[]),
]

_TILE_COLORS = ["#3B4BB8", "#5A3FA8", "#2C6E8F", "#2F7D6B", "#7A4A9C", "#3D5FA6", "#8A5A2B", "#9A3F6A",
                "#3E7A3A", "#4F4FA0", "#2E6A9E", "#6B4B8F"]


def monogram(name: str) -> str:
    """Up to two letters for the colour tile: "Cloudflare Docs" -> "CD", "Notion" -> "No", "PayPal" -> "PP"."""
    words = [w for w in re.split(r"[\s\-_/&]+", str(name or "").strip()) if w]
    if not words:
        return "?"
    if len(words) >= 2:
        return (words[0][0] + words[1][0]).upper()
    caps = [c for c in words[0] if c.isupper()]
    w = words[0]
    return "".join(caps[:2]) if len(caps) >= 2 else w[0].upper() + (w[1:2].lower() if len(w) > 1 else "")


def tile_color(key: str) -> str:
    h = int(hashlib.sha1(str(key).encode()).hexdigest()[:8], 16)
    return _TILE_COLORS[h % len(_TILE_COLORS)]


_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")
AUTH_KINDS = ("oauth", "token", "none", "google", "setup")
LOCAL_KINDS = ("google", "setup")


def validate_entry(e: dict) -> list[str]:
    """Problems with one catalog entry ([] = fine)."""
    out = []
    need = ("id", "name", "category", "auth", "docs", "description") + (() if e.get("auth") in LOCAL_KINDS else ("url",))
    for k in need:
        if not str(e.get(k) or "").strip():
            out.append(f"{e.get('id', '?')}: missing {k}")
    if e.get("id") and not _ID.match(str(e["id"])):
        out.append(f"{e['id']}: id must be lowercase letters, digits and dashes")
    if e.get("auth") and e["auth"] not in AUTH_KINDS:
        out.append(f"{e.get('id')}: auth must be one of {AUTH_KINDS}")
    for k in ("url", "docs"):
        if e.get(k) and not str(e[k]).startswith("https://"):
            out.append(f"{e.get('id')}: {k} must be https")
    return out


def load_catalog(path: Path | None = CATALOG_PATH) -> list[dict]:
    """DEFAULT_CATALOG, with entries from data/integrations_catalog.json (a list, or {"integrations": [...]})
    replacing same-id ones or added. Invalid file entries are skipped. Each entry gains monogram + color."""
    items = {e["id"]: dict(e) for e in LOCAL_CATALOG + DEFAULT_CATALOG}
    if path is not None and Path(path).exists():
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
            extra = data.get("integrations", []) if isinstance(data, dict) else data
            for e in extra if isinstance(extra, list) else []:
                if isinstance(e, dict) and not validate_entry(e):
                    items[e["id"]] = {**items.get(e["id"], {}), **e}
        except (OSError, ValueError):
            traceback.print_exc()
    brands = load_brands()
    out = []
    for e in items.values():
        e.setdefault("monogram", monogram(e["name"]))
        b = brands.get(e.get("logo") or e["id"])
        if b:   # the app's real logo (Simple Icons, CC0) on its brand colour
            e.setdefault("icon", (BRANDS / f"{e.get('logo') or e['id']}.svg").as_uri())
            e.setdefault("color", b["hex"])
        e.setdefault("icon", "")
        e.setdefault("glyph", "")
        e.setdefault("color", tile_color(e["id"]))
        out.append(e)
    return out


BRANDS = Path(__file__).resolve().parent / "assets" / "brands"


def load_brands() -> dict:
    """{id: {"slug", "title", "hex"}} for the logos in merope/assets/brands (tools/fetch_brand_icons.py)."""
    try:
        data = json.loads((BRANDS / "brands.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {k: v for k, v in data.items() if isinstance(v, dict) and (BRANDS / f"{k}.svg").exists()}


def python_exe() -> str:
    """Merope's own Python (console, so stdio works) for py: connectors."""
    import sys
    for cand in (ROOT / ".venv" / "Scripts" / "python.exe", Path(sys.executable).with_name("python.exe")):
        if cand.exists():
            return str(cand)
    return sys.executable


def local_entry(item: dict, values: dict) -> dict:
    """The jobs.connections entry (stdio) for a local catalog app, its {field} placeholders filled from values."""
    server = item.get("server", "")
    kind, _, target = server.partition(":")
    args = [str(a).format(**{k: v for k, v in values.items()}) for a in item.get("args") or []]
    if kind == "py":
        return {"type": "stdio", "command": python_exe(), "args": ["-m", target, *args],
                "env": {"PYTHONPATH": str(ROOT), "PYTHONIOENCODING": "utf-8"}}
    if kind == "uvx":
        return {"type": "stdio", "command": "uvx", "args": [target, *args], "env": {}}
    return {"type": "stdio", "command": "cmd", "args": ["/c", "npx", "-y", target, *args], "env": {}}


def search_score(e: dict, q: str) -> int:
    """0 = no match. Name prefix > word prefix > substring anywhere > letters in order in the name."""
    q = (q or "").strip().lower()
    if not q:
        return 1
    name = e.get("name", "").lower()
    hay = " ".join(str(e.get(k, "")) for k in ("name", "category", "description", "id")).lower()
    if name.startswith(q):
        return 100
    if any(w.startswith(q) for w in re.split(r"\W+", hay)):
        return 60
    if q in hay:
        return 40
    it = iter(name)
    return 10 if all(c in it for c in q.replace(" ", "")) else 0


# --------------------------------------------------------------------------------------------- errors
class OAuthError(Exception):
    """kind: one of HeyClicky's McpOAuthFailure names (findings/3 §4.2) plus Cancelled / RefreshFailed."""
    KINDS = ("ServerDoesNotRequireOAuth", "ServerUnreachable", "DiscoveryFailed", "CallbackPortUnavailable",
             "AuthorizationDenied", "StateMismatch", "RegistrationFailed", "TokenExchangeFailed", "TimedOut",
             "Cancelled", "RefreshFailed")

    def __init__(self, kind: str, message: str):
        super().__init__(message)
        self.kind = kind
        self.message = message


# --------------------------------------------------------------------------------------------- HTTP
class Response:
    def __init__(self, status: int, headers: dict, body: bytes):
        self.status = status
        self.headers = {str(k).lower(): v for k, v in (headers or {}).items()}
        self.body = body or b""

    def json(self):
        try:
            return json.loads(self.body.decode("utf-8") or "null")
        except ValueError:
            return None

    @property
    def text(self) -> str:
        return self.body.decode("utf-8", "replace")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


_opener = urllib.request.build_opener(_NoRedirect)


def http_request(method: str, url: str, data=None, headers=None, timeout=HTTP_TIMEOUT_S) -> Response:
    """Plain urllib. data: dict (form-encoded), bytes, or None. Never raises for HTTP status codes."""
    h = {"User-Agent": USER_AGENT, **(headers or {})}
    if isinstance(data, dict):
        data = urllib.parse.urlencode(data).encode()
        h.setdefault("Content-Type", "application/x-www-form-urlencoded")
    req = urllib.request.Request(url, data=data, headers=h, method=method)
    try:
        with _opener.open(req, timeout=timeout) as r:
            return Response(r.status, dict(r.headers.items()), r.read())
    except urllib.error.HTTPError as e:
        return Response(e.code, dict(e.headers.items()) if e.headers else {}, e.read() if e.fp else b"")


def post_json(http, url, obj, headers=None) -> Response:
    return http("POST", url, json.dumps(obj).encode(), {"Content-Type": "application/json",
                                                        "Accept": "application/json", **(headers or {})})


# --------------------------------------------------------------------------------------------- discovery
_PARAM = re.compile(r'([A-Za-z_][A-Za-z0-9_-]*)\s*=\s*(?:"((?:[^"\\]|\\.)*)"|([^\s,]+))')


def parse_www_authenticate(value: str) -> dict:
    """'Bearer realm="x", resource_metadata="https://…", scope="a b"' -> {"scheme": "bearer", "realm": …, …}."""
    value = (value or "").strip()
    if not value:
        return {}
    m = re.match(r"([A-Za-z][A-Za-z0-9_-]*)\s*(.*)$", value, re.S)
    out = {"scheme": m.group(1).lower() if m else ""}
    for k, quoted, bare in _PARAM.findall(m.group(2) if m else value):
        out[k.lower()] = (quoted.replace('\\"', '"') if quoted or not bare else bare)
    return out


def _origin(url: str) -> str:
    p = urllib.parse.urlsplit(url)
    return f"{p.scheme}://{p.netloc}"


def _path(url: str) -> str:
    return urllib.parse.urlsplit(url).path.rstrip("/")


def protected_resource_urls(mcp_url: str) -> list[str]:
    """RFC 9728 §3.1: path-inserted well-known first, then the origin's root."""
    path = _path(mcp_url)
    base = _origin(mcp_url) + "/.well-known/oauth-protected-resource"
    return [base + path, base] if path else [base]


def auth_server_metadata_urls(issuer: str) -> list[str]:
    """RFC 8414 §3.1 and OIDC discovery, in the order the MCP spec gives."""
    o, path = _origin(issuer), _path(issuer)
    if path:
        return [f"{o}/.well-known/oauth-authorization-server{path}", f"{o}/.well-known/openid-configuration{path}",
                f"{o}{path}/.well-known/openid-configuration"]
    return [f"{o}/.well-known/oauth-authorization-server", f"{o}/.well-known/openid-configuration"]


def probe(mcp_url: str, http=http_request, token: str = "") -> dict:
    """POST an initialize. Returns {"status", "needs_auth", "challenge": parsed WWW-Authenticate}."""
    body = {"jsonrpc": "2.0", "id": 1, "method": "initialize",
            "params": {"protocolVersion": PROTOCOL_VERSION, "capabilities": {},
                       "clientInfo": {"name": CLIENT_NAME, "version": "0.9"}}}
    headers = {"Accept": "application/json, text/event-stream", "MCP-Protocol-Version": PROTOCOL_VERSION}
    if token:
        headers["Authorization"] = "Bearer " + token
    try:
        r = post_json(http, mcp_url, body, headers)
    except Exception as e:  # noqa: BLE001
        raise OAuthError("ServerUnreachable", f"Couldn't reach {urllib.parse.urlsplit(mcp_url).netloc} ({e}).")
    ch = parse_www_authenticate(r.headers.get("www-authenticate", ""))
    return {"status": r.status, "needs_auth": r.status in (401, 403) or bool(ch), "challenge": ch}


def _get_json(http, url):
    try:
        r = http("GET", url, None, {"Accept": "application/json", "MCP-Protocol-Version": PROTOCOL_VERSION})
    except Exception:  # noqa: BLE001
        return None
    if r.status != 200:
        return None
    j = r.json()
    return j if isinstance(j, dict) else None


def discover(mcp_url: str, http=http_request, challenge: dict | None = None) -> dict:
    """-> {"resource", "issuer", "authorization_endpoint", "token_endpoint", "registration_endpoint", "scope",
    "scopes_supported", "token_auth_methods", "code_challenge_methods"}. Raises OAuthError("DiscoveryFailed")."""
    challenge = challenge or {}
    prm, prm_urls = None, ([challenge["resource_metadata"]] if challenge.get("resource_metadata") else [])
    for u in prm_urls + protected_resource_urls(mcp_url):
        prm = _get_json(http, u)
        if prm and prm.get("authorization_servers"):
            break
        prm = None
    if prm:
        issuer = str(prm["authorization_servers"][0])
        resource = str(prm.get("resource") or mcp_url)
    else:  # 2025-03-26 servers: the MCP server's origin is the authorization server
        issuer, resource = _origin(mcp_url), mcp_url
    meta = None
    for u in auth_server_metadata_urls(issuer):
        meta = _get_json(http, u)
        if meta and meta.get("authorization_endpoint") and meta.get("token_endpoint"):
            break
        meta = None
    if meta is None:
        if prm:
            raise OAuthError("DiscoveryFailed", f"{urllib.parse.urlsplit(issuer).netloc} doesn't publish its sign-in "
                                                "details (authorization server metadata).")
        o = _origin(mcp_url)  # last resort from the 2025-03-26 spec: default endpoint paths
        if not _get_json(http, o + "/.well-known/oauth-authorization-server"):
            meta = {"authorization_endpoint": o + "/authorize", "token_endpoint": o + "/token",
                    "registration_endpoint": o + "/register", "_guessed": True}
    methods = meta.get("code_challenge_methods_supported")
    if methods and "S256" not in methods:
        raise OAuthError("DiscoveryFailed", "The service doesn't support PKCE S256 sign-in.")
    scope = challenge.get("scope") or " ".join((prm or {}).get("scopes_supported") or [])
    return {"resource": resource, "issuer": meta.get("issuer", issuer),
            "authorization_endpoint": meta["authorization_endpoint"], "token_endpoint": meta["token_endpoint"],
            "registration_endpoint": meta.get("registration_endpoint", ""), "scope": scope,
            "scopes_supported": meta.get("scopes_supported") or [],
            "token_auth_methods": meta.get("token_endpoint_auth_methods_supported") or [],
            "code_challenge_methods": methods or [], "guessed": bool(meta.get("_guessed"))}


def register_client(disc: dict, redirect_uri: str, http=http_request) -> dict:
    """RFC 7591 dynamic client registration -> {"client_id", "client_secret"?, "auth_method"}."""
    if not disc.get("registration_endpoint"):
        raise OAuthError("RegistrationFailed", "This service doesn't let new apps register on their own, so Merope "
                                               "can't sign in to it directly. Add it as a custom connector with a token.")
    methods = disc.get("token_auth_methods") or []
    method = "none" if not methods or "none" in methods else methods[0]
    body = {"client_name": CLIENT_NAME, "redirect_uris": [redirect_uri], "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"], "token_endpoint_auth_method": method, "application_type": "native"}
    if disc.get("scope"):
        body["scope"] = disc["scope"]
    try:
        r = post_json(http, disc["registration_endpoint"], body)
    except Exception as e:  # noqa: BLE001
        raise OAuthError("RegistrationFailed", f"Couldn't register Merope with the service ({e}).")
    j = r.json() if r.status in (200, 201) else None
    if not isinstance(j, dict) or not j.get("client_id"):
        raise OAuthError("RegistrationFailed", f"The service refused to register Merope ({_err_text(r)}).")
    return {"client_id": j["client_id"], "client_secret": j.get("client_secret", ""),
            "auth_method": j.get("token_endpoint_auth_method", method)}


def _err_text(r: Response) -> str:
    j = r.json()
    if isinstance(j, dict) and (j.get("error_description") or j.get("error")):
        return str(j.get("error_description") or j.get("error"))[:160]
    return f"HTTP {r.status}"


# --------------------------------------------------------------------------------------------- PKCE / authorize
def make_pkce() -> tuple[str, str]:
    """(verifier, S256 challenge). Verifier: 64 chars from the RFC 7636 unreserved set."""
    verifier = _rand.token_urlsafe(48)[:64]
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=").decode()
    return verifier, challenge


def make_state() -> str:
    return _rand.token_urlsafe(24)


def authorize_url(disc: dict, client_id: str, redirect_uri: str, challenge: str, state: str) -> str:
    q = {"response_type": "code", "client_id": client_id, "redirect_uri": redirect_uri, "state": state,
         "code_challenge": challenge, "code_challenge_method": "S256", "resource": disc["resource"]}
    if disc.get("scope"):
        q["scope"] = disc["scope"]
    sep = "&" if "?" in disc["authorization_endpoint"] else "?"
    return disc["authorization_endpoint"] + sep + urllib.parse.urlencode(q)


def _client_auth(client: dict, form: dict) -> tuple[dict, dict]:
    headers = {"Accept": "application/json"}
    form = {**form, "client_id": client["client_id"]}
    if client.get("client_secret"):
        if client.get("auth_method") == "client_secret_basic":
            raw = f"{urllib.parse.quote(client['client_id'], safe='')}:{urllib.parse.quote(client['client_secret'], safe='')}"
            headers["Authorization"] = "Basic " + base64.b64encode(raw.encode()).decode()
            form.pop("client_id")
        else:
            form["client_secret"] = client["client_secret"]
    return form, headers


def _token_request(http, endpoint, client, form, kind) -> dict:
    form, headers = _client_auth(client, form)
    try:
        r = http("POST", endpoint, form, headers)
    except Exception as e:  # noqa: BLE001
        raise OAuthError(kind, f"Couldn't reach the sign-in server ({e}).")
    j = r.json()
    if r.status != 200 or not isinstance(j, dict) or not j.get("access_token"):
        raise OAuthError(kind, f"The service didn't hand out a token ({_err_text(r)}).")
    return j


def exchange_code(disc, client, code, verifier, redirect_uri, http=http_request, now=time.time) -> dict:
    j = _token_request(http, disc["token_endpoint"], client,
                       {"grant_type": "authorization_code", "code": code, "redirect_uri": redirect_uri,
                        "code_verifier": verifier, "resource": disc["resource"]}, "TokenExchangeFailed")
    return token_record(j, disc, client, now())


def refresh_tokens(rec: dict, http=http_request, now=time.time) -> dict:
    """rec: the stored "mcp-oauth:<id>" record (+ "access_token"). Returns the updated record."""
    if not rec.get("refresh_token"):
        raise OAuthError("RefreshFailed", "The sign-in expired and can't be renewed. Sign in again.")
    client = {"client_id": rec.get("client_id", ""), "client_secret": rec.get("client_secret", ""),
              "auth_method": rec.get("auth_method", "none")}
    j = _token_request(http, rec["token_endpoint"], client,
                       {"grant_type": "refresh_token", "refresh_token": rec["refresh_token"],
                        "resource": rec.get("resource", "")}, "RefreshFailed")
    out = token_record(j, rec, client, now())
    if not out.get("refresh_token"):
        out["refresh_token"] = rec["refresh_token"]  # servers that don't rotate keep the old one valid
    out["account"] = out.get("account") or rec.get("account", "")
    out["connected_at"] = rec.get("connected_at", out["connected_at"])
    return out


def _jwt_claims(token: str) -> dict:
    try:
        part = token.split(".")[1]
        return json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))
    except Exception:  # noqa: BLE001
        return {}


def account_label(j: dict) -> str:
    """A human label from a token response, if the service gives one (OIDC id_token, Notion workspace_name…)."""
    claims = _jwt_claims(j.get("id_token", "")) if j.get("id_token") else {}
    for v in (claims.get("email"), claims.get("name"), claims.get("preferred_username"), j.get("workspace_name"),
              j.get("email"), (j.get("user") or {}).get("name") if isinstance(j.get("user"), dict) else None,
              (j.get("team") or {}).get("name") if isinstance(j.get("team"), dict) else None):
        if v:
            return str(v)[:80]
    return ""


def token_record(j: dict, disc: dict, client: dict, t: float) -> dict:
    exp = j.get("expires_in")
    try:
        expires_at = t + float(exp) if exp not in (None, "") else 0
    except (TypeError, ValueError):
        expires_at = 0
    return {"access_token": j["access_token"], "refresh_token": j.get("refresh_token", ""),
            "expires_at": expires_at, "token_endpoint": disc["token_endpoint"], "resource": disc.get("resource", ""),
            "client_id": client.get("client_id", ""), "client_secret": client.get("client_secret", ""),
            "auth_method": client.get("auth_method", "none"), "scope": j.get("scope", disc.get("scope", "")),
            "account": account_label(j), "connected_at": t}


# --------------------------------------------------------------------------------------------- callback
PAGE_CSS = """
body{margin:0;min-height:100vh;display:flex;align-items:center;justify-content:center;background:#09090B;
color:#F4F8FF;font-family:"Segoe UI Variable Text","Segoe UI",system-ui,sans-serif;overflow:hidden}
.sky{position:fixed;inset:0;background:radial-gradient(ellipse at 50% 38%,rgba(139,108,255,.20),transparent 55%),
radial-gradient(ellipse at 50% 42%,rgba(82,214,255,.10),transparent 40%);}
.dot{position:fixed;width:2px;height:2px;border-radius:1px;background:#C9D6F5;opacity:.5}
.card{position:relative;text-align:center;padding:44px 52px;border-radius:16px;background:#111113;
border:1px solid rgba(157,184,255,.22);box-shadow:0 20px 60px rgba(0,0,0,.45);max-width:420px}
h1{font-size:22px;font-weight:600;margin:18px 0 8px}p{color:#C9D6F5;font-size:14px;line-height:1.5;margin:0}
.err h1{color:#FFC9C9}svg{filter:drop-shadow(0 0 14px rgba(157,184,255,.8))}
"""
STAR_SVG = ('<svg width="56" height="56" viewBox="-50 -50 100 100"><defs><radialGradient id="g"><stop offset="0" '
            'stop-color="#fff"/><stop offset=".45" stop-color="#F4F8FF"/><stop offset="1" stop-color="#9DB8FF"/>'
            '</radialGradient></defs><path fill="url(#g)" d="M0-46C3-14 14-3 46 0 14 3 3 14 0 46-3 14-14 3-46 0-14-3'
            '-3-14 0-46Z"/></svg>')


def callback_page(ok: bool, title: str, text: str) -> bytes:
    dots = "".join(f'<i class="dot" style="left:{(i * 37) % 100}%;top:{(i * 53) % 100}%"></i>' for i in range(24))
    return (f'<!doctype html><html><head><meta charset="utf-8"><title>Merope</title><style>{PAGE_CSS}</style></head>'
            f'<body><div class="sky"></div>{dots}<div class="card{"" if ok else " err"}">{STAR_SVG}'
            f'<h1>{html.escape(title)}</h1><p>{html.escape(text)}</p></div></body></html>').encode()


class CallbackServer:
    """One-shot loopback HTTP server on 127.0.0.1:<random port> for the OAuth redirect.

    wait() -> the authorization code, or raises OAuthError (StateMismatch, AuthorizationDenied, TimedOut, Cancelled).
    A request with the wrong state is answered with an error page and the flow fails (it may be a forged redirect)."""

    def __init__(self, state: str, app_name: str = "the app", host: str = CALLBACK_HOST, port: int = 0):
        self.state = state
        self.app_name = app_name
        self.result = None      # ("code", code) | ("error", OAuthError)
        self.done = threading.Event()
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802
                u = urllib.parse.urlsplit(self.path)
                if u.path != "/callback":
                    self.send_response(404)
                    self.end_headers()
                    return
                q = dict(urllib.parse.parse_qsl(u.query))
                ok, title, text = outer._handle(q)
                body = callback_page(ok, title, text)
                self.send_response(200 if ok else 400)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a):
                pass

        class Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
            daemon_threads = True
            allow_reuse_address = False

        try:
            self.httpd = Server((host, port), Handler)
        except OSError as e:
            raise OAuthError("CallbackPortUnavailable", f"Couldn't open a local port for the sign-in ({e}).")
        self.port = self.httpd.server_address[1]
        self.redirect_uri = f"http://{host}:{self.port}/callback"
        self._thread = threading.Thread(target=self.httpd.serve_forever, kwargs={"poll_interval": 0.2}, daemon=True)
        self._thread.start()

    def _handle(self, q: dict):
        if self.done.is_set():
            return False, "Already handled", "This sign-in has finished. You can close this tab."
        if q.get("state") != self.state:
            self._finish(("error", OAuthError("StateMismatch", "The sign-in reply didn't match the request, so "
                                                               "Merope ignored it. Try again.")))
            return False, "That didn't match", "Merope didn't start this sign-in, so it ignored it. You can close this tab."
        if q.get("error"):
            desc = q.get("error_description") or q["error"]
            kind = "AuthorizationDenied"
            self._finish(("error", OAuthError(kind, f"Sign-in was cancelled or refused ({desc}).")))
            return False, "Not connected", f"{self.app_name} said: {desc}. You can close this tab."
        if not q.get("code"):
            self._finish(("error", OAuthError("AuthorizationDenied", "The sign-in reply had no code.")))
            return False, "Not connected", "The reply had no sign-in code. You can close this tab and try again."
        self._finish(("code", q["code"]))
        return True, "Connected — you can close this tab", f"Merope is finishing the connection to {self.app_name}."

    def _finish(self, result):
        if not self.done.is_set():
            self.result = result
            self.done.set()

    def cancel(self):
        self._finish(("error", OAuthError("Cancelled", "Sign-in cancelled.")))

    def wait(self, timeout=SIGN_IN_TIMEOUT_S) -> str:
        try:
            if not self.done.wait(timeout):
                raise OAuthError("TimedOut", "The browser sign-in took too long. Try again.")
            kind, value = self.result
            if kind == "error":
                raise value
            return value
        finally:
            time.sleep(0.15)  # let the handler finish writing the page before the socket closes
            self.close()

    def close(self):
        try:
            self.httpd.shutdown()
            self.httpd.server_close()
        except Exception:  # noqa: BLE001
            pass


def sign_in(mcp_url: str, app_name: str = "the app", http=http_request, open_url=webbrowser.open,
            on_step=lambda step: None, timeout=SIGN_IN_TIMEOUT_S, server_ref: list | None = None,
            now=time.time) -> dict:
    """The full MCP OAuth 2.1 flow. Returns a token record (see token_record). on_step("discover" | "register" |
    "browser" | "exchange") reports progress. server_ref (a list) receives the CallbackServer so a caller can cancel."""
    on_step("discover")
    p = probe(mcp_url, http)
    if not p["needs_auth"] and p["status"] < 400:
        raise OAuthError("ServerDoesNotRequireOAuth", "This server doesn't ask for a sign-in.")
    disc = discover(mcp_url, http, p["challenge"])
    verifier, challenge = make_pkce()
    state = make_state()
    cb = CallbackServer(state, app_name)
    if server_ref is not None:
        server_ref.append(cb)
    try:
        on_step("register")
        client = register_client(disc, cb.redirect_uri, http)
        on_step("browser")
        if open_url(authorize_url(disc, client["client_id"], cb.redirect_uri, challenge, state)) is False:
            raise OAuthError("Cancelled", "Couldn't open the browser.")
        code = cb.wait(timeout)
    finally:
        cb.close()
    on_step("exchange")
    return exchange_code(disc, client, code, verifier, cb.redirect_uri, http, now)


# --------------------------------------------------------------------------------------------- Google
GOOGLE_AUTH = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN = "https://oauth2.googleapis.com/token"


def google_sign_in(client_id: str, client_secret: str, scopes: list, http=http_request, open_url=webbrowser.open,
                   on_step=lambda s: None, timeout=SIGN_IN_TIMEOUT_S, server_ref: list | None = None,
                   now=time.time) -> dict:
    """Google OAuth for a Desktop-app client: PKCE + loopback redirect, offline access. Returns a token record."""
    verifier, challenge = make_pkce()
    state = make_state()
    cb = CallbackServer(state, "Google")
    if server_ref is not None:
        server_ref.append(cb)
    try:
        q = {"client_id": client_id, "redirect_uri": cb.redirect_uri, "response_type": "code",
             "scope": " ".join(scopes), "code_challenge": challenge, "code_challenge_method": "S256",
             "state": state, "access_type": "offline", "prompt": "consent", "include_granted_scopes": "true"}
        on_step("browser")
        if open_url(GOOGLE_AUTH + "?" + urllib.parse.urlencode(q)) is False:
            raise OAuthError("Cancelled", "Couldn't open the browser.")
        code = cb.wait(timeout)
    finally:
        cb.close()
    on_step("exchange")
    client = {"client_id": client_id, "client_secret": client_secret, "auth_method": "client_secret_post"}
    j = _token_request(http, GOOGLE_TOKEN, client, {"grant_type": "authorization_code", "code": code,
                                                    "redirect_uri": cb.redirect_uri, "code_verifier": verifier},
                       "TokenExchangeFailed")
    if not j.get("refresh_token"):
        raise OAuthError("TokenExchangeFailed", "Google gave no long-lived sign-in. Remove Merope's access in your "
                                                "Google account (Security > Third-party access) and try again.")
    return token_record(j, {"token_endpoint": GOOGLE_TOKEN, "scope": " ".join(scopes)}, client, now())


def google_missing_scopes(meta: dict) -> list:
    """Scopes Merope's Google connector asks for that this sign-in didn't grant (an older sign-in from before
    Docs/Sheets). Empty when the record doesn't list its scopes: then the tools find out from Google."""
    granted = set(str((meta or {}).get("scope") or "").split())
    if not granted:
        return []
    from .mcp_google import SCOPES
    return [s for s in SCOPES if s.startswith("https://") and s not in granted]


# --------------------------------------------------------------------------------------------- MCP test
def _rpc_result(r: Response, want_id) -> dict:
    """A JSON-RPC response from a streamable HTTP reply: plain JSON or an SSE stream (data: lines)."""
    ctype = r.headers.get("content-type", "")
    msgs = []
    if "text/event-stream" in ctype:
        data = []
        for line in r.text.splitlines() + [""]:
            if line.startswith("data:"):
                data.append(line[5:].lstrip())
            elif not line.strip() and data:
                try:
                    msgs.append(json.loads("\n".join(data)))
                except ValueError:
                    pass
                data = []
    else:
        j = r.json()
        msgs = j if isinstance(j, list) else [j]
    for m in msgs:
        if isinstance(m, dict) and m.get("id") == want_id:
            if m.get("error"):
                raise RuntimeError(str(m["error"].get("message") or m["error"])[:160])
            return m.get("result") or {}
    raise RuntimeError("The server sent no answer")


def list_tools(mcp_url: str, token: str = "", http=http_request, headers: dict | None = None) -> list[dict]:
    """initialize -> notifications/initialized -> tools/list (all pages). Raises PermissionError on 401/403."""
    base = {"Accept": "application/json, text/event-stream", "MCP-Protocol-Version": PROTOCOL_VERSION,
            **(headers or {})}
    if token:
        base["Authorization"] = "Bearer " + token

    def call(obj, sid=None):
        h = dict(base)
        if sid:
            h["Mcp-Session-Id"] = sid
        r = post_json(http, mcp_url, obj, h)
        if r.status in (401, 403):
            raise PermissionError(r.status)
        if r.status >= 400:
            raise RuntimeError(f"HTTP {r.status}")
        return r

    r = call({"jsonrpc": "2.0", "id": 1, "method": "initialize",
              "params": {"protocolVersion": PROTOCOL_VERSION, "capabilities": {},
                         "clientInfo": {"name": CLIENT_NAME, "version": "0.9"}}})
    _rpc_result(r, 1)
    sid = r.headers.get("mcp-session-id")
    call({"jsonrpc": "2.0", "method": "notifications/initialized"}, sid)
    tools, cursor, n = [], None, 2
    while True:
        r = call({"jsonrpc": "2.0", "id": n, "method": "tools/list", "params": {"cursor": cursor} if cursor else {}}, sid)
        res = _rpc_result(r, n)
        tools += [t for t in res.get("tools") or [] if isinstance(t, dict)]
        cursor = res.get("nextCursor")
        n += 1
        if not cursor or n > 30:
            break
    if sid:
        try:
            h = dict(base, **{"Mcp-Session-Id": sid})
            http("DELETE", mcp_url, None, h)
        except Exception:  # noqa: BLE001
            pass
    return tools


# --------------------------------------------------------------------------------------------- manager
class SecretsStore:
    """secrets.bin (DPAPI) by default. Tests pass a dict-backed object with get(name) / set(name, value)."""

    def get(self, name: str) -> str:
        from . import secrets
        return secrets.get_key(name) or ""

    def set(self, name: str, value: str):
        from . import secrets
        secrets.set_key(name, value)


class DictSecrets:
    def __init__(self, data=None):
        self.data = dict(data or {})

    def get(self, name):
        return self.data.get(name, "")

    def set(self, name, value):
        if value:
            self.data[name] = value
        else:
            self.data.pop(name, None)


def token_key(iid: str) -> str:
    return f"mcp:{iid}"


def meta_key(iid: str) -> str:
    return f"mcp-oauth:{iid}"


class IntegrationManager:
    """Catalog + connection state over app.cfg["jobs"]["connections"] and the secret store. Thread-safe.

    status(id): "available" | "connecting" | "connected" | "needs_sign_in" | "expired" | "error".
    listeners: fn() called (any thread) after any change."""

    def __init__(self, app, catalog=None, store=None, http=http_request, open_url=webbrowser.open, now=time.time):
        self.app = app
        self.catalog = catalog if catalog is not None else load_catalog()
        self.by_id = {e["id"]: e for e in self.catalog}
        self.store = store or SecretsStore()
        self.http = http
        self.open_url = open_url
        self.now = now
        self.lock = threading.RLock()
        self.listeners = []
        self.live: dict[str, dict] = {}     # id -> {"step", "error", "tools", "tested", "testing", "server"}
        self._stop = threading.Event()
        self._thread = None
        self._cancelled: set[str] = set()

    # ---- config
    @property
    def conns(self) -> list:
        return self.app.cfg.setdefault("jobs", {}).setdefault("connections", [])

    def entry(self, iid):
        return next((c for c in self.conns if c.get("name") == iid and c.get("integration") == iid), None)

    def is_integration(self, name) -> bool:
        return self.entry(name) is not None

    def _save(self):
        try:
            self.app.save_config()
        except Exception:  # noqa: BLE001
            traceback.print_exc()
        mgr = getattr(self.app, "jobs", None) or getattr(self.app, "_jobs_cfg_only", None)
        if mgr is not None and hasattr(mgr, "changed"):
            try:
                mgr.changed()   # the custom-connector list (jobs IntegrationsBackend) refreshes too
            except Exception:  # noqa: BLE001
                traceback.print_exc()

    def _changed(self):
        for fn in list(self.listeners):
            try:
                fn()
            except Exception:  # noqa: BLE001
                traceback.print_exc()

    def _live(self, iid) -> dict:
        return self.live.setdefault(iid, {})

    def meta(self, iid) -> dict:
        raw = self.store.get(meta_key(iid))
        try:
            return json.loads(raw) if raw else {}
        except ValueError:
            return {}

    # ---- status
    def status(self, iid) -> str:
        with self.lock:
            lv = self.live.get(iid, {})
            if lv.get("step"):
                return "connecting"
            e = self.entry(iid)
            if e is None:
                return "available"
            if lv.get("error"):
                return "error"
            item = self.by_id.get(iid, {})
            if item.get("auth") == "none":
                return "connected"
            if item.get("auth") == "setup":
                if item.get("secret_key") and not self.store.get(item["secret_key"]):
                    return "needs_sign_in"
                return "connected"
            if not self.store.get(token_key(iid)):
                return "needs_sign_in"
            m = self.meta(iid)
            if m.get("expires_at") and m["expires_at"] <= self.now() and not m.get("refresh_token"):
                return "expired"
            if item.get("auth") == "google" and google_missing_scopes(m):
                return "needs_more_access"
            return "connected"

    def row(self, iid) -> dict:
        e = self.by_id[iid]
        lv = self.live.get(iid, {})
        m = self.meta(iid) if self.entry(iid) else {}
        return {**{k: e.get(k, "") for k in ("id", "name", "category", "description", "url", "auth", "docs",
                                             "monogram", "color", "token_hint", "token_url", "icon", "glyph")},
                "fields": e.get("fields") or [], "setupSteps": e.get("setup_steps") or [],
                "status": self.status(iid), "step": lv.get("step", ""), "error": lv.get("error", ""),
                "tools": lv.get("tools", -1), "tested": lv.get("tested", 0), "testing": bool(lv.get("testing")),
                "account": m.get("account", ""), "connectedAt": m.get("connected_at", 0) or
                (self.entry(iid) or {}).get("added", 0), "expiresAt": m.get("expires_at", 0)}

    def rows(self) -> list[dict]:
        with self.lock:
            return [self.row(e["id"]) for e in self.catalog]

    # ---- connect
    def _write_local(self, iid, values: dict):
        item = self.by_id[iid]
        self.check_free(iid)
        spec = local_entry(item, values)
        with self.lock:
            e = self.entry(iid)
            if e is None:
                e = {"name": iid, "integration": iid, "added": self.now()}
                self.conns.append(e)
            for k in ("url", "headers", "auth_header", "auth_prefix", "token_env"):
                e.pop(k, None)
            e.update({"enabled": True, "auth": item.get("auth"), "note": item.get("description", ""), **spec})
        self._save()

    def connect_setup(self, iid, values: dict) -> tuple[bool, str]:
        """A local app from its form: secret fields go to the encrypted store, the rest into its command line."""
        item = self.by_id.get(iid)
        if item is None or item.get("auth") != "setup":
            return False, "Unknown app"
        values = {k: str(v or "").strip() for k, v in (values or {}).items()}
        for f in item.get("fields") or []:
            if not f.get("label", "").endswith("(optional)") and not values.get(f["key"]):
                return False, f"Fill in {f['label']}."
            if f.get("folder") and values.get(f["key"]) and not Path(values[f["key"]]).is_dir():
                return False, f"{values[f['key']]} isn't a folder on this PC."
        try:
            if item.get("secret_key"):
                self.store.set(item["secret_key"], json.dumps(values))
                public = {}
            else:
                public = values
            self._write_local(iid, public)
            self.store.set(meta_key(iid), json.dumps({"kind": "setup", "connected_at": self.now(),
                                                      "account": values.get("email") or values.get("folder", "")}))
        except OAuthError as e:
            return False, e.message
        with self.lock:
            self.live[iid] = {}
        self._changed()
        self.test(iid)
        return True, f"{item['name']} is connected."

    def google_client(self) -> dict:
        raw = self.store.get("google:client")
        try:
            return json.loads(raw) if raw else {}
        except ValueError:
            return {}

    def connect_google(self, iid, client_id="", client_secret="", on_done=None) -> tuple[bool, str]:
        """Store the user's own Google client (if given) and run the browser sign-in on a thread."""
        item = self.by_id.get(iid)
        if item is None or item.get("auth") != "google":
            return False, "Unknown app"
        if client_id or client_secret:
            cid, sec = client_id.strip(), client_secret.strip()
            if not cid.endswith(".apps.googleusercontent.com") or not sec:
                return False, "That doesn't look like a Google OAuth client (the ID ends in .apps.googleusercontent.com)."
            self.store.set("google:client", json.dumps({"client_id": cid, "client_secret": sec}))
        cl = self.google_client()
        if not cl.get("client_id"):
            return False, "needs_client"
        with self.lock:
            if self._live(iid).get("step"):
                return False, "Already connecting"
            self.live[iid] = {"step": "browser"}
        self._changed()

        def work():
            from .mcp_google import SCOPES
            ok, msg = False, ""
            try:
                ref = []
                with self.lock:
                    self._live(iid)["server"] = ref
                rec = google_sign_in(cl["client_id"], cl["client_secret"], SCOPES, self.http, self.open_url,
                                     lambda st: self._step(iid, st), server_ref=ref, now=self.now)
                self._store_record(iid, rec)
                self._write_local(iid, {})
                ok, msg = True, f"Google is connected{' as ' + rec['account'] if rec.get('account') else ''}."
            except OAuthError as e:
                msg = e.message
            except Exception as e:  # noqa: BLE001
                traceback.print_exc()
                msg = f"Couldn't connect Google ({e})."
            with self.lock:
                self.live[iid] = {} if ok else {"error": "" if msg == "Sign-in cancelled." else msg}
            self._changed()
            if ok:
                self.test(iid)
            if on_done:
                on_done(ok, msg)
        threading.Thread(target=work, daemon=True).start()
        return True, ""

    def _write_entry(self, iid):
        item = self.by_id[iid]
        with self.lock:
            other = next((c for c in self.conns if c.get("name") == iid and c.get("integration") != iid), None)
            if other is not None:
                raise OAuthError("RegistrationFailed", f"A custom connector named {iid} exists already. Remove it "
                                                       "first in Custom connectors.")
            e = self.entry(iid)
            if e is None:
                e = {"name": iid, "integration": iid, "added": self.now()}
                self.conns.append(e)
            e.update({"enabled": True, "type": "http", "url": item["url"], "auth": item.get("auth", "oauth"),
                      "note": item.get("description", "")})
        self._save()

    def check_free(self, iid):
        if any(c.get("name") == iid and c.get("integration") != iid for c in self.conns):
            raise OAuthError("RegistrationFailed", f"A custom connector named {iid} exists already. Remove it first.")

    def connect(self, iid, on_done=None):
        """OAuth apps: runs the browser sign-in on a thread. 'none' apps connect at once. Token apps need
        connect_token. on_done(ok, message) is called on the worker thread."""
        item = self.by_id.get(iid)
        if item is None:
            return False, "Unknown integration"
        if item.get("auth") == "token":
            return False, "needs_token"
        if item.get("auth") == "setup":
            if not item.get("fields"):   # nothing to ask: connect at once
                return self.connect_setup(iid, {})
            return False, "needs_setup"
        if item.get("auth") == "google":
            return self.connect_google(iid, on_done=on_done)
        with self.lock:
            if self._live(iid).get("step"):
                return False, "Already connecting"
            try:
                self.check_free(iid)
            except OAuthError as e:
                self._live(iid)["error"] = e.message
                self._changed()
                return False, e.message
            self.live[iid] = {"step": "discover"}
        self._changed()
        threading.Thread(target=self._connect_worker, args=(iid, on_done), daemon=True).start()
        return True, ""

    def _step(self, iid, step):
        with self.lock:
            if iid in self._cancelled:
                raise OAuthError("Cancelled", "Sign-in cancelled.")
            self._live(iid)["step"] = step
        self._changed()

    def _connect_worker(self, iid, on_done):
        item = self.by_id[iid]
        ok, msg = False, ""
        try:
            if item.get("auth") == "none":
                self._write_entry(iid)
                ok, msg = True, f"{item['name']} is connected."
            else:
                ref = []
                with self.lock:
                    self._live(iid)["server"] = ref
                rec = sign_in(item["url"], item["name"], self.http, self.open_url, lambda s: self._step(iid, s),
                              server_ref=ref, now=self.now)
                self._store_record(iid, rec)
                self._write_entry(iid)
                ok, msg = True, f"{item['name']} is connected."
        except OAuthError as e:
            msg = e.message
            if e.kind == "ServerDoesNotRequireOAuth":
                try:
                    self._write_entry(iid)
                    ok, msg = True, f"{item['name']} is connected (no sign-in needed)."
                except OAuthError as e2:
                    msg = e2.message
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            msg = f"Couldn't connect {item['name']} ({e})."
        with self.lock:
            cancelled = iid in self._cancelled
            self._cancelled.discard(iid)
            if cancelled and ok:   # finished just as the user cancelled: keep it (they can disconnect)
                cancelled = False
            self.live[iid] = {} if ok or cancelled else {"error": "" if msg == "Sign-in cancelled." else msg}
        self._changed()
        if ok:
            self.test(iid)
        if on_done:
            on_done(ok, msg)

    def cancel(self, iid):
        """Stop a sign-in in progress (the browser tab is left alone; its redirect will find no server)."""
        with self.lock:
            lv = self._live(iid)
            if not lv.get("step"):
                return
            self._cancelled.add(iid)
            for cb in lv.get("server") or []:
                cb.cancel()
            self.live[iid] = {}
        self._changed()

    def _store_record(self, iid, rec: dict):
        with self.lock:
            rec = dict(rec)
            self.store.set(token_key(iid), rec.pop("access_token"))
            self.store.set(meta_key(iid), json.dumps(rec))

    def connect_token(self, iid, token: str) -> tuple[bool, str]:
        item = self.by_id.get(iid)
        tok = (token or "").strip()
        if item is None:
            return False, "Unknown integration"
        if not tok:
            return False, "Paste the key first."
        if re.search(r"\s", tok):
            return False, "That doesn't look like a key (it has spaces in it)."
        try:
            self.check_free(iid)
            self.store.set(token_key(iid), tok)
            self.store.set(meta_key(iid), json.dumps({"kind": "token", "connected_at": self.now(), "account": ""}))
            self._write_entry(iid)
        except OAuthError as e:
            return False, e.message
        except Exception as e:  # noqa: BLE001
            return False, f"Couldn't store the key: {e}"
        with self.lock:
            self.live[iid] = {}
        self._changed()
        self.test(iid)
        return True, f"{item['name']} is connected. The key is stored encrypted."

    def disconnect(self, iid) -> bool:
        with self.lock:
            self.cancel(iid)
            e = self.entry(iid)
            if e is not None:
                self.conns.remove(e)
            self.store.set(token_key(iid), "")
            self.store.set(meta_key(iid), "")
            item = self.by_id.get(iid, {})
            if item.get("secret_key"):
                self.store.set(item["secret_key"], "")
            self.live[iid] = {}
        self._save()
        self._changed()
        return e is not None

    # ---- refresh
    def ensure_fresh(self, iid, margin=REFRESH_MARGIN_S) -> bool:
        """Refresh the token now if it expires within margin seconds. True when the token is usable."""
        with self.lock:
            if self.entry(iid) is None:
                return False
            if self.by_id.get(iid, {}).get("auth") in LOCAL_KINDS:
                return True   # Merope's own connectors renew their sign-in themselves (mcp_google.Creds)
            m = self.meta(iid)
            if not m.get("expires_at") or m["expires_at"] - self.now() > margin:
                return bool(self.store.get(token_key(iid))) or self.by_id.get(iid, {}).get("auth") == "none"
            if not m.get("refresh_token"):
                return False
        try:
            rec = refresh_tokens({**m, "access_token": self.store.get(token_key(iid))}, self.http, self.now)
        except OAuthError as e:
            with self.lock:
                self._live(iid)["error"] = e.message
            self._changed()
            return False
        self._store_record(iid, rec)
        with self.lock:
            self._live(iid).pop("error", None)
        self._changed()
        return True

    def refresh_due(self):
        for c in list(self.conns):
            iid = c.get("integration")
            if iid and iid == c.get("name") and iid in self.by_id and c.get("enabled"):
                try:
                    self.ensure_fresh(iid)
                except Exception:  # noqa: BLE001
                    traceback.print_exc()

    def start(self, period=REFRESH_PERIOD_S):
        if self._thread is not None:
            return

        def loop():
            while not self._stop.wait(period):
                self.refresh_due()
        self._thread = threading.Thread(target=loop, daemon=True, name="integrations-refresh")
        self._thread.start()
        threading.Thread(target=self.refresh_due, daemon=True).start()

    def stop(self):
        self._stop.set()

    # ---- test
    def test(self, iid, wait=False):
        """Background (or wait=True) MCP initialize + tools/list; the tool count lands in row()["tools"]."""
        with self.lock:
            if self._live(iid).get("testing"):
                return
            self._live(iid)["testing"] = True
        self._changed()

        def go():
            item = self.by_id[iid]
            err, n = "", -1
            try:
                if item.get("auth") in LOCAL_KINDS:
                    from .mcp_stdio import list_tools_stdio
                    e = self.entry(iid) or {}
                    n = len(list_tools_stdio(e.get("command", ""), e.get("args") or [], e.get("env") or {}, timeout=90))
                else:
                    if item.get("auth") == "oauth":
                        self.ensure_fresh(iid)
                    n = len(list_tools(item["url"], self.store.get(token_key(iid)), self.http))
            except PermissionError:
                err = ("The key was refused. Paste a new one." if item.get("auth") == "token"
                       else "The service turned the sign-in down. Sign in again.")
            except OAuthError as e:
                err = e.message
            except Exception as e:  # noqa: BLE001
                err = f"Couldn't list its tools ({e})."
            with self.lock:
                lv = self._live(iid)
                lv.update({"testing": False, "tested": self.now(), "tools": n, "error": err})
            self._changed()
        if wait:
            go()
        else:
            threading.Thread(target=go, daemon=True).start()


def install(app, **kw) -> IntegrationManager:
    """app.integrations: one manager per app; starts the token refresh thread. Idempotent."""
    mgr = getattr(app, "integrations", None)
    if mgr is None:
        mgr = IntegrationManager(app, **kw)
        app.integrations = mgr
        mgr.start()
    return mgr


def ensure_fresh(app, name: str) -> bool:
    """Hook for the jobs plugin: call before writing mcp.json so an OAuth token is valid for the run."""
    mgr = getattr(app, "integrations", None)
    return mgr.ensure_fresh(name) if mgr is not None and mgr.is_integration(name) else True
