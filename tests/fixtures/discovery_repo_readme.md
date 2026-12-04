# Telegram MCP

## Install

Run it directly:

```bash
uvx telegram-mcp --session-dir ~/.tg
```

Or with Docker:

```bash
docker run -i --rm -e TG_API_ID -e TG_API_HASH ghcr.io/chigwell/telegram-mcp:latest
```

Claude Desktop config:

```json
{"mcpServers": {"telegram": {"command": "cmd", "args": ["/c", "npx", "-y", "telegram-mcp-node"]}}}
```

Do not use `npx <your-package>` literally.
