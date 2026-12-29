"""Explicit repeat runs, comparisons and local measurement exports."""

import csv
from datetime import datetime, timezone
import fcntl
import math
from pathlib import Path
from statistics import median
import subprocess
import tempfile

import catalog
import inventory
import routing
import telemetry
import workloads


def save(sample):
    state = catalog.state_dir()
    state.mkdir(parents=True, exist_ok=True, mode=0o700)
    with (state / "benchmarks.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        records = routing.history()
        import os
        uid = os.getenv("MODEL_SCOUT_QUEUE_JOB","")
        if uid:
            prior = next((r for r in records if r.get("queueId") == uid),None)
            if prior:
                return prior
            sample = dict(sample,queueId=uid)
        # Distinguish simultaneous completions on two devices without changing old timestamps.
        times = {row["at"] for row in records}
        while sample["at"] in times:
            sample["at"] = round(sample["at"] + 0.001, 3)
        catalog.save(state / "benchmarks.json", (records + [sample])[-250:])
    return sample


def summarize(samples):
    if not samples:
        raise ValueError("No complete measurements")
    result = dict(samples[-1])
    for key in ("machine", "device", "signature", "version", "key"):
        if len({s[key] for s in samples}) != 1:
            raise ValueError("Model or runtime changed during benchmark")
    for key in (
        "tps",
        "tokens",
        "ttft",
        "seconds",
        "load",
        "watts",
        "rss",
        "gpuBuffers",
        "temperature",
    ):
        readings = [s.get(key) for s in samples]
        if any(v is None for v in readings):
            if key in ("tps", "rss", "load"):
                raise ValueError("Incomplete benchmark reading")
            result[key] = None
        else:
            if not all(isinstance(v, (int, float)) and math.isfinite(v) and v >= 0 for v in readings):
                raise ValueError("Invalid benchmark reading")
            result[key] = (
                max(readings) if key in ("rss", "gpuBuffers", "temperature") else median(readings)
            )
    for key in ("correct", "exact", "checks"):
        result[key] = sum(s[key] for s in samples)
    speeds = [s["tps"] for s in samples]
    if min(speeds) <= 0:
        raise ValueError("Invalid benchmark speed")
    result.update(repeats=len(samples), minTps=min(speeds), maxTps=max(speeds))
    return result


def benchmark(request, notify):
    """Run the same local, fixed test sequentially. Publish only complete device groups."""
    import inference

    key = request.get("key")
    device = request.get("device", "Auto")
    repeats = request.get("repeats", 1)
    all_devices = request.get("allDevices", False)
    if (
        type(repeats) is not int
        or repeats not in (1, 3, 5)
        or type(all_devices) is not bool
        or not isinstance(key, str)
        or not key
        or device not in routing.DEVICES
    ):
        raise ValueError("Choose a model, a device and 1, 3 or 5 runs")
    models = inventory.discover()
    model = models.get(key)
    if not model or model.kind not in routing.TEXT or not model.complete:
        raise ValueError("Choose a complete local text model")
    notify("Checking available devices")
    hw = telemetry.overview()
    targets = routing.devices(model, hw) if all_devices else [device]
    if not targets:
        raise ValueError("No compatible runtime available")
    completed = []
    errors = []
    expected = None
    for target in targets:
        samples = []
        try:
            for index in range(repeats):
                if index or target != targets[0]:
                    import vitals
                    vitals.cooldown(hw,notify)
                    models = inventory.discover()
                    hw = telemetry.overview()
                with workloads.reserve(models, hw, "balanced", target, key) as (selected, chosen, _):
                    if expected and selected.signature != expected:
                        raise ValueError("Model changed · run again")
                    prefix = f"{chosen} · {index + 1}/{repeats} · "
                    notify(prefix + "Starting benchmark")
                    result = inference.run(
                        selected,
                        chosen,
                        hw,
                        "",
                        True,
                        notify=lambda message: notify(prefix + message),
                        persist=False,
                    )
                    expected = result["signature"]
                    target = chosen
                    samples.append(result)
            completed.append(save(summarize(samples)))
        except (ValueError, OSError, subprocess.SubprocessError) as exc:
            reason = str(exc) if isinstance(exc, ValueError) else "Worker or storage unavailable"
            if isinstance(exc, (TimeoutError, subprocess.TimeoutExpired)):
                reason = "Worker timed out"
            errors.append(target + " · " + reason)
    if not completed:
        raise ValueError(" · ".join(errors)[:200])
    return dict(
        completed[-1],
        comparedAt=completed[0]["at"] if len(completed) > 1 else 0,
        summary="   /   ".join(f"{s['device']} {s['tps']:.1f} tok/s" for s in completed),
        warning=" · ".join(errors)[:180],
    )


def safe_cell(value):
    if not isinstance(value, str):
        return value
    text = " ".join(value.split())
    return "'" + text if text.startswith(("=", "+", "-", "@")) else text


def export_csv():
    records = routing.history()
    if not records:
        raise ValueError("Run a benchmark first")
    folder = Path.home() / "Downloads"
    folder.mkdir(exist_ok=True)
    columns = {
        "title": "model",
        "quant": "quantization",
        "device": "device",
        "repeats": "runs",
        "tps": "tokens_per_second",
        "minTps": "min_tokens_per_second",
        "maxTps": "max_tokens_per_second",
        "tokens": "tokens",
        "ttft": "first_token_ms",
        "load": "load_s",
        "seconds": "generation_s",
        "rss": "peak_process_bytes",
        "gpuBuffers": "gpu_buffer_bytes",
        "watts": "battery_watts",
        "temperature": "peak_cpu_c",
        "correct": "correct",
        "exact": "exact",
        "checks": "checks",
    }
    with tempfile.NamedTemporaryFile(
        mode="w",
        encoding="utf-8",
        newline="",
        dir=folder,
        prefix="model-scout-benchmarks-",
        suffix=".csv",
        delete=False,
    ) as stream:
        writer = csv.writer(stream)
        writer.writerow(["time_utc", *columns.values()])
        for r in records:
            time = datetime.fromtimestamp(r["at"], timezone.utc).isoformat(timespec="seconds")
            row = dict(repeats=1, minTps=r["tps"], maxTps=r["tps"])
            row.update(r)
            writer.writerow([time, *[safe_cell(row.get(key)) for key in columns]])
    return "Saved ~/Downloads/" + Path(stream.name).name
