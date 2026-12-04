"""A tiny stdio MCP server (official SDK MCPServer) for the AutoLoader test."""
from mcp.server.mcpserver import MCPServer

server = MCPServer(name="echo-test", version="0.1")


@server.tool()
def echo(text: str) -> str:
    """Echo the text back."""
    return f"echo: {text}"


@server.tool()
def add(a: int, b: int) -> int:
    """Add two numbers."""
    return a + b


if __name__ == "__main__":
    server.run("stdio")
