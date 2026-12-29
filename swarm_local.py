"""Bounded 3-role sandboxed local Swarm orchestrator (Researcher -> Builder -> Verifier)."""

import json
import time

import agent_loop
import conversation
import graph_rag
import inventory
import jobs
import memory_vault
import observability
import routing
import telemetry
import vitals

MAX_TOTAL_STEPS = 8
MAX_SWARM_TOKENS = 2048


def _pick_role_models(models, hw):
    routes = routing.options(models, hw)
    fast_rank = routing.ranked(models, routes, hw, goal="fastest", device="Auto")
    code_rank = routing.ranked(models, routes, hw, goal="coding", device="Auto")
    researcher = (fast_rank[0]["key"], fast_rank[0]["device"]) if fast_rank else ("", "Auto")
    builder = (code_rank[0]["key"], code_rank[0]["device"]) if code_rank else researcher
    verifier = builder
    for cand in code_rank:
        if cand["key"] != builder[0]:
            verifier = (cand["key"], cand["device"])
            break
    return researcher, builder, verifier


def _governance_check(hw, min_battery=20, max_temp=85):
    sensors = hw.get("sensors", {})
    if sensors.get("unplugged") and sensors.get("battery") is not None and sensors["battery"] <= min_battery:
        raise ValueError("Swarm paused · battery below threshold")
    if vitals.hottest(sensors) >= max_temp:
        raise ValueError("Swarm paused · thermal ceiling reached")


def _verdict(text):
    first_line = text.strip().partition("\n")[0].strip().lower()
    return {"verdict: approved": "approved", "verdict: revised": "revised"}.get(first_line, "unverified")


def run_swarm(req, notify=lambda _: None, stream=None):
    """Run Researcher -> Builder (read-only bwrap workspace) -> Verifier under a strict budget."""
    prompt = conversation.clean(req.get("prompt", req.get("input", "")), 4000)
    workspace = str(req.get("workspace", "") or "").strip()
    collection = str(req.get("collection", "") or "").strip()
    use_memory = bool(req.get("useMemory", False))
    if workspace:
        jobs.validate_workspace(workspace)

    models = inventory.discover()
    hw = telemetry.overview()
    _governance_check(hw)
    (r_key, r_dev), (b_key, b_dev), (v_key, v_dev) = _pick_role_models(models, hw)

    steps = 0
    tokens_used = 0
    roles = []
    evidence = []

    # 1. Researcher: gather local graph RAG, Memory Vault & workspace listing
    notify("Swarm · Researcher gathering evidence")
    if collection:
        steps += 1
        hits = graph_rag.graph_search(collection, prompt[:3000], limit=4, hops=1)
        if hits["sources"]:
            evidence.append(
                "Knowledge Graph Excerpts:\n"
                + "\n".join(f"- [{s['name']}:{s['page']}] {s['text'][:350]}" for s in hits["sources"])
            )
    if use_memory:
        steps += 1
        mems = memory_vault.recall(prompt[:3000], limit=3)
        if mems:
            evidence.append("Memory Notes:\n" + "\n".join(f"- {m['topic']}: {m['fact']}" for m in mems))
    ws_files = []
    if workspace:
        steps += 1
        snap = jobs.sandbox_exec(workspace, max_files=16)
        ws_files = snap.get("items", [])
        if ws_files:
            evidence.append(
                "Workspace Files (" + snap.get("sandbox", "confined") + "):\n"
                + "\n".join(f"- {it['path']} ({it['bytes']} B)" for it in ws_files)
            )
            # Pre-read top 2 small source excerpts cleanly within the step budget
            for it in ws_files[:2]:
                if steps >= MAX_TOTAL_STEPS - 3:
                    break
                steps += 1
                evidence.append(f"Excerpt {it['path']}:\n{it['text'][:800]}")

    evidence_blob = "\n\n".join(evidence)[:4500] or "No external workspace/collection context attached."
    r_prompt = (
        f"Role: Researcher. Summarize the key facts and constraints relevant to this request in 3-5 concise bullets.\n\n"
        f"Request:\n{prompt}\n\nEvidence:\n{evidence_blob}"
    )
    r_limit = min(384, MAX_SWARM_TOKENS - tokens_used)
    r_ans = conversation.reply(
        dict(_composed=True, useMemory=False, messages=[dict(role="user", content=r_prompt)], key=r_key, device=r_dev, limit=r_limit, _warm=req.get("_warm")),
        notify,
        None,
    )
    steps += 1
    tokens_used += int(r_ans.get("tokens") or len(r_ans["text"]) // 4)
    roles.append(dict(role="Researcher", model=r_ans.get("title", r_key), device=r_ans.get("device", r_dev), text=r_ans["text"]))
    if stream:
        stream(f"[Researcher · {r_ans.get('title', r_key)}]\n{r_ans['text'][:350]}\n\n")

    # 2. Builder: produce concrete solution grounded in Researcher brief & workspace
    hw = telemetry.overview()
    _governance_check(hw)
    vitals.cooldown(hw, notify)
    notify("Swarm · Builder drafting solution")
    b_prompt = (
        f"Role: Builder. Using the Researcher's brief and workspace evidence below, produce a concrete, accurate solution.\n\n"
        f"Request:\n{prompt}\n\nResearcher Brief:\n{r_ans['text'][:2000]}\n\nEvidence:\n{evidence_blob[:2500]}"
    )
    b_limit = max(128, min(768, MAX_SWARM_TOKENS - tokens_used))
    b_ans = conversation.reply(
        dict(_composed=True, useMemory=False, messages=[dict(role="user", content=b_prompt)], key=b_key, device=b_dev, limit=b_limit, _warm=req.get("_warm")),
        notify,
        None,
    )
    steps += 1
    tokens_used += int(b_ans.get("tokens") or len(b_ans["text"]) // 4)
    roles.append(dict(role="Builder", model=b_ans.get("title", b_key), device=b_ans.get("device", b_dev), text=b_ans["text"]))
    if stream:
        stream(f"[Builder · {b_ans.get('title', b_key)}]\n{b_ans['text'][:350]}\n\n")

    # 3. Verifier: audit Builder draft against constraints & emit final response
    hw = telemetry.overview()
    _governance_check(hw)
    vitals.cooldown(hw, notify)
    notify("Swarm · Verifier auditing draft")
    v_prompt = (
        f"Role: Verifier. Audit the Builder's draft against the original request and evidence. "
        f"Start your reply with `VERDICT: approved` or `VERDICT: revised`, followed by the final verified answer.\n\n"
        f"Request:\n{prompt}\n\nResearcher Brief:\n{r_ans['text'][:1200]}\n\nBuilder Draft:\n{b_ans['text'][:2500]}"
    )
    v_limit = max(128, min(768, MAX_SWARM_TOKENS - tokens_used))
    v_ans = conversation.reply(
        dict(_composed=True, useMemory=False, messages=[dict(role="user", content=v_prompt)], key=v_key, device=v_dev, limit=v_limit, _warm=req.get("_warm")),
        notify,
        stream,
    )
    steps += 1
    tokens_used += int(v_ans.get("tokens") or len(v_ans["text"]) // 4)
    v_text = v_ans["text"]
    verdict = _verdict(v_text)
    roles.append(dict(role="Verifier", model=v_ans.get("title", v_key), device=v_ans.get("device", v_dev), text=v_text))

    observability.record(
        surface="swarm",
        model_title=v_ans.get("title", v_key),
        device="Swarm",
        mode=hw.get("mode", "Balanced"),
        tokens=tokens_used,
        status="ok",
    )
    return dict(
        final=v_text,
        verdict=verdict,
        roles=roles,
        steps=steps,
        tokensUsed=tokens_used,
        at=int(time.time()),
    )


def dispatch(req, notify=lambda _: None, stream=None):
    action = req.get("action", "run")
    if action == "run":
        return run_swarm(req, notify=notify, stream=stream)
    raise ValueError("Unknown swarm action")
