# Integrations: connected apps

Connected apps give my background jobs tools inside your apps (read your Notion pages, open Linear issues…). Each
app is the vendor's own remote MCP server; I sign in with standard MCP OAuth myself, with no hosted backend.

Where: Settings › Connections › Integrations [settings/integrations]
Where: Island › Integrations tab [settings/integrations]

## Connecting an app

1. Open the island's Integrations tab (or the Apps pill on Home) or Settings › Connections › Integrations.
2. Search or scroll AVAILABLE INTEGRATIONS and click **Connect** on a tile.
3. Your browser opens the app's sign-in page. Approve it; a night-sky "Connected — you can close this tab" page
   appears. The tile shows a spinner and the step while this runs (5 minutes at most).
4. The app moves to CONNECTED with the chip **Connected** and your account.

Apps that use an API key instead show a paste-a-key dialog (with a link to where you get the key). Apps with no
sign-in connect at once.

## The catalog

27 apps: Notion, Linear, GitHub (token), Atlassian, Sentry, Stripe, Zapier, Cloudflare, Cloudflare Docs, Intercom,
PayPal, Square, Webflow, Canva, Supabase, Hugging Face, Neon, monday.com, Netlify, Wix, Airtable, ClickUp, Todoist,
Granola, Jam, Exa, DeepWiki. Tiles show a monogram on a colour, not vendor logos. Extra entries can be added in
data\integrations_catalog.json.

Left out on purpose (their sign-in needs a pre-registered client): Asana, HubSpot, Slack, Box, Figma, Vercel, and
servers that only speak SSE. Add those as a custom connector with the server URL and an API token, or through a
hosted catalog.

## Google: Gmail, Calendar, Drive, Docs and Sheets

Where: Settings › Connections › Integrations › Gmail & Google [settings/integrations]

My own Google connector runs on this PC with your own Google Cloud OAuth client (a Desktop app you create once; the
setup card lists the steps: enable the Gmail, Calendar, Drive, Docs and Sheets APIs, publish the consent screen,
paste the client id and secret). Sign-ins stay in secrets.bin. Tools:
- Gmail: search, read, write a draft, send a draft (only when you asked to send), mark read.
- Calendar: upcoming events, add an event. Drive: find and read files (Docs as text, Sheets as CSV).
- Docs: create a doc (markdown becomes real headings, bullet and numbered lists, bold and italic), read a doc,
  append to a doc, replace text. Sheets: read cells, append rows, update cells, create a sheet. A doc or sheet link
  works wherever an id is asked for.

Every Docs or Sheets change shows you exactly what will be written, and your OK works once, for exactly that
content (a changed text needs a new OK; the same change twice in a few minutes asks again).

Connected before Docs and Sheets were added? The row says **Sign in again for Docs & Sheets**: press **Sign in
again**, and tick Docs and Sheets on Google's page. Gmail, Calendar and Drive keep working until you do.

## Status chips and fixes

- **Connected**: working.
- **Needs sign-in**, **Token expired** or **Sign in again for Docs & Sheets**: click to sign in again. I refresh tokens on my own every minute when
  they expire within 5 minutes.
- **Error**: the detail line says what failed (for example DiscoveryFailed, RegistrationFailed, StateMismatch,
  AuthorizationDenied, TokenExchangeFailed, TimedOut, Cancelled, RefreshFailed).
- **Test** counts the tools the server offers (no other calls). **Disconnect** removes the connection and its
  stored tokens.

## Custom connectors

Where: Settings › Connections › Integrations › Add custom connector [settings/integrations]

Any MCP server: a remote one by its URL (with an optional token sent as Authorization: Bearer and extra headers),
or a command on this PC (with an optional token given as API_TOKEN and environment variables). Each has an on/off
switch and Remove. The built-in **browser** connector is Playwright browser control (`npx @playwright/mcp`, needs
Node.js; downloads on first use). A custom connector with the same name as an app blocks connecting that app.

## Where things are stored

- Tokens: encrypted with Windows DPAPI in secrets.bin (`mcp:<id>`, and refresh data under `mcp-oauth:<id>`).
- The connection list: config.json `jobs.connections`.
- For each job run, data\jobs\mcp.json lists the enabled servers with token placeholders; the real token goes only
  into the job's environment.

## Good to know

- Background jobs and routines get every connected app. In a spoken or typed turn I can call a connected tool
  directly too (`use_api`): reads run at once, anything that sends, writes or deletes shows a card first.
- A job keeps the token it started with, so a very long job can lose access when a token expires mid-run.
- Every new tool in an app still follows the permission rules of the job (Claude Code's auto mode by default).
