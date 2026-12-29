"""Empirical quantization & storage advisor backed by local Arena measurements."""

import arena
import inventory
import routing
import telemetry
import workloads


def summary():
    models = inventory.discover()
    candidates = [
        dict(key=m.key, title=m.title, quant=m.quant, size=m.size, managed=m.managed)
        for m in models.values()
        if m.complete and m.kind in routing.TEXT and m.fmt in ("GGUF", "OpenVINO")
    ]
    candidates.sort(key=lambda r: -r["size"])
    return dict(candidates=candidates, suites=list(arena.all_suites()))


def analyze(keys, suite="coding", rows=None):
    if not isinstance(keys, list) or not 2 <= len(keys) <= 4:
        raise ValueError("Select 2–4 local models to compare")
    models = inventory.discover()
    selected = []
    for k in keys:
        m = models.get(k)
        if not m or not m.complete:
            raise ValueError("Selected model no longer available")
        selected.append(m)
    history = arena.history() if rows is None else rows
    latest = {}
    for r in history:
        if r.get("suite") == suite:
            latest[r["key"]] = r
    measured = []
    for m in selected:
        rec = latest.get(m.key)
        if not rec:
            raise ValueError(f"Run Arena ({suite}) for {m.title} first")
        measured.append((m, rec))
    # Largest model by byte size is the quality/storage baseline.
    baseline_model, baseline_rec = max(measured, key=lambda pair: pair[0].size)
    base_q = baseline_rec.get("quality") or 0
    base_tps = baseline_rec.get("tps") or 0
    base_watts = baseline_rec.get("watts")
    comparisons = []
    for m, rec in measured:
        retention = round(100.0 * (rec.get("quality") or 0) / max(1, base_q), 1) if base_q > 0 else 100.0
        speed_ratio = round((rec.get("tps") or 0) / base_tps, 2) if base_tps > 0 and rec.get("tps") else None
        watts_delta = round(rec["watts"] - base_watts, 2) if base_watts is not None and rec.get("watts") is not None else None
        comparisons.append(
            dict(
                key=m.key,
                title=m.title,
                quant=m.quant,
                size=m.size,
                managed=m.managed,
                quality=rec.get("quality", 0),
                qualityRetention=retention,
                ramSaved=baseline_model.size - m.size,
                tps=rec.get("tps"),
                speedRatio=speed_ratio,
                wattsDelta=watts_delta,
                device=rec.get("device", ""),
            )
        )
    comparisons.sort(key=lambda c: c["size"])
    best = next((c for c in comparisons if c["qualityRetention"] >= 95.0), None)
    if best is None:
        best = max(comparisons, key=lambda c: (c["qualityRetention"], -c["size"]))
    reclaimable = baseline_model.size if (best["key"] != baseline_model.key and baseline_model.managed) else 0
    if best["key"] == baseline_model.key:
        verdict = f"Keep {best['title']} · largest model holds the best quality score"
    else:
        verdict = (
            f"Use {best['title']} · retains {best['qualityRetention']:.1f}% quality "
            f"and saves {best['ramSaved'] / (1024**3):.2f} GiB"
        )
    return dict(
        suite=suite,
        baselineKey=baseline_model.key,
        recommendedKey=best["key"],
        reclaimableBytes=reclaimable,
        verdict=verdict,
        comparisons=comparisons,
    )


def run_sweep(keys, device="Auto", suite="coding", notify=lambda _: None):
    if suite not in arena.all_suites():
        raise ValueError("Choose a valid Arena suite")
    if not isinstance(keys, list) or not 2 <= len(keys) <= 4:
        raise ValueError("Select 2–4 local models to compare")
    rows = []
    for i, k in enumerate(keys, 1):
        models = inventory.discover()
        hw = telemetry.overview()
        goal = "vision" if suite == "vision" else ("coding" if suite == "coding" else "balanced")
        with workloads.reserve(models, hw, goal, device, k) as (model, chosen, _):
            notify(f"Advisor {i}/{len(keys)} · {model.title} · {chosen}")
            rows.append(arena.run_one(model, chosen, hw, suite, notify))
    return analyze(keys, suite=suite, rows=rows)


def dispatch(req, notify=lambda _: None):
    action = req.get("action")
    if action == "summary":
        return summary()
    if action == "analyze":
        return analyze(req.get("keys", []), req.get("suite", "coding"))
    if action == "sweep":
        return run_sweep(req.get("keys", []), req.get("device", "Auto"), req.get("suite", "coding"), notify)
    raise ValueError("Unknown advisor action")
