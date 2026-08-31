"""Plugin template for CoreforgedMCP.

This file works both as a standalone MCP server and as a docked plugin.

Standalone:  python server.py
Docked:      Place this directory in ~/.coreforged/plugins/ and restart Claude Code.
"""

from mcp.server.fastmcp import FastMCP

mcp = FastMCP(
    "my-plugin",
    instructions="Describe what this plugin does for the AI agent.",
)


@mcp.tool()
def my_tool(query: str) -> str:
    """Describe what this tool does.

    Args:
        query: What to look up or process.
    """
    return f"Result for: {query}"


if __name__ == "__main__":
    mcp.run()
