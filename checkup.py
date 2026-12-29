"""Run every installed text model once. Record what works, how fast, and what fails."""
import fcntl
import time

import catalog
import experiments
import inventory
import routing
import telemetry
import vitals

MIN_BATTERY = 35
# These describe the moment, not the model, so they are never saved as a failure.
MOMENT = ("active test", "in use", "warm", "cool", "Free more", "free VRAM", "Connect power", "already has",
          "session is starting", "changed", "rescan", "Already running", "storage unavailable")


def store():
    return catalog.state_dir() / "checkup.json"


def failures():
    data = inventory.small_json(store(), {}, 2**20)
    return {k: v for k, v in data.items() if isinstance(v, dict) and all(
        isinstance(v.get(f), str) for f in ("signature", "machine", "reason"))
        and isinstance(v.get("at"), (int, float))}


def record(model, device, hw, reason):
    """An empty reason clears an earlier failure."""
    state = catalog.state_dir()
    state.mkdir(parents=True, exist_ok=True, mode=0o700)
    with (state / "checkup.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        saved = failures()
        saved.pop(model.key + "/" + device, None)
        if reason:
            saved[model.key + "/" + device] = dict(
                signature=model.signature, machine=routing.hardware_key(hw, device),
                reason=reason[:160], at=round(time.time(), 3))
        catalog.save(store(), dict(list(saved.items())[-500:]))


def failed(model, device, hw, saved):
    row = saved.get(model.key + "/" + device)
    if row and row["signature"] == model.signature and row["machine"] == routing.hardware_key(hw, device):
        return row["reason"]
    return ""


def verdict(routes):
    """One line per model: the fastest device that worked, or why none did."""
    good = [r for r in routes if r["measured"] and not r.get("failed")]
    if good:
        best = max(good, key=lambda r: r["measured"]["tps"])
        m = best["measured"]
        return dict(ok=m["correct"] * 2 >= m["checks"], device=best["device"], tps=m["tps"],
                    correct=m["correct"], checks=m["checks"], at=m["at"], reason="")
    bad = next((r for r in routes if r.get("failed")), None)
    return dict(ok=False, device=bad["device"], tps=0, reason=bad["failed"]) if bad else None


def testable(models):
    # Small files first: early results, and the machine warms up gradually.
    return sorted((m for m in models.values() if m.complete and m.kind in routing.TEXT and m.fmt in ("GGUF", "OpenVINO")),
                  key=lambda m: m.size)


def run(request, notify):
    again = request.get("again", False)
    keys = request.get("keys", [])
    if type(again) is not bool or not isinstance(keys, list) or not all(isinstance(k, str) for k in keys):
        raise ValueError("Invalid test request")
    models = inventory.discover()
    queue = [m for m in testable(models) if not keys or m.key in keys]
    done, broken, skipped, stopped = [], [], [], ""
    for number, model in enumerate(queue, 1):
        prefix = f"{number}/{len(queue)} · {model.title} · "
        notify(prefix + "Checking")
        hw = telemetry.overview()
        info = hw["sensors"]
        if info["unplugged"] and info["battery"] is not None and info["battery"] <= MIN_BATTERY:
            stopped = f"Stopped at {info['battery']}% battery · plug in to continue"
            break
        routes = routing.options({model.key: model}, hw)[model.key]
        if not again and verdict(routes):
            continue
        try:
            vitals.cooldown(hw, lambda text: notify(prefix + text), max_wait=300, margin=15)
        except ValueError as exc:
            stopped = str(exc)
            break
        # The machine has cooled since the routes were first judged. One brief spike is not a verdict.
        for _ in range(3):
            hw = telemetry.overview()
            routes = routing.options({model.key: model}, hw)[model.key]
            if not any("cool" in r["blocked"].lower() for r in routes):
                break
            time.sleep(5)
        order = sorted((r for r in routes if not r["blocked"]),
                       key=lambda r: ("NPU", "GPU", "CPU").index(r["device"]))
        if not order:
            skipped.append(dict(title=model.title, quant=model.quant,
                                reason=routes[0]["blocked"] if routes else "Runtime unavailable"))
            continue
        for route in order:
            device = route["device"]
            try:
                if route is not order[0]:
                    vitals.cooldown(hw, lambda text: notify(prefix + text), max_wait=300, margin=15)
                result = experiments.benchmark(dict(key=model.key, device=device), lambda text: notify(prefix + text))
            except ValueError as exc:
                reason = str(exc).removeprefix(device + " · ")
                if any(word in reason for word in MOMENT):
                    skipped.append(dict(title=model.title, quant=model.quant, reason=reason))
                    break
                record(model, device, hw, reason)
                last = dict(title=model.title, quant=model.quant, device=device, reason=reason)
                if route is order[-1]:
                    broken.append(last)
                continue
            record(model, device, hw, "")
            done.append(dict(title=model.title, quant=model.quant, device=device, tps=result["tps"],
                             correct=result["correct"], checks=result["checks"]))
            break
    return dict(done=done, failed=broken, skipped=skipped, stopped=stopped)


def dispatch(request, notify):
    return run(request, notify)
