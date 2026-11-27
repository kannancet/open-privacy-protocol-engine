"""MCP server for the query engine: tools agents call before sharing data."""
from typing import Any, Optional

from .engine import Engine

CHECK_DOC = ("Call this BEFORE sending, sharing, uploading or pasting data outside its system (to a cloud model, "
             "a partner, a public place or another internal system). Give the exact content (text, a record or a "
             "list of records) and where it is going: internal, partner, external_ai or public. Returns a verdict "
             "(allow, generalize, pseudonymize, redact, review, block), what in the content is private or "
             "confidential and why, and safe_content to send instead. If the verdict is block or review, do not send.")


def build(engine: Engine, name="privet"):
    try:                                   # MCP Python SDK 2.x
        from mcp.server.mcpserver import MCPServer as Server
    except ImportError:                    # 1.x
        from mcp.server.fastmcp import FastMCP as Server
    mcp = Server(name, instructions="Privacy guard for this organization's data. " + CHECK_DOC)

    @mcp.tool(description=CHECK_DOC)
    def check(content: Any, destination: str = "external_ai", dataset: Optional[str] = None) -> dict:
        return engine.check(content, destination, dataset)

    @mcp.tool(description="What the organization's privacy model says about a field, table, identifier, term, "
                          "class or concept, and what may be done with it for each destination.")
    def explain(query: str) -> dict:
        return engine.explain(query)

    @mcp.tool(description="The classes of private and confidential data this organization tracks, with their "
                          "sensitivity and default handling. Optional group: personal, special, credential, "
                          "confidential, organization.")
    def list_classes(group: Optional[str] = None) -> list:
        return engine.classes(group)

    return mcp
