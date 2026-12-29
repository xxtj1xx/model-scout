"""Zero-trust scoped local API capability broker with hashed tokens, rate limits & workspace confinement."""

import hashlib
import hmac
import re
import secrets
import threading
import time
from pathlib import Path

import catalog
import inventory
import jobs

TOKEN_PREFIX = "ms_cap_"
TID = re.compile(r"^[a-f0-9]{12}$")
VALID_SCOPES = (
    "project_status",
    "models",
    "chat",
    "tools",
    "embeddings",
    "knowledge",
    "mcp",
    "memory_write",
    "workspace",
    "council",
    "swarm",
    "fleet",
)
ROUTE_SCOPES = {
    ("GET","/v1/projects/status"): "project_status",
    ("GET", "/v1/models"): "models",
    ("GET", "/v1/fleet/status"): "fleet",
    ("GET", "/v1/fleet/blob"): "fleet",
    ("POST", "/v1/fleet/prewarm"): "fleet",
    ("POST", "/v1/chat/completions"): "chat",
    ("POST", "/v1/embeddings"): "embeddings",
    ("POST", "/v1/rerank"): "embeddings",
    ("POST", "/v1/collections/search"): "knowledge",
    ("POST", "/v1/mcp"): "mcp",
    ("POST", "/v1/responses"): "tools",
    ("POST", "/v1/council"): "council",
    ("POST", "/v1/swarm"): "swarm",
}
SCOPE_PRESETS = {
    "Embeddings & RAG": ["models", "embeddings", "knowledge"],
    "Chat only": ["models", "chat"],
    "Agent (Read-only)": ["models", "chat", "tools", "knowledge", "mcp", "workspace"],
    "Full Studio": [scope for scope in VALID_SCOPES if scope != "project_status"],
    "Project status": ["project_status"],
}

_LOCK = threading.Lock()
_WINDOWS = {}


def _path():
    p = catalog.state_dir() / "broker.json"
    if p.is_symlink():
        raise ValueError("Unexpected broker registry")
    return p


def _load():
    data = inventory.small_json(_path(), {})
    tokens = data.get("tokens", []) if isinstance(data, dict) else []
    clean = [
        t for t in tokens
        if isinstance(t, dict)
        and TID.fullmatch(str(t.get("id", "")))
        and isinstance(t.get("tokenHash"), str)
        and len(t["tokenHash"]) == 64
    ]
    return dict(tokens=clean[:32])


def _save(state):
    catalog.save(_path(), state)


def _hash(raw_token):
    return hashlib.sha256(str(raw_token).encode("utf-8")).hexdigest()


def create_token(name, scopes, rate_per_minute=60, ttl_hours=0, allowed_workspace=""):
    """Issue a scoped capability token; only its SHA-256 hash is persisted on disk."""
    label = str(name or "").strip()[:48]
    if not label or "\0" in label:
        raise ValueError("Enter a client token name")
    if isinstance(scopes, str) and scopes in SCOPE_PRESETS:
        scopes = SCOPE_PRESETS[scopes]
    if not isinstance(scopes, list) or not scopes:
        raise ValueError("Select at least one capability scope")
    clean_scopes = sorted({str(s).strip() for s in scopes if str(s).strip() in VALID_SCOPES})
    if not clean_scopes:
        raise ValueError("Select valid capability scopes")
    rpm = int(rate_per_minute)
    ttl = int(ttl_hours)
    if not 1 <= rpm <= 600:
        raise ValueError("Rate limit must be between 1 and 600 requests/min")
    if not 0 <= ttl <= 8760:
        raise ValueError("Expiration must be 0–8760 hours")
    ws_str = ""
    if allowed_workspace:
        ws_str = str(jobs.validate_workspace(allowed_workspace))
    if "project_status" in clean_scopes and not ws_str:
        raise ValueError("Select a project workspace")
    state = _load()
    if len(state["tokens"]) >= 32:
        raise ValueError("Revoke an unused token before creating another")
    raw_token = TOKEN_PREFIX + secrets.token_hex(24)
    tid = secrets.token_hex(6)
    now = int(time.time())
    grant = dict(
        id=tid,
        name=label,
        prefix=raw_token[:13],
        tokenHash=_hash(raw_token),
        scopes=clean_scopes,
        ratePerMinute=rpm,
        expiresAt=(now + ttl * 3600) if ttl > 0 else 0,
        allowedWorkspace=ws_str,
        createdAt=now,
    )
    state["tokens"].append(grant)
    _save(state)
    public = {k: v for k, v in grant.items() if k != "tokenHash"}
    return dict(token=raw_token, grant=public, **listing())


def revoke_token(tid):
    if not isinstance(tid, str) or not TID.fullmatch(tid):
        raise ValueError("Invalid token ID")
    state = _load()
    state["tokens"] = [t for t in state["tokens"] if t["id"] != tid]
    _save(state)
    with _LOCK:
        _WINDOWS.pop(tid, None)
    return listing()


def listing():
    state = _load()
    now = int(time.time())
    items = []
    for t in state["tokens"]:
        exp = int(t.get("expiresAt", 0))
        items.append(
            dict(
                id=t["id"],
                name=t.get("name", ""),
                prefix=t.get("prefix", ""),
                scopes=t.get("scopes", []),
                ratePerMinute=t.get("ratePerMinute", 60),
                expiresAt=exp,
                expired=bool(exp and now >= exp),
                allowedWorkspace=t.get("allowedWorkspace", ""),
                createdAt=t.get("createdAt", 0),
            )
        )
    return dict(tokens=items, presets=list(SCOPE_PRESETS), validScopes=list(VALID_SCOPES))


def _route_key(method, path):
    if re.fullmatch(r"/v1/projects/[a-f0-9]{16}/status",path):
        return (method,"/v1/projects/status")
    if path.startswith("/v1/fleet/blob/"):
        return (method, "/v1/fleet/blob")
    return (method, path)


def _check_rate_limit(tid, rpm):
    now = time.monotonic()
    with _LOCK:
        hits = [ts for ts in _WINDOWS.get(tid, ()) if now - ts < 60.0]
        if len(hits) >= rpm:
            _WINDOWS[tid] = hits
            return False
        hits.append(now)
        _WINDOWS[tid] = hits
        return True


def authorize_request(raw_token, method, path, body=None):
    """Authenticate a scoped token, enforce route scope & sliding-window rate limit."""
    if not isinstance(raw_token, str) or not raw_token.startswith(TOKEN_PREFIX):
        return False, 401, "Invalid API key", None
    digest = _hash(raw_token)
    matched = None
    for t in _load()["tokens"]:
        if hmac.compare_digest(digest.encode(), t["tokenHash"].encode()):
            matched = t
            break
    if not matched:
        return False, 401, "Invalid or revoked capability token", None
    exp = int(matched.get("expiresAt", 0))
    if exp and time.time() >= exp:
        return False, 401, "Capability token expired", None
    needed = ROUTE_SCOPES.get(_route_key(method, path))
    if not needed:
        return False, 403, "Route unavailable to scoped tokens", None
    if needed not in matched.get("scopes", ()):
        return False, 403, f"Token missing required scope: {needed}", None
    if body is not None:
        ok, code, msg = check_payload_policy(matched, path, body)
        if not ok:
            return False, code, msg, None
    if not _check_rate_limit(matched["id"], int(matched.get("ratePerMinute", 60))):
        return False, 429, "Capability token rate limit exceeded", None
    return True, 200, "", matched


def check_payload_policy(grant, path, body):
    """Enforce payload-dependent scopes (tools, council, workspace prefix confinement)."""
    if not grant:
        return True, 200, ""
    scopes = set(grant.get("scopes", ()))
    if not isinstance(body, dict):
        return True, 200, ""
    if path == "/v1/council" and body.get("parallelFleet") and "fleet" not in scopes:
        return False, 403, "Token missing required scope: fleet"
    if path == "/v1/mcp":
        params = body.get("params") or {}
        if not isinstance(params, dict):
            return False, 400, "Invalid MCP parameters"
        if body.get("method") == "tools/call":
            name = params.get("name")
            if name == "scout_memory_remember" and "memory_write" not in scopes:
                return False, 403, "Token missing required scope: memory_write"
            if name in ("scout_graph_search", "scout_knowledge_search", "scout_memory_recall") and "knowledge" not in scopes:
                return False, 403, "Token missing required scope: knowledge"
        if body.get("method") == "resources/read" and params.get("uri") == "scout://knowledge/collections" and "knowledge" not in scopes:
            return False, 403, "Token missing required scope: knowledge"
    if path in ("/v1/responses", "/v1/swarm") and (body.get("collection") or body.get("useMemory")) and "knowledge" not in scopes:
        return False, 403, "Token missing required scope: knowledge"
    if path == "/v1/chat/completions":
        if body.get("tools") and "tools" not in scopes:
            return False, 403, "Token missing required scope: tools"
        if body.get("model") == "council" and "council" not in scopes:
            return False, 403, "Token missing required scope: council"
    ws = str(body.get("workspace", "") or "").strip()
    if ws and path in ("/v1/responses", "/v1/swarm"):
        if "workspace" not in scopes:
            return False, 403, "Token missing required scope: workspace"
        allowed_ws = grant.get("allowedWorkspace", "")
        if allowed_ws:
            try:
                req_resolved = Path(ws).expanduser().resolve(strict=True)
                base_resolved = Path(allowed_ws).expanduser().resolve(strict=True)
                if not req_resolved.is_relative_to(base_resolved):
                    return False, 403, "Workspace outside token allowed prefix"
            except (OSError, ValueError, RuntimeError):
                return False, 403, "Invalid workspace path"
    return True, 200, ""


def dispatch(req, notify=lambda _: None):
    action = req.get("action", "list")
    if action == "list":
        return listing()
    if action == "create":
        return create_token(
            req.get("name", ""),
            req.get("scopes", req.get("preset", "Chat only")),
            rate_per_minute=req.get("ratePerMinute", 60),
            ttl_hours=req.get("ttlHours", 0),
            allowed_workspace=req.get("allowedWorkspace", ""),
        )
    if action == "revoke":
        return revoke_token(str(req.get("id", "")))
    raise ValueError("Unknown broker action")
