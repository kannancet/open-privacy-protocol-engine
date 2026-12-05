"""MCP server for the query engine: tools agents call before sharing data."""
from typing import Any, Optional

from .engine import Engine

CHECK_DOC = ("Call this BEFORE sending, sharing, uploading or pasting data outside its system (to a cloud model, "
             "a partner, a public place or another internal system). Give the exact content (text, a record or a "
             "list of records) and where it is going: internal, partner, external_ai or public, or the id of a "
             "service listed by list_destinations together with the mode it will be reached through. Call it again "
             "on an answer or a tool call before that goes anywhere else (stage: output or tool_call). Returns a verdict "
             "(allow, generalize, pseudonymize, redact, review, block), what in the content is private or "
             "confidential and why, safe_content to send instead, and a decision. If the verdict is block or "
             "review, do not send. If decision.obligations is not empty, fulfil every obligation or do not send; "
             "set obligations_supported only if the caller really does that.")


def build(engine: Engine, name="opp"):
    try:                                   # MCP Python SDK 2.x
        from mcp.server.mcpserver import MCPServer as Server
    except ImportError:                    # 1.x
        from mcp.server.fastmcp import FastMCP as Server
    mcp = Server(name, instructions="Privacy guard for this organization's data. " + CHECK_DOC)

    @mcp.tool(description=CHECK_DOC)
    def check(content: Any, destination: str = "external_ai", dataset: Optional[str] = None, mode: Optional[str] = None,
              purpose: Optional[str] = None, stage: str = "input", obligations_supported: bool = False) -> dict:
        return engine.check(content, destination, dataset, mode=mode, purpose=purpose, stage=stage,
                            obligations_supported=obligations_supported)

    @mcp.tool(description="The services this organization has registered behind the destination categories, with "
                          "the modes each one offers (plaintext, tee, fhe, mpc, local) and how far each claim is backed.")
    def list_destinations() -> list:
        if not engine.registry:
            return []
        return [{"id": d["id"], "label": d.get("label", ""), "category": d["category"],
                 "modes": [{"id": m["id"], "mechanism": m["mechanism"], "assurance": m["assurance"]} for m in d["modes"]]}
                for d in engine.registry.items.values()]

    @mcp.tool(description="What the organization's privacy model says about a field, table, identifier, term, "
                          "class or concept, and what may be done with it for each destination.")
    def explain(query: str) -> dict:
        return engine.explain(query)

    @mcp.tool(description="The classes of private and confidential data this organization tracks, with their "
                          "sensitivity and default handling. Optional group: personal, special, credential, "
                          "confidential, organization.")
    def list_classes(group: Optional[str] = None) -> list:
        return engine.classes(group)

    @mcp.tool(description="Start here. The kinds of private and confidential data this organization holds, highest "
                          "risk first. For each: how sensitive it is, how it is handled, what may be done with it for "
                          "each destination (internal, partner, external_ai, public), a risk score, where it was "
                          "found, and the laws and clauses that cover it. Also the organization's industry and the "
                          "frameworks that apply. Holds no data values and no table or field names.")
    def overview() -> dict:
        out = engine.overview()
        for t in out["data_types"]:
            t["found_in"].pop("sources", None)
        return out

    return mcp
