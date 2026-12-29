"""Multi-model local Consensus Council (judge, verify, consensus) with thermal cooldowns."""

from collections import Counter

import arena
import conversation
import inventory
import observability
import routing
import telemetry
import vitals

MODES = ("judge", "verify", "consensus")


def _select_contenders(picks, models, hw, goal="balanced", limit=3):
    if picks:
        clean = []
        seen = set()
        for p in picks[:limit]:
            if not isinstance(p, dict):
                continue
            k = str(p.get("key", ""))
            d = str(p.get("device", "Auto"))
            if k and k in models and (k, d) not in seen:
                seen.add((k, d))
                clean.append((k, d))
        if len(clean) >= 2:
            return clean
    routes = routing.options(models, hw)
    ranked = routing.ranked(models, routes, hw, goal=goal, device="Auto")
    selected = []
    used_keys = set()
    for r in ranked:
        if r["key"] in used_keys:
            continue
        used_keys.add(r["key"])
        selected.append((r["key"], r["device"]))
        if len(selected) >= limit:
            break
    if len(selected) < 2:
        raise ValueError("Install at least two compatible local chat models for Council")
    return selected


def run_council(req, notify=lambda _: None, stream=None):
    prompt = conversation.clean(req.get("prompt", req.get("input", "")), 3000)
    mode = str(req.get("mode", "judge"))
    if mode not in MODES:
        raise ValueError("Choose judge, verify, or consensus mode")
    max_tokens = req.get("limit", 512)
    if type(max_tokens) is not int or not 64 <= max_tokens <= 2048:
        max_tokens = 512
    models = inventory.discover()
    hw = telemetry.overview()
    contenders = _select_contenders(req.get("picks"), models, hw)

    drafts = []
    used_parallel = False
    if req.get("parallelFleet"):
        import fleet_cluster

        peers = fleet_cluster.healthy_peers()
        if peers:
            targets = [dict(peer=peers[i % len(peers)]["id"], key="auto", device="Auto") for i in range(min(len(peers), 2))]
            targets.append(dict(peer="", key=contenders[0][0], device=contenders[0][1]))
            notify(f"Council · Parallel fan-out across {len(peers)} peer(s) + local")
            drafts = fleet_cluster.parallel_council_drafts(prompt, targets, limit=max_tokens)
            used_parallel = True
    if not used_parallel:
        for idx, (mkey, dev) in enumerate(contenders):
            if idx > 0:
                vitals.cooldown(hw, notify)
            label = chr(ord("A") + idx)
            title = models[mkey].title
            notify(f"Council · Draft {label} · {title}")
            if stream:
                stream(f"\n[Draft {label} · {title} · {dev}]\n")
            ans = conversation.reply(
                dict(
                    messages=[dict(role="user", content=prompt)],
                    useMemory=False,
                    key=mkey,
                    device=dev,
                    limit=max_tokens,
                    _warm=req.get("_warm"),
                ),
                notify,
                None,
            )
            drafts.append(dict(label=label, key=mkey, model=ans.get("title", title), device=ans.get("device", dev), text=ans["text"], tps=ans.get("tps")))
            if stream:
                stream(ans["text"][:400] + ("\n" if len(ans["text"]) <= 400 else "…\n"))

    agreement = "synthesized"
    synthesis_model = drafts[0]["model"]
    if mode == "verify":
        vitals.cooldown(hw, notify)
        notify(f"Council · Critique · {drafts[1]['model']}")
        critique_prompt = (
            f"Question:\n{prompt}\n\nDraft answer:\n{drafts[0]['text']}\n\n"
            "Point out any factual mistakes, bugs, or missing edge cases concisely."
        )
        critique = conversation.reply(
            dict(_composed=True, useMemory=False, messages=[dict(role="user", content=critique_prompt)], key=drafts[1]["key"], device=drafts[1]["device"], limit=384, _warm=req.get("_warm")),
            notify,
            None,
        )
        vitals.cooldown(hw, notify)
        notify(f"Council · Final revision · {drafts[0]['model']}")
        rev_prompt = (
            f"Question:\n{prompt}\n\nYour draft:\n{drafts[0]['text']}\n\n"
            f"Reviewer critique:\n{critique['text']}\n\n"
            "Provide the improved, verified final answer."
        )
        final_reply = conversation.reply(
            dict(_composed=True, useMemory=False, messages=[dict(role="user", content=rev_prompt)], key=drafts[0]["key"], device=drafts[0]["device"], limit=max_tokens, _warm=req.get("_warm")),
            notify,
            stream,
        )
        final_text = final_reply["text"]
        drafts.append(dict(label="Critique", key=drafts[1]["key"], model=drafts[1]["model"], device=drafts[1]["device"], text=critique["text"], tps=critique.get("tps")))
        agreement = "verified"
    elif mode == "consensus":
        norm = [arena.final(d["text"]) for d in drafts]
        counts = Counter(norm)
        top_val, top_n = counts.most_common(1)[0]
        if top_n == len(drafts):
            agreement = "unanimous"
        elif top_n > len(drafts) / 2:
            agreement = "majority"
        else:
            agreement = "divergent"
        winner_idx = norm.index(top_val)
        final_text = drafts[winner_idx]["text"]
        synthesis_model = drafts[winner_idx]["model"]
        if stream:
            stream(f"\n[Consensus: {agreement}]\n{final_text}")
    else:
        # Blind judge synthesis using Draft 1 / Draft 2 labels
        arbiter = contenders[-1] if len(contenders) >= 3 else contenders[0]
        vitals.cooldown(hw, notify)
        notify(f"Council · Judge · {models[arbiter[0]].title}")
        blind_block = "\n\n".join(f"Draft {i+1}:\n{d['text']}" for i, d in enumerate(drafts[:2]))
        judge_prompt = (
            f"Question:\n{prompt}\n\n{blind_block}\n\n"
            "Compare the drafts objectively without favoring either, resolve any contradictions, "
            "and write the single clearest, most accurate final answer."
        )
        final_reply = conversation.reply(
            dict(_composed=True, useMemory=False, messages=[dict(role="user", content=judge_prompt)], key=arbiter[0], device=arbiter[1], limit=max_tokens, _warm=req.get("_warm")),
            notify,
            stream,
        )
        final_text = final_reply["text"]
        synthesis_model = final_reply.get("title", models[arbiter[0]].title)

    observability.record(
        surface="council",
        model_title=synthesis_model,
        device="Council",
        mode=hw.get("mode", "Balanced"),
        status="ok",
    )
    return dict(
        mode=mode,
        final=final_text,
        agreement=agreement,
        synthesisModel=synthesis_model,
        drafts=drafts,
    )


def dispatch(req, notify=lambda _: None, stream=None):
    action = req.get("action", "run")
    if action == "run":
        return run_council(req, notify=notify, stream=stream)
    raise ValueError("Unknown council action")
