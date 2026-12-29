"""Opt-in, content-free quality & latency observatory. Never stores prompts, answers, paths or keys."""

import os
import statistics
import time

import catalog
import inventory
import vitals

MAX_ROWS = 500
ALLOW_STATUS = ("ok", "error", "timeout")


def _path():
    p = catalog.state_dir() / "metrics.json"
    if p.is_symlink():
        raise ValueError("Unexpected metrics file")
    return p


def _load():
    data = inventory.small_json(_path(), {})
    rows = data.get("rows", []) if isinstance(data, dict) else []
    return [r for r in rows[-MAX_ROWS:] if isinstance(r, dict) and r.get("status") in ALLOW_STATUS]


def _save(rows):
    catalog.save(_path(), dict(rows=rows[-MAX_ROWS:]))


def _num(value):
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)) and 0 <= value < 10**12:
        return round(float(value), 2)
    return None


def record(
    *,
    surface="chat",
    model_key="",
    model_title="",
    device="",
    mode="Balanced",
    load_ms=None,
    ttft_ms=None,
    tps=None,
    tokens=None,
    seconds=None,
    watts=None,
    temp_c=None,
    warm=False,
    status="ok",
):
    """Record strictly allowlisted numeric/enum telemetry only when user opts in."""
    if not vitals.preferences().get("observability"):
        return False
    entry = dict(
        at=int(time.time()),
        surface=str(surface)[:24],
        modelKey=str(model_key)[:40],
        modelTitle=str(model_title)[:60],
        device=str(device)[:32],
        mode=str(mode)[:20],
        loadMs=_num(load_ms),
        ttftMs=_num(ttft_ms),
        tps=_num(tps),
        tokens=int(tokens) if isinstance(tokens, int) and 0 <= tokens < 10**9 else None,
        seconds=_num(seconds),
        watts=_num(watts),
        tempC=_num(temp_c),
        warm=bool(warm),
        status=status if status in ALLOW_STATUS else "error",
    )
    rows = _load()
    rows.append(entry)
    _save(rows)
    return True


def _percentile(values, pct):
    if not values:
        return None
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, int(round((pct / 100.0) * (len(ordered) - 1)))))
    return round(ordered[idx], 1)


def summary():
    enabled = bool(vitals.preferences().get("observability"))
    rows = _load() if enabled else []
    total = len(rows)
    if not total:
        return dict(
            enabled=enabled,
            totalRuns=0,
            totalTokens=0,
            warmRate=0.0,
            errorRate=0.0,
            estimatedWh=0.0,
            models=[],
        )
    total_tokens = sum(r.get("tokens") or 0 for r in rows)
    warm_hits = sum(1 for r in rows if r.get("warm"))
    errors = sum(1 for r in rows if r.get("status") != "ok")
    wh = sum(
        (r["watts"] * r["seconds"]) / 3600.0
        for r in rows
        if r.get("watts") is not None and r.get("seconds") is not None
    )
    grouped = {}
    for r in rows:
        key = (r.get("modelTitle") or r.get("modelKey") or "unknown", r.get("device") or "")
        grouped.setdefault(key, []).append(r)
    models = []
    for (title, device), items in grouped.items():
        speeds = [i["tps"] for i in items if i.get("tps")]
        ttfts = [i["ttftMs"] for i in items if i.get("ttftMs") is not None]
        models.append(
            dict(
                title=title,
                device=device,
                runs=len(items),
                medianTps=round(statistics.median(speeds), 1) if speeds else None,
                p50Ttft=_percentile(ttfts, 50),
                p95Ttft=_percentile(ttfts, 95),
                warmRate=round(100.0 * sum(1 for i in items if i.get("warm")) / len(items), 1),
            )
        )
    models.sort(key=lambda m: -m["runs"])
    return dict(
        enabled=enabled,
        totalRuns=total,
        totalTokens=total_tokens,
        warmRate=round(100.0 * warm_hits / total, 1),
        errorRate=round(100.0 * errors / total, 1),
        estimatedWh=round(wh, 4),
        models=models[:12],
    )


def clear():
    _path().unlink(missing_ok=True)
    return summary()


def dispatch(req, notify=lambda _: None):
    action = req.get("action", "summary")
    if action == "summary":
        return summary()
    if action == "clear":
        return clear()
    if action == "toggle":
        val = "on" if req.get("enabled", not vitals.preferences().get("observability")) else "off"
        vitals.change("observability", val)
        return summary()
    raise ValueError("Unknown observability action")
