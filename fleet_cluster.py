"""Parallel Fleet compute scheduler, automatic health failover, pre-warm & private RPC split planner."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import http.client
import json
import time

import conversation
import fleet
import inference
import inventory
import telemetry
import workloads

DEFAULT_MAX_TEMP = 88
MAX_FANOUT_PROMPTS = 16
MAX_WORKERS = 4


def _hottest_snapshot(snap):
    return max(int(snap.get("cpuTemp") or 0), int(snap.get("gpuTemp") or 0))


def healthy_peers(max_temp=DEFAULT_MAX_TEMP):
    """Probe enabled fleet peers and return those online below max_temp."""
    state = fleet._load()
    healthy = []
    for p in state["peers"]:
        if not p.get("enabled", True):
            continue
        snap = fleet.probe_peer(p)
        if snap.get("online") and _hottest_snapshot(snap) < max_temp:
            healthy.append(dict(p, status=snap))
    return healthy


def prewarm_local(model_key="", device="Auto", warm=None):
    """Verify and load a local model into WarmPool without storing any prompt."""
    models = inventory.discover()
    hw = telemetry.overview()
    if warm is None:
        key = str(model_key or "").strip()
        if key and key != "auto":
            m = models.get(key)
            if not m or not m.complete:
                raise ValueError("Requested model not available locally")
            return dict(ok=True, model=m.key, title=m.title, device=device, warm=False, loadSeconds=0.0)
        return dict(ok=True, model="auto", title="auto", device=device, warm=False, loadSeconds=0.0)

    key = "" if model_key in ("", "auto") else str(model_key)
    is_pool = hasattr(warm, "find")
    if is_pool:
        _, slot = warm.find(models, hw, key, device)
    else:
        slot = warm if warm.matches(models, hw, key, device) else None
    if slot is not None:
        return dict(ok=True, model=slot.model.key, title=slot.model.title, device=slot.device, warm=True, loadSeconds=0.0)

    if is_pool:
        if device in ("CPU", "GPU"):
            old = warm.slot(device)
            if old is not None:
                old.close()
        else:
            warm.close()
    else:
        warm.close()

    lock_stack = ExitStack()
    try:
        model, chosen, why = lock_stack.enter_context(workloads.reserve(models, hw, "balanced", device, key))
        if chosen == "NPU":
            lock_stack.close()
            return dict(ok=True, model=model.key, title=model.title, device="NPU", warm=False, loadSeconds=0.0)
        target_warm = warm.slot(chosen) if is_pool else warm
        if target_warm is None:
            target_warm = warm
        if not model.verified:
            inventory.verify(model)
        load_s = target_warm.start(model, hw, chosen, why, lock_stack)
        return dict(ok=True, model=model.key, title=model.title, device=chosen, warm=True, loadSeconds=load_s)
    except BaseException:
        lock_stack.close()
        raise


def prewarm_peer(peer_id, model_key=""):
    """Request a paired peer to pre-warm a model slot via POST /v1/fleet/prewarm."""
    state = fleet._load()
    peer = next((p for p in state["peers"] if p["id"] == peer_id and p.get("enabled", True)), None)
    if not peer:
        raise ValueError("Fleet peer unavailable")
    conn, res = fleet._request(peer, "POST", "/v1/fleet/prewarm", body=dict(model=model_key or "auto"), timeout=120)
    try:
        raw = res.read(64 * 1024)
        if res.status != 200:
            raise ValueError(f"Fleet peer returned HTTP {res.status}")
        return json.loads(raw)
    finally:
        conn.close()


def execute_with_failover(
    messages,
    key="",
    system="",
    limit=512,
    preferred_peer="",
    allow_local=True,
    max_temp=DEFAULT_MAX_TEMP,
    notify=lambda _: None,
    _candidates=None,
):
    """Route a request across healthy peers with automatic failover to next peer or local device."""
    state = fleet._load()
    by_id = {p["id"]: p for p in state["peers"] if p.get("enabled", True)}
    order = []
    if preferred_peer and preferred_peer in by_id:
        order.append(preferred_peer)
    if _candidates is not None:
        for cid in _candidates:
            if cid not in order:
                order.append(cid)
    else:
        for hp in healthy_peers(max_temp=max_temp):
            if hp["id"] not in order:
                order.append(hp["id"])
    if allow_local and "local" not in order:
        order.append("local")
    if not order:
        raise ValueError("No healthy fleet peer or local device available")

    attempts = []
    for target in order:
        try:
            if target == "local":
                notify("Running on local fallback")
                ans = conversation.reply(
                    dict(messages=list(messages), key=key, system=system, limit=limit),
                    notify,
                    None,
                )
                return dict(ans, target="local", failoverCount=len(attempts), attempts=attempts)
            peer = by_id.get(target)
            if not peer:
                raise ValueError("Peer missing")
            snap = fleet.probe_peer(peer)
            if not snap.get("online"):
                raise ValueError("Peer offline")
            if _hottest_snapshot(snap) >= max_temp:
                raise ValueError(f"Peer thermal ceiling reached ({_hottest_snapshot(snap)} C)")
            notify(f"Routing to fleet peer {peer['name']}")
            ans = fleet.chat(target, key or "auto", messages, system=system, limit=limit, stream=None)
            return dict(ans, target=target, failoverCount=len(attempts), attempts=attempts)
        except (ValueError, OSError, TimeoutError, http.client.HTTPException) as exc:
            attempts.append(dict(target=target, error=str(exc)[:120]))
    raise ValueError("All fleet peers and local fallback failed")


def fanout_prompts(prompts, system="", limit=512, include_local=True, max_workers=MAX_WORKERS, notify=lambda _: None):
    """Execute independent prompts concurrently across healthy peers (+ optional local slot)."""
    if not isinstance(prompts, list) or not 1 <= len(prompts) <= MAX_FANOUT_PROMPTS:
        raise ValueError(f"Provide 1–{MAX_FANOUT_PROMPTS} prompts for fan-out")
    clean_prompts = [str(p).strip() for p in prompts if str(p).strip()]
    if not clean_prompts:
        raise ValueError("Provide at least one non-empty prompt")
    peers = healthy_peers()
    worker_slots = [p["id"] for p in peers]
    if include_local or not worker_slots:
        worker_slots.append("local")
    workers = min(MAX_WORKERS, max(1, int(max_workers)), len(worker_slots), len(clean_prompts))
    t0 = time.monotonic()

    def _run_one(item):
        idx, text = item
        slot = worker_slots[idx % len(worker_slots)]
        msgs = [dict(role="user", content=text)]
        res = execute_with_failover(
            msgs,
            system=system,
            limit=limit,
            preferred_peer="" if slot == "local" else slot,
            allow_local=include_local or slot == "local",
            notify=notify,
            _candidates=[p["id"] for p in peers if p["id"] != slot],
        )
        return idx, dict(prompt=text, text=res.get("text", ""), target=res.get("target", slot), device=res.get("device", ""), failoverCount=res.get("failoverCount", 0))

    ordered = [None] * len(clean_prompts)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for idx, entry in pool.map(_run_one, enumerate(clean_prompts)):
            ordered[idx] = entry
    elapsed = round(time.monotonic() - t0, 3)
    return dict(
        results=ordered,
        nodesUsed=sorted({r["target"] for r in ordered if r}),
        elapsedSeconds=elapsed,
        parallel=len(worker_slots) > 1 and len(clean_prompts) > 1,
    )


def parallel_council_drafts(prompt, targets, limit=512):
    """Run multiple Council contender drafts concurrently across fleet peers and local slot."""
    if not targets:
        return []
    workers = min(MAX_WORKERS, len(targets))

    def _run(item):
        idx, tgt = item
        label = chr(ord("A") + idx)
        peer_id = tgt.get("peer", "")
        model_key = tgt.get("key", "")
        device = tgt.get("device", "Auto")
        if peer_id:
            ans = execute_with_failover(
                [dict(role="user", content=prompt)],
                key=model_key,
                limit=limit,
                preferred_peer=peer_id,
                allow_local=True,
            )
        else:
            ans = conversation.reply(
                dict(useMemory=False, messages=[dict(role="user", content=prompt)], key=model_key, device=device, limit=limit),
                lambda _: None,
                None,
            )
        return idx, dict(
            label=label,
            key=model_key,
            model=ans.get("title", model_key),
            device=ans.get("device", device),
            text=ans["text"],
            tps=ans.get("tps"),
        )

    out = [None] * len(targets)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for idx, entry in pool.map(_run, enumerate(targets)):
            out[idx] = entry
    return out


def rpc_plan(model_bytes=0, local_vram=0, peers=None, rpc_port=50052):
    """Compute proportional llama.cpp --rpc / --tensor-split flags over private/Tailscale hosts only."""
    if type(rpc_port) is not int or not 1024 <= rpc_port <= 65535:
        raise ValueError("RPC port must be between 1024 and 65535")
    if local_vram <= 0:
        hw = telemetry.overview()
        local_vram = int(hw.get("gpuFree") or hw.get("sensors", {}).get("available", 0) // 2)
    peer_list = peers if peers is not None else fleet.summary()["peers"]
    rpc_hosts = []
    shares = [max(1, int(local_vram))]
    for p in peer_list:
        host = fleet.valid_peer_host(p["host"])
        status = p.get("status") or {}
        if status and not status.get("online", True):
            continue
        pvram = int(status.get("gpuFree") or status.get("available", 0) // 2)
        if pvram <= 0:
            continue
        rpc_hosts.append(f"{host}:{rpc_port}")
        shares.append(pvram)
    total_vram = sum(shares)
    splits = [round(v / total_vram, 3) for v in shares]
    flags = []
    if rpc_hosts:
        flags.extend(["--rpc", ",".join(rpc_hosts), "--tensor-split", ",".join(str(s) for s in splits)])
    return dict(
        rpcHosts=rpc_hosts,
        tensorSplit=splits,
        totalClusterVram=total_vram,
        fitsCluster=(model_bytes <= 0 or total_vram >= model_bytes),
        flags=flags,
    )


def summary():
    peers = fleet.summary()["peers"]
    online = [p for p in peers if (p.get("status") or {}).get("online")]
    return dict(totalPeers=len(peers), onlinePeers=len(online))


def dispatch(req, notify=lambda _: None):
    action = req.get("action", "status")
    if action == "status":
        return summary()
    if action == "prewarm":
        peer_id = str(req.get("peer", "")).strip()
        model_key = str(req.get("model", "auto")).strip()
        if peer_id:
            return prewarm_peer(peer_id, model_key)
        return prewarm_local(model_key, device=str(req.get("device", "Auto")))
    if action == "failover-chat":
        return execute_with_failover(
            [dict(role="user", content=str(req.get("prompt", "")))],
            key=str(req.get("model", "")),
            limit=int(req.get("limit", 512)),
            preferred_peer=str(req.get("peer", "")),
            notify=notify,
        )
    if action == "fanout":
        raw = req.get("prompts", [])
        if isinstance(raw, str):
            raw = [x.strip() for x in raw.split(";") if x.strip()]
        return fanout_prompts(raw, system=str(req.get("system", "")), limit=int(req.get("limit", 256)), notify=notify)
    if action == "rpc-plan":
        return rpc_plan(
            model_bytes=int(req.get("modelBytes", 0)),
            rpc_port=int(req.get("rpcPort", 50052)),
        )
    raise ValueError("Unknown fleet cluster action")
