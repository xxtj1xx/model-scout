"""Private mutual-auth Tailscale/LAN fleet pairing, routing and verified LAN model transfer."""

import hashlib
import http.client
import ipaddress
import json
import os
import re
import secrets
import socket
import tempfile
import time
from pathlib import Path

import catalog
import inventory
import maintenance
import routing
import scout
import storage
import telemetry

MAX_PEERS = 16
PID = re.compile(r"^[a-f0-9]{12}$")
HEX_KEY = re.compile(r"^[a-f0-9]{64}$")
TAILSCALE_NET = ipaddress.ip_network("100.64.0.0/10")


def root_dir():
    root = catalog.state_dir() / "fleet"
    if root.is_symlink():
        raise ValueError("Unexpected fleet directory")
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    return root


def _peers_path():
    return root_dir() / "peers.json"


def _cache_path():
    return root_dir() / "cache.json"


def _key_path(pid):
    if not isinstance(pid, str) or not PID.fullmatch(pid):
        raise ValueError("Invalid peer ID")
    kd = root_dir() / "keys"
    if kd.is_symlink():
        raise ValueError("Unexpected fleet keys directory")
    kd.mkdir(mode=0o700, parents=True, exist_ok=True)
    kp = kd / f"{pid}.key"
    if kp.is_symlink():
        raise ValueError("Unexpected peer key file")
    return kp


def is_private_ip(addr):
    try:
        ip = ipaddress.ip_address(str(addr).strip())
    except ValueError:
        return False
    if ip.is_loopback:
        return True
    if isinstance(ip, ipaddress.IPv4Address):
        return ip.is_private or (ip in TAILSCALE_NET)
    if isinstance(ip, ipaddress.IPv6Address):
        return ip.is_private
    return False


def valid_peer_host(host):
    """Accept only loopback, RFC1918 LAN, IPv6 ULA, or Tailscale CGNAT addresses."""
    if not isinstance(host, str) or not host.strip() or len(host) > 253:
        raise ValueError("Enter a valid private LAN or Tailscale address")
    raw = host.strip()
    try:
        ip = ipaddress.ip_address(raw)
        if not is_private_ip(ip):
            raise ValueError("Fleet peers must use a Tailscale or private LAN IP")
        return str(ip)
    except ValueError as exc:
        if "Tailscale" in str(exc):
            raise
    if raw.lower() == "localhost":
        return "127.0.0.1"
    # Resolve hostnames only if they resolve solely to private/Tailscale/loopback IPs.
    try:
        infos = socket.getaddrinfo(raw, None, type=socket.SOCK_STREAM)
    except OSError:
        raise ValueError("Could not resolve peer host")
    if not infos or not all(is_private_ip(info[4][0]) for info in infos):
        raise ValueError("Fleet peers must use a Tailscale or private LAN IP")
    return raw


def _load():
    data = inventory.small_json(_peers_path(), {})
    peers = data.get("peers", []) if isinstance(data, dict) else []
    clean = [p for p in peers if isinstance(p, dict) and PID.fullmatch(str(p.get("id", "")))]
    return dict(
        peers=clean[:MAX_PEERS],
        servePeers=bool(data.get("servePeers", False)),
        fleetAuto=bool(data.get("fleetAuto", False)),
    )


def _save(state):
    catalog.save(_peers_path(), state)


def serving():
    return _load()["servePeers"]


def allowed_peer_key(token):
    if not isinstance(token, str) or not HEX_KEY.fullmatch(token):
        return False
    import hmac
    state = _load()
    for p in state["peers"]:
        if not p.get("enabled", True):
            continue
        kp = _key_path(p["id"])
        if kp.is_file() and hmac.compare_digest(token.encode(), kp.read_text().strip().encode()):
            return True
    return False


def local_snapshot():
    """Privacy-safe status snapshot served to authenticated Fleet peers."""
    hw = telemetry.overview()
    models = inventory.discover()
    exported = []
    for m in models.values():
        if not m.complete or m.fmt not in ("GGUF", "OpenVINO") or m.kind not in routing.TEXT:
            continue
        if not all(p.digest for p in m.parts):
            continue
        exported.append(
            dict(
                key=m.key,
                title=m.title,
                kind=m.kind,
                fmt=m.fmt,
                quant=m.quant,
                size=m.size,
                signature=m.signature,
                parts=[[p.path.name, p.size, p.digest] for p in m.parts],
            )
        )
    sensors = hw.get("sensors", {})
    return dict(
        node=socket.gethostname()[:64],
        mode=hw.get("mode", "Balanced"),
        available=sensors.get("available", 0),
        gpuFree=hw.get("gpuFree") or 0,
        cpuTemp=sensors.get("cpuTemp") or 0,
        gpuTemp=sensors.get("gpuTemp") or 0,
        models=exported,
        at=int(time.time()),
    )


def summary():
    state = _load()
    cache = inventory.small_json(_cache_path(), {})
    items = []
    for p in state["peers"]:
        items.append(dict(p, status=cache.get(p["id"])))
    return dict(peers=items, servePeers=state["servePeers"], fleetAuto=state["fleetAuto"])


def _peer_key(pid):
    kp = _key_path(pid)
    if not kp.is_file():
        raise ValueError("Missing peer key")
    val = kp.read_text().strip()
    if not HEX_KEY.fullmatch(val):
        raise ValueError("Invalid peer key")
    return val


def _request(peer, method, path, body=None, headers=None, timeout=5):
    host = valid_peer_host(peer["host"])
    port = int(peer["port"])
    if not 1 <= port <= 65535:
        raise ValueError("Invalid peer port")
    key = _peer_key(peer["id"])
    head = {"Authorization": "Bearer " + key, "Host": f"{host}:{port}"}
    if body is not None:
        head["Content-Type"] = "application/json"
    if headers:
        head.update(headers)
    conn = http.client.HTTPConnection(host, port, timeout=timeout)
    conn.request(method, path, None if body is None else json.dumps(body), head)
    return conn, conn.getresponse()


def probe_peer(peer):
    conn = None
    try:
        conn, res = _request(peer, "GET", "/v1/fleet/status", timeout=2.5)
        if res.status != 200:
            return dict(online=False, error=f"HTTP {res.status}", at=int(time.time()))
        data = json.loads(res.read(512 * 1024))
        data["online"] = True
        return data
    except (OSError, ValueError, http.client.HTTPException):
        return dict(online=False, error="Unreachable", at=int(time.time()))
    finally:
        if conn is not None:
            conn.close()


def probe_all():
    state = _load()
    cache = inventory.small_json(_cache_path(), {})
    for p in state["peers"]:
        if p.get("enabled", True):
            cache[p["id"]] = probe_peer(p)
    catalog.save(_cache_path(), cache)
    return summary()


def chat(peer_id, remote_model, messages, system="", limit=1024, stream=None):
    state = _load()
    peer = next((p for p in state["peers"] if p["id"] == peer_id and p.get("enabled", True)), None)
    if not peer:
        raise ValueError("Fleet peer unavailable")
    payload_msgs = ([dict(role="system", content=system)] if system else []) + list(messages)
    body = dict(model=remote_model or "auto", messages=payload_msgs, max_tokens=min(limit, 2048), stream=bool(stream))
    conn, res = _request(peer, "POST", "/v1/chat/completions", body=body, timeout=180)
    try:
        if res.status != 200:
            raise ValueError(f"Fleet peer returned HTTP {res.status}")
        if not stream:
            obj = json.loads(res.read(2 * 1024 * 1024))
            choice = obj["choices"][0]
            return dict(
                text=(choice["message"].get("content") or ""),
                device="Fleet:" + peer["name"],
                title=remote_model or "auto",
                key=remote_model or "auto",
                finish_reason=choice.get("finish_reason", "stop"),
            )
        pieces = []
        for _ in range(4096):
            raw = res.readline(128 * 1024)
            if not raw or raw.strip() == b"data: [DONE]":
                break
            if not raw.startswith(b"data:"):
                continue
            obj = json.loads(raw[5:])
            delta = (obj.get("choices") or [{}])[0].get("delta", {}).get("content")
            if delta:
                pieces.append(delta)
                stream(delta)
        return dict(
            text="".join(pieces),
            device="Fleet:" + peer["name"],
            title=remote_model or "auto",
            key=remote_model or "auto",
            finish_reason="stop",
        )
    finally:
        conn.close()


def route_if_needed(goal, device, key, messages, system="", limit=1024, stream=None):
    state = _load()
    if device.startswith("fleet:"):
        pid = device.split(":", 1)[1]
        return chat(pid, key or "auto", messages, system=system, limit=limit, stream=stream)
    if not state["fleetAuto"] or not maintenance.settings()["online"]:
        return None
    if goal in ("private", "battery", "npu", "speech", "transcribe"):
        return None
    cache = inventory.small_json(_cache_path(), {})
    candidates = []
    for p in state["peers"]:
        if not p.get("enabled", True):
            continue
        st = cache.get(p["id"]) or {}
        if not st.get("online"):
            continue
        if max(st.get("cpuTemp", 0), st.get("gpuTemp", 0)) >= 88:
            continue
        models = st.get("models") or []
        chosen = next((m for m in models if not key or m.get("key") == key), None)
        if chosen or not key:
            candidates.append((st.get("gpuFree", 0), st.get("available", 0), p["id"], chosen["key"] if chosen else "auto"))
    if not candidates:
        return None
    _, _, pid, mkey = max(candidates)
    return chat(pid, mkey, messages, system=system, limit=limit, stream=stream)


def pull(peer_id, remote_key, notify=lambda _: None):
    state = _load()
    peer = next((p for p in state["peers"] if p["id"] == peer_id and p.get("enabled", True)), None)
    if not peer:
        raise ValueError("Fleet peer unavailable")
    st = probe_peer(peer)
    if not st.get("online"):
        raise ValueError("Fleet peer unreachable")
    remote = next((m for m in st.get("models", []) if m.get("key") == remote_key), None)
    if not remote or not remote.get("parts"):
        raise ValueError("Verified model not offered by peer")
    parts = remote["parts"]
    total = sum(int(p[1]) for p in parts)
    storage.ensure_space(catalog.DATA, total)
    files = [[p[0], int(p[1]), p[2]] for p in parts]
    uid = inventory.key_for(["fleet", files])
    dest = catalog.DATA / uid
    if dest.exists() or dest.is_symlink():
        raise ValueError("Model already present locally")
    with tempfile.TemporaryDirectory(dir=catalog.CACHE, prefix=".fleet-") as tmp:
        for idx, (fname, size, expected_sha) in enumerate(files):
            if Path(fname).name != fname or fname.startswith("."):
                raise ValueError("Invalid remote filename")
            out_path = Path(tmp) / fname
            offset = 0
            headers = {"Range": f"bytes={offset}-"} if offset > 0 else {}
            notify(f"Pulling {fname} from {peer['name']}")
            conn, res = _request(peer, "GET", f"/v1/fleet/blob/{remote_key}/{idx}", headers=headers, timeout=180)
            try:
                if res.status not in (200, 206):
                    raise ValueError(f"Peer rejected transfer (HTTP {res.status})")
                h = hashlib.sha256()
                got = 0
                with out_path.open("wb") as out:
                    os.fchmod(out.fileno(), 0o600)
                    while chunk := res.read(1024 * 1024):
                        got += len(chunk)
                        if got > size:
                            raise ValueError("Remote file exceeded declared size")
                        h.update(chunk)
                        out.write(chunk)
                    out.flush()
                    os.fsync(out.fileno())
                if got != size or h.hexdigest() != expected_sha:
                    raise ValueError("Transferred file failed SHA-256 verification")
            finally:
                conn.close()
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        if not (catalog.DATA / "key").exists():
            with (catalog.DATA / "key").open("x") as s:
                os.fchmod(s.fileno(), 0o600)
                s.write(secrets.token_hex(32))
        entries = inventory.small_json(scout.LIB) if scout.LIB.exists() else {}
        if entries is None or uid in entries:
            raise ValueError("Library index unavailable")
        kind = "vision" if remote.get("kind") == "vision" else "chat"
        entries[uid] = dict(
            id=scout.PREFIX + uid,
            engine=kind,
            repo="Fleet/" + str(remote.get("title", remote_key))[:80],
            revision=peer["name"][:32],
            recipe="",
            file=files[0][0],
            projector=files[-1][0] if kind == "vision" and len(files) > 1 else None,
            files=files,
            port=port,
            weights=total,
            kv=2 * catalog.GIB,
            ctx=4096,
            label=remote.get("quant") or "GGUF",
            imported=True,
        )
        Path(tmp).rename(dest)
        try:
            catalog.save(scout.LIB, entries)
        except BaseException:
            dest.rename(tmp)
            raise
    return dict(message=f"Pulled and verified {remote.get('title', uid)}", key=uid)


def dispatch(req, notify=lambda _: None):
    action = req.get("action")
    if action == "list":
        return summary()
    if action == "set-policy":
        state = _load()
        if "servePeers" in req:
            state["servePeers"] = bool(req["servePeers"])
        if "fleetAuto" in req:
            state["fleetAuto"] = bool(req["fleetAuto"])
        _save(state)
        return summary()
    if action == "add":
        name = str(req.get("name", "")).strip()[:48]
        if not name or "\0" in name:
            raise ValueError("Enter a peer name")
        host = valid_peer_host(req.get("host", ""))
        port = int(req.get("port", 43114))
        if not 1 <= port <= 65535:
            raise ValueError("Enter a valid port (1–65535)")
        key = str(req.get("key", "")).strip() or secrets.token_hex(32)
        if not HEX_KEY.fullmatch(key):
            raise ValueError("Peer key must be 64 hex characters")
        state = _load()
        if len(state["peers"]) >= MAX_PEERS:
            raise ValueError("Remove a peer before adding another")
        pid = secrets.token_hex(6)
        kp = _key_path(pid)
        with kp.open("w") as f:
            os.fchmod(f.fileno(), 0o600)
            f.write(key)
        state["peers"].append(dict(id=pid, name=name, host=host, port=port, enabled=True))
        _save(state)
        return dict(added=pid, key=key, **summary())
    if action == "remove":
        pid = str(req.get("id", ""))
        kp = _key_path(pid)
        kp.unlink(missing_ok=True)
        state = _load()
        state["peers"] = [p for p in state["peers"] if p["id"] != pid]
        _save(state)
        return summary()
    if action == "toggle":
        pid = str(req.get("id", ""))
        state = _load()
        for p in state["peers"]:
            if p["id"] == pid:
                p["enabled"] = bool(req.get("enabled", not p.get("enabled", True)))
        _save(state)
        return summary()
    if action == "probe":
        return probe_all()
    if action == "pull":
        return pull(str(req.get("peer", "")), str(req.get("model", "")), notify)
    raise ValueError("Unknown fleet action")
