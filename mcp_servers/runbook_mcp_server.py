"""
MCP Server: Runbook & knowledge base tools.
Exposes search_runbooks, get_runbook_by_id, add_post_mortem
as MCP tools over stdio transport.

Run standalone:  python mcp_servers/runbook_mcp_server.py
"""
import json
import asyncio
from mcp.server.mcpserver import MCPServer
from mcp.server.stdio import stdio_server
from knowledge.runbook_store import search_runbooks_vector, _collection, SEED_RUNBOOKS

mcp = MCPServer("runbook-tools")


def search_runbooks(query: str, top_k: int = 3) -> str:
    """Search indexed runbooks and past post-mortems via vector similarity."""
    results = search_runbooks_vector(query, top_k)
    return json.dumps(results)


def get_runbook_by_id(runbook_id: str) -> str:
    """Retrieve a specific runbook by its ID."""
    results = _collection.get(ids=[runbook_id])
    if not results["ids"]:
        return json.dumps({"error": f"Runbook {runbook_id} not found"})
    return json.dumps({
        "id": results["ids"][0],
        "title": results["metadatas"][0]["title"],
        "content": results["documents"][0],
        "tags": results["metadatas"][0]["tags"],
    })


def list_runbook_categories() -> str:
    """List all available runbook categories and tags."""
    tags = set()
    for r in SEED_RUNBOOKS:
        tags.update(r["tags"].split(","))
    return json.dumps({"categories": sorted(tags), "total_runbooks": len(SEED_RUNBOOKS)})


def add_post_mortem(incident_id: str, title: str, content: str, tags: str = "") -> str:
    """Index a new post-mortem into the knowledge base for future RAG retrieval."""
    doc_id = f"pm-{incident_id}"
    try:
        _collection.add(
            ids=[doc_id],
            documents=[content],
            metadatas=[{"title": title, "tags": f"post-mortem,{tags}"}],
        )
        return json.dumps({"status": "indexed", "id": doc_id})
    except Exception as e:
        return json.dumps({"status": "error", "reason": str(e)})


if __name__ == "__main__":
    asyncio.run(stdio_server(mcp))
