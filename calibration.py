"""Opt-in calibration of installed models with a separate validation pair."""
import math
import os
import subprocess
import tempfile
import time
from pathlib import Path

import catalog
import inference
import insights
import inventory
import local_models
import personal
import routing
import telemetry
import vitals
import workloads

PROFILES = ("Fast", "Quiet", "Battery")
VALIDATE = [("What is 8 plus 15? Return only the integer.", "23"),
            ("Which is a color: chair, red, book? Reply with just the color.", "red")]
SPOKEN = ("Please bring the blue folder to the meeting on Friday.",
          "Remember to open the window before lunch.")


def identity(model, device, hw):
    stamps = []
    if model.npu:
        path = Path(local_models.runtime()[0])
        paths = [path, *path.parent.parent.glob("lib/python*/site-packages/openvino*/__init__.py")]
    elif model.kind == "transcribe":
        paths = [local_models.WHISPER]
    else:
        paths = []
    for p in paths:
        if p.is_file():
            stamps.append(inventory.fingerprint(p))
    return inventory.key_for([model.signature, routing.hardware_key(hw, device),
                              hw["native"].get("stamp"), stamps, hw.get("total")])


def baseline(hw, device):
    return dict(context=hw.get("context", 4096), kvCache=hw.get("kvCache", "f16"),
                threads=hw.get("threads", 4), gpuLayers=99 if device == "GPU" else 0,
                speculative=False, cores="")


def efficient_cores(root=Path("/sys/devices/system/cpu")):
    """The four fastest cores below the top tier, as "4-7". Empty when every core is alike.

    With the model on the GPU the CPU only feeds it. Slower cores do that with less heat,
    which leaves more of a laptop's shared power budget to the GPU.
    """
    speeds = {}
    for path in root.glob("cpu[0-9]*/cpufreq/cpuinfo_max_freq"):
        try:
            speeds[int(path.parent.parent.name[3:])] = int(path.read_text())
        except (OSError, ValueError):
            return ""
    lower = sorted({v for v in speeds.values() if v < .9 * max(speeds.values())}, reverse=True) if speeds else []
    for tier in lower:
        cores = sorted(k for k, v in speeds.items() if v == tier)
        for first in cores:
            if all(first + n in cores for n in range(4)):
                return f"{first}-{first + 3}"
    return ""


def candidates(hw, model, device):
    default = baseline(hw, device)
    if device == "NPU" or model.kind == "transcribe":
        return [default]
    max_threads = min(2 if hw.get("coolMode") else 6, max(1, (os.cpu_count() or 2)//2))
    variants = [default, dict(default, threads=min(2, max_threads)),
                dict(default, threads=max_threads),
                dict(default, kvCache="q8_0", context=8192 if default["context"] == 4096 else 4096),
                dict(default, kvCache="q4_0", context=4096, threads=min(2, max_threads))]
    if device == "GPU":
        variants.append(dict(default, gpuLayers=12, kvCache="q8_0"))
        native = hw.get("native", {})
        draft = bool(getattr(model, "mtp", False) and native.get("mtp"))
        cores = efficient_cores() if native.get("cpuRange") else ""
        if draft:
            variants.append(dict(default, speculative=True))
        if cores:
            variants.append(dict(default, cores=cores, threads=min(4, max_threads)))
        if draft or cores:
            variants.append(dict(default, kvCache="q8_0", speculative=draft, cores=cores,
                                 threads=min(4, max_threads)))
    rows = []
    for cfg in variants:
        cfg["context"] = insights.effective_context(model, device, dict(hw, **cfg))
        if cfg not in rows:
            rows.append(cfg)
    return rows


def merit(row, profile):
    # AC charge rate is not machine power. Use speed and memory only when watts are unknown.
    speed = row["tps"] / (1 + (row.get("ttft") or 0)/3000)
    if profile == "Battery" and row.get("watts"):
        return speed / max(.1, row["watts"])
    if profile == "Fast":
        return speed
    return speed / (1 + .12*row["config"]["threads"] + (row["rss"] / catalog.GIB)*.055
                    + max(0,(row.get("temperature") or 0)-55)*.035)


def _spoken(model, device, hw, texts):
    import voice_assistant
    import re
    with tempfile.TemporaryDirectory(prefix="scout-speech-") as folder:
        sample = Path(folder) / "sample.wav"
        voice_assistant._synthesize_wav(texts[0], sample, dict(os.environ, OMP_NUM_THREADS="2"))
        start = time.monotonic()
        text = inference.run(model,device,hw,str(sample))["text"]
        elapsed = max(time.monotonic()-start, .001)
        words = re.findall("[a-z]+", text.lower())
        expected = re.findall("[a-z]+", texts[0].lower())
        return dict(tps=round(len(words)/elapsed,2), unit="words/s", ttft=None, load=None,
                    rss=0, gpuBuffers=None, correct=sum(w in words for w in expected),
                    checks=len(expected), seconds=round(elapsed,3))


def trial(model, device, hw, config, validation=False):
    hw = dict(hw, **{"speculative": False, "cores": "", **config, "calibrating": True})
    before = telemetry.power()
    if model.kind == "transcribe":
        metrics = _spoken(model, device, hw, [SPOKEN[int(validation)]])
    else:
        checks = VALIDATE if validation else inference.CHECKS
        prompt = "List six tips for packing for a weekend trip." if validation else inference.STANDARD
        batch = [(prompt, 64)] + [(q, 32) for q, _ in checks]
        answers, load, rss = (inference.npu(model, batch) if device == "NPU"
                              else inference.llama(model, hw, device, batch))
        metrics = dict(tps=answers[0]["tps"], unit="tok/s", ttft=answers[0].get("ttft"), load=load, rss=rss,
                       gpuBuffers=answers[0].get("gpuBuffers"), seconds=answers[0].get("seconds"),
                       correct=sum(inference.answer_correct(a["text"], check[1]) for a,check in zip(answers[1:], checks)),
                       checks=len(checks))
    if not metrics["tps"] or not math.isfinite(metrics["tps"]) or metrics["tps"] <= 0:
        raise ValueError("No valid throughput measurement")
    after = telemetry.power()
    watts = None
    if all(r["unplugged"] and r.get("watts") for r in [before, after]):
        watts = round((before["watts"]+after["watts"])/2,2)
    return dict(metrics, device=device, config=config, watts=watts,
                temperature=vitals.hottest(telemetry.temperatures()) or None)


def choose(rows, profile):
    if not rows:
        raise ValueError("No measured candidates")
    best = max(r["correct"]/r["checks"] for r in rows)
    viable = [r for r in rows if r["correct"]/r["checks"] == best]
    if profile == "Battery" and not all(r["watts"] for r in viable):
        profile = "Quiet"
    return max(viable, key=lambda r: merit(r, profile))


def run(req, notify=lambda _:None):
    models = inventory.discover()
    model = models.get(req.get("model"))
    profile = req.get("profile", "Fast")
    if not model or not model.complete or model.kind not in (*routing.TEXT,"transcribe") or profile not in PROFILES:
        raise ValueError("Choose a complete local chat or transcription model and a profile")
    hw = telemetry.overview()
    targets = routing.devices(model, hw)
    device = req.get("device","Auto")
    if device != "Auto":
        targets = [d for d in targets if d == device]
    if not targets:
        raise ValueError("No supported device for this model")
    if not model.verified:
        notify("Verifying weights")
        inventory.verify(model)
    signature = model.signature
    rows, errors = [], []
    baselines = {}
    failed_baselines = set()
    fingerprints = {}

    def measure(dev, cfg, validation=False):
        nonlocal hw
        if rows:
            vitals.cooldown(hw, notify)
        hw = dict(telemetry.overview(), calibrating=True)
        if hw["sensors"].get("low"):
            raise ValueError("Connect power before calibrating")
        if model.signature != signature or identity(model, dev, hw) != fingerprints[dev]:
            raise ValueError("Weights or runtime changed during calibration")
        if dev != "NPU" and model.kind != "transcribe":
            if insights.effective_context(model,dev,dict(hw, **cfg)) < cfg["context"]:
                raise ValueError("Memory pressure · context no longer fits")
        target = "transcribe" if model.kind == "transcribe" else "balanced"
        with workloads.reserve(models, hw, target, dev, model.key):
            return trial(model, dev, hw, cfg, validation)

    plans = [(dev, cfg) for dev in targets for cfg in candidates(hw,model,dev)]
    for dev in targets:
        fingerprints[dev] = identity(model,dev,hw)
    for index,(dev,cfg) in enumerate(plans):
        notify(f"{dev} · configuration {index+1}/{len(plans)}")
        try:
            result = measure(dev,cfg)
            rows.append(result)
            if dev not in failed_baselines:
                baselines.setdefault(dev, result)
        except (ValueError, OSError, subprocess.SubprocessError) as exc:
            if dev not in baselines:
                failed_baselines.add(dev)
            errors.append(dev+" · "+str(exc)[:110])
    if not rows:
        raise ValueError(errors[0] if errors else "Calibration unavailable")
    winner = choose(rows, profile)
    # Validate against the machine's normal route and settings without training on those answers.
    default_device = routing.select(models,dict(hw, calibrating=True),
                                    "transcribe" if model.kind=="transcribe" else "balanced",
                                    device, model.key)[1]
    if default_device not in baselines:
        raise ValueError("The default route did not complete. Retest before using this profile.")
    default = baselines[default_device]
    notify("Validating the default on new prompts")
    before = measure(default_device, default["config"], True)
    if winner is default:
        after = before
    else:
        notify("Validating selected settings on new prompts")
        after = measure(winner["device"], winner["config"], True)
    comparison = "Quiet" if profile == "Battery" and not (before["watts"] and after["watts"]) else profile
    fallback = (after["correct"] < before["correct"] or
                (after["correct"] == before["correct"] and merit(after, comparison) < merit(before, comparison)))
    if fallback:
        winner = default
    entry = dict(model=model.key,title=model.title,profile=profile,at=int(time.time()),
                 fingerprint=fingerprints[winner["device"]],device=winner["device"],selected=winner,
                 default=before,candidate=after,fallback=fallback,errors=errors,rows=rows)
    with personal.edit("calibration") as data:
        data["runs"] = ([r for r in data.get("runs",[]) if (r["model"],r["profile"])!=(model.key,profile)]
                        + [entry])[-48:]
    return dict(report=entry, message="Default retained after validation" if fallback else "Calibration saved")


def active():
    data = personal.load("calibration")
    profile = data.get("active","Off")
    if profile not in PROFILES:
        return {}
    return {r["model"]:dict(profile=profile,fingerprint=r["fingerprint"],selected=r["selected"])
            for r in data.get("runs",[]) if r["profile"] == profile}


def matched(model, device, hw):
    if hw.get("calibrating"):
        return None
    entry = hw.get("calibration",{}).get(model.key)
    if not entry or entry["selected"]["device"] != device or entry["fingerprint"] != identity(model,device,hw):
        return None
    row = entry["selected"]
    cfg = row["config"]
    if (cfg["context"] not in vitals.CONTEXTS or cfg["kvCache"] not in vitals.KV_CACHES
            or cfg["threads"] not in range(1,7) or cfg["gpuLayers"] not in (0,12,99)
            or type(cfg.get("speculative", False)) is not bool
            or cfg.get("cores", "") not in ("", efficient_cores())):
        return None
    if model.kind in routing.TEXT and device != "NPU":
        if insights.effective_context(model,device,dict(hw,**cfg)) < cfg["context"]:
            return None
    return entry


def apply(model, device, hw):
    match = matched(model, device, hw)
    return dict(hw, **match["selected"]["config"]) if match else hw


def dispatch(req,notify=lambda _:None):
    action = req.get("action","list")
    if action == "run":
        return run(req,notify)
    if action == "activate":
        profile = req.get("profile")
        if profile not in (*PROFILES, "Off"):
            raise ValueError("Unknown tuning profile")
        with personal.edit("calibration") as data:
            if profile != "Off" and not any(r["profile"] == profile for r in data.get("runs",[])):
                raise ValueError("Calibrate this profile first")
            data["active"] = profile
    elif action != "list":
        raise ValueError("Unknown calibration action")
    data = personal.load("calibration")
    models = inventory.discover()
    hw = telemetry.overview(display=True)
    for r in data.get("runs",[]):
        model = models.get(r["model"])
        r["stale"] = not (model and model.complete and r["fingerprint"]==identity(model,r["device"],hw))
    return dict(active=data.get("active","Off"), runs=data.get("runs",[])[::-1])
