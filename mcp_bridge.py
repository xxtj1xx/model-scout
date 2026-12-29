"""Local Model Context Protocol (MCP) JSON-RPC 2.0 server for stdio and HTTP /v1/mcp."""

import json
import sys
from pathlib import Path

import catalog
import conversation
import inventory
import knowledge
import memory_vault
import routing
import telemetry
import vitals

PROTOCOL = "2024-11-05"

TOOLS = [
    {
        "name": "scout_status",
        "description": "Read local hardware vitals (temperatures, free RAM/VRAM, thermal mode) and ready models.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "scout_knowledge_search",
        "description": "Search a local SQLite Knowledge Collection using hybrid BM25 + vector search.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "collection": {"type": "string", "description": "Collection ID"},
                "query": {"type": "string"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 10},
            },
            "required": ["collection", "query"],
        },
    },
    {
        "name": "scout_graph_search",
        "description": "Hybrid Knowledge Collection search with 1-hop code-symbol/entity graph expansion.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "collection": {"type": "string", "description": "Collection ID"},
                "query": {"type": "string"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 10},
                "hops": {"type": "integer", "enum": [1, 2]},
            },
            "required": ["collection", "query"],
        },
    },
    {
        "name": "scout_memory_recall",
        "description": "Recall relevant notes from the user's local Memory Vault.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 10},
            },
            "required": ["query"],
        },
    },
    {
        "name": "scout_memory_remember",
        "description": "Save a concise note in the user's Memory Vault (only when Memory Vault is enabled).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "topic": {"type": "string"},
                "fact": {"type": "string"},
                "tags": {"type": "string"},
            },
            "required": ["topic", "fact"],
        },
    },
    {
        "name": "scout_ask_local",
        "description": "Send a text prompt to a local Model Scout model on CPU, GPU or Intel NPU.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "prompt": {"type": "string"},
                "device": {"type": "string", "enum": ["Auto", "CPU", "GPU", "NPU"]},
                "max_tokens": {"type": "integer", "minimum": 16, "maximum": 2048},
            },
            "required": ["prompt"],
        },
    },
]

RESOURCES = [
    {"uri": "scout://status/hardware", "name": "Hardware Vitals", "mimeType": "application/json"},
    {"uri": "scout://knowledge/collections", "name": "Knowledge Collections", "mimeType": "application/json"},
    {"uri": "scout://models/library", "name": "Local Model Library", "mimeType": "application/json"},
]


def _version():
    data = inventory.small_json(catalog.ROOT / "manifest.json", {})
    return str(data.get("version", "8.0.0"))


def client_config():
    script = str((Path(__file__).resolve()).with_name("mcp_bridge.py"))
    return dict(
        mcpServers={
            "model-scout": {
                "command": "python3",
                "args": ["-B", script],
            }
        }
    )


def _call_tool(name, args):
    try:
        if name == "scout_status":
            hw = telemetry.overview()
            models = [
                dict(key=m.key, title=m.title, kind=m.kind, format=m.fmt, complete=m.complete)
                for m in inventory.discover().values()
            ]
            payload = dict(mode=hw.get("mode"), sensors=hw.get("sensors"), gpuFree=hw.get("gpuFree"), models=models)
            return dict(content=[{"type": "text", "text": json.dumps(payload)}], isError=False)
        if name == "scout_knowledge_search":
            hits = knowledge.search(str(args.get("collection", "")), str(args.get("query", "")), int(args.get("limit", 5)))
            return dict(content=[{"type": "text", "text": json.dumps(hits)}], isError=False)
        if name == "scout_graph_search":
            import graph_rag

            hits = graph_rag.graph_search(
                str(args.get("collection", "")),
                str(args.get("query", "")),
                int(args.get("limit", 5)),
                hops=int(args.get("hops", 1)),
            )
            return dict(content=[{"type": "text", "text": json.dumps(hits)}], isError=False)
        if name == "scout_memory_recall":
            hits = memory_vault.recall(str(args.get("query", "")), int(args.get("limit", 3)))
            return dict(content=[{"type": "text", "text": json.dumps(hits)}], isError=False)
        if name == "scout_memory_remember":
            if not vitals.preferences()["memoryEnabled"]:
                return dict(
                    content=[{"type": "text", "text": "Memory Vault is disabled. Enable it in Model Scout Studio -> Memory."}],
                    isError=True,
                )
            saved = memory_vault.remember(args.get("topic", ""), args.get("fact", ""), args.get("tags", ""))
            return dict(content=[{"type": "text", "text": json.dumps(saved)}], isError=False)
        if name == "scout_ask_local":
            res = conversation.reply(
                dict(
                    messages=[dict(role="user", content=str(args.get("prompt", "")))],
                    useMemory=False,
                    device=str(args.get("device", "Auto")),
                    limit=int(args.get("max_tokens", 512)),
                ),
                lambda _: None,
                None,
            )
            return dict(content=[{"type": "text", "text": res["text"]}], isError=False)
        return dict(content=[{"type": "text", "text": f"Unknown tool: {name}"}], isError=True)
    except (ValueError, OSError, KeyError, TypeError) as exc:
        return dict(content=[{"type": "text", "text": str(exc)[:200]}], isError=True)


def _read_resource(uri):
    if uri == "scout://status/hardware":
        payload = telemetry.overview()
    elif uri == "scout://knowledge/collections":
        payload = knowledge.listing()
    elif uri == "scout://models/library":
        payload = [m.public() for m in inventory.discover().values()]
    else:
        raise ValueError(f"Unknown resource: {uri}")
    return dict(contents=[{"uri": uri, "mimeType": "application/json", "text": json.dumps(payload)}])


def handle_rpc(msg):
    """Handle one JSON-RPC 2.0 MCP message. Returns None for notifications without an id."""
    if not isinstance(msg, dict):
        return dict(jsonrpc="2.0", id=None, error=dict(code=-32600, message="Invalid request"))
    method = msg.get("method", "")
    params = msg.get("params") or {}
    req_id = msg.get("id")
    if not isinstance(method, str) or not isinstance(params, dict) or not isinstance(params.get("arguments", {}), dict):
        return dict(jsonrpc="2.0", id=req_id, error=dict(code=-32600, message="Invalid request"))
    if method.startswith("notifications/") or ("id" not in msg):
        return None
    try:
        if method == "ping":
            result = {}
        elif method == "initialize":
            result = dict(
                protocolVersion=PROTOCOL,
                capabilities=dict(tools={}, resources={}),
                serverInfo=dict(name="model-scout", version=_version()),
            )
        elif method == "tools/list":
            result = dict(tools=TOOLS)
        elif method == "tools/call":
            result = _call_tool(str(params.get("name", "")), params.get("arguments") or {})
        elif method == "resources/list":
            result = dict(resources=RESOURCES)
        elif method == "resources/read":
            result = _read_resource(str(params.get("uri", "")))
        else:
            return dict(jsonrpc="2.0", id=req_id, error=dict(code=-32601, message=f"Unknown method: {method}"))
        return dict(jsonrpc="2.0", id=req_id, result=result)
    except ValueError as exc:
        return dict(jsonrpc="2.0", id=req_id, error=dict(code=-32602, message=str(exc)[:200]))


def serve_stdio():
    for line in sys.stdin:
        raw = line.strip()
        if not raw:
            continue
        try:
            msg = json.loads(raw)
        except ValueError:
            resp = dict(jsonrpc="2.0", id=None, error=dict(code=-32700, message="Parse error"))
        else:
            resp = handle_rpc(msg)
        if resp is not None:
            print(json.dumps(resp, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    serve_stdio()
