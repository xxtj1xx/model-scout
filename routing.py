"""One availability check and one ranking policy shared by the UI and the runner."""

import math
import re

import catalog
import hardware
import inventory
import local_models
import personal
from catalog import GIB

GOALS = (
    "balanced",
    "coding",
    "reasoning",
    "fastest",
    "battery",
    "private",
    "downloaded",
    "npu",
    "image",
    "vision",
    "speech",
    "transcribe",
    "music",
    "summarize",
)
TEXT = ("text", "vision", "npu")
DEVICES = ("Auto", "CPU", "GPU", "NPU")
BENCH_VERSION = 2


def hardware_key(hw, device):
    fields = [BENCH_VERSION, device, hw["sensors"]["cpu"]]
    if device == "NPU":
        fields.append(hw["local"]["device"]["name"])
    else:
        fields.append(hw["native"].get("version"))
    if device == "GPU":
        fields.extend([hw["gpu"], hw["native"]["gpu"]])
    if device in ("CPU", "GPU") and hw.get("coolMode"):
        fields.append("cool")
    if hw.get("stack"):fields.extend([hw["stack"],hw.get("mode")])
    return inventory.key_for(fields)


def estimates(model, hw):
    if model.kind in ("image", "music"):
        item = catalog.read(catalog.DATA / "media.json", {}).get(model.uid, {})
        recipe = dict(catalog.recipes()).get(item.get("recipe"))
        if recipe:
            cost = hardware.budget(hw, model.size, 0, recipe["variant"])
            return cost["host"], cost["device"]
    if model.npu:
        return local_models.bundle_info(model.npu)["ram"] * GIB, 0
    if model.kind in ("speech", "transcribe"):
        return (2 if model.kind == "speech" else 4) * GIB, 0
    # A single 4K context, batch scratch and a margin for variable KV layouts.
    total = hardware.native_bytes(model.resident(hw["native"]))
    return total, total if hw["unified"] else total - int(0.5 * GIB)


def devices(model, hw):
    native = hw["native"]
    if model.npu:
        if model.kind == "transcribe" and not hw["local"]["device"].get("whisper"):
            return []
        return ["NPU"] if hw["local"]["device"]["ready"] else []
    if model.kind in ("speech", "transcribe"):
        return ["CPU"] if any(x["key"] == model.key for x in hw["local"]["speech"]) else []
    if model.kind in ("image", "music"):
        return ["GPU"] if {"image": "sdcpp", "music": "acestep"}[model.kind] in hw["runtimes"] else []
    if model.kind not in TEXT or model.fmt != "GGUF":
        return []
    if model.kind == "vision" and not native["vision"]:
        return []
    result = []
    if native["cpu"]:
        result.append("CPU")
    if native["gpu"]:
        result.append("GPU")
    return result


def history():
    data = catalog.read(catalog.state_dir() / "benchmarks.json", [])
    if not isinstance(data, list):
        return []
    records = []
    for x in data[-250:]:
        if (
            not isinstance(x, dict)
            or x.get("version") != BENCH_VERSION
            or not all(isinstance(x.get(k), str) for k in ("key", "title", "signature", "machine"))
            or x.get("device") not in DEVICES[1:]
            or not all(
                isinstance(x.get(k), (float, int)) and math.isfinite(x[k]) and x[k] >= 0
                for k in ("tps", "load", "at", "rss", "correct", "checks", "exact")
            )
            or not all(
                x.get(k) is None
                or (isinstance(x[k], (int, float)) and math.isfinite(x[k]) and x[k] >= 0)
                for k in ("ttft", "watts", "gpuBuffers", "temperature", "seconds", "tokens")
            )
        ):
            continue
        repeats = x.get("repeats", 1)
        if (
            type(repeats) is not int
            or repeats not in (1, 3, 5)
            or x["at"] > 253402300799
            or not isinstance(x.get("quant", ""), str)
            or any(
                not isinstance(x.get(k), (int, float)) or not math.isfinite(x[k]) or x[k] < 0
                for k in ("minTps", "maxTps")
                if k in x or repeats > 1
            )
            or not x.get("minTps", x["tps"]) <= x["tps"] <= x.get("maxTps", x["tps"])
        ):
            continue
        records.append(x)
    return records


def latest(records, model, device, hw):
    machine = hardware_key(hw, device)
    for record in reversed(records):
        if (
            record.get("signature") == model.signature
            and record.get("machine") == machine
            and record.get("device") == device
            and record.get("version") == BENCH_VERSION
        ):
            return record


def runtime_gap(model, native):
    import model_files
    import runtime_health

    current = native.get("runtime")
    if not current or not model.arch:
        return ""
    if model_files.supports(model.arch, runtime_health.executable(current)) is not False:
        return ""
    for name in runtime_health.RUNTIMES:
        if name != current and model_files.supports(model.arch, runtime_health.executable(name)):
            return "Needs a newer runtime · switch to " + name + " in Work → Runtime"
    return "No installed llama.cpp supports this model type"


def capacity(model):
    """Parameters are the best size signal in the file. Unknown models get no credit."""
    return math.log2(1 + model.params / 1e9) if model.params else 0


def plan(model, device, hw, records):
    info = hw["sensors"]
    measured = latest(records, model, device, hw)
    host, gpu = estimates(model, hw)
    if device == "GPU" and not hw["unified"] and model.kind in TEXT:
        host = 2 * GIB
    if device != "GPU":
        gpu = 0
    reserve = min(4 * GIB, hw["total"] // 5)
    if measured:
        # Pages of a streamed lookup table count toward peak RSS but can be dropped at any time.
        if not (model.lazy and hw["native"].get("lazy")):
            host = max(host, measured.get("rss", 0) + (reserve if model.npu else 0))
        if device == "GPU":
            gpu = max(gpu, measured.get("gpuBuffers") or 0)
            if hw["unified"]:
                host = max(host, gpu)
    free = info["available"]
    available = hw["gpuFree"]
    if model.kind in TEXT and device == "GPU" and hw["native"].get("free") is not None:
        available = hw["native"]["free"]
    # OpenVINO bundle thresholds already include compilation and system headroom.
    if model.npu:
        reserve = 0
    reason = ""
    if model.issue or not model.complete:
        reason = model.issue or "Missing or truncated files"
    elif device in hw.get("busy", ()):
        reason = device + " already has an active test"
    elif device not in devices(model, hw):
        reason = "Runtime unavailable"
    elif (hw["native"].get("build")=="12359" and device in ("CPU","GPU") and
          any(p.role=="model" and p.path.name.lower().startswith("inkling-2-mini-") for p in model.parts)):
        reason = "Inkling needs a newer build · test pi-stack in Work → Runtime"
    elif device in ("CPU", "GPU") and (missing := runtime_gap(model, hw["native"])):
        reason = missing
    elif info["unplugged"] and info["battery"] is not None and info["battery"] <= 5:
        reason = "Connect power before running"
    elif max(info[k] or 0 for k in ("cpuTemp", "gpuTemp", "npuTemp")) >= 92 or info["throttle"]:
        reason = "Let the machine cool before running"
    elif hw.get("coolMode") and max(info[k] or 0 for k in ("cpuTemp", "gpuTemp", "npuTemp")) >= 78:
        reason = "Cool mode · wait for the temperature to fall below 78 °C"
    elif hw.get("limit") and max(info[k] or 0 for k in ("cpuTemp","gpuTemp","npuTemp")) >= hw["limit"]:
        reason=f"{hw['mode']} · cool below {hw['limit']} °C"
    elif host > hw["total"] - reserve:
        reason = "Above RAM budget"
    elif host > free - reserve:
        reason = "Free more RAM"
    elif gpu and not hw["unified"] and (available is None or gpu > available):
        reason = "Insufficient or unknown free VRAM"
    elif gpu and hw["unified"] and available is not None and gpu > available:
        reason = "Free more shared GPU memory"
    return dict(device=device, host=host, gpu=gpu, blocked=reason, measured=measured)


def match_goal(model, goal):
    if goal in ("image", "vision", "music", "speech", "transcribe", "npu"):
        return model.kind == goal
    return model.kind in TEXT


def score(model, run, goal, hw):
    """Higher is better. Never invent benchmark numbers for a new model."""
    measured = run["measured"] or {}
    device = run["device"]
    info = hw["sensors"]
    name = model.title.lower()
    code = bool(re.search("code|coder|starcoder|devstral|codestral|programming", name))
    think = bool(re.search(r"reason|think|deepseek|qwq|math|\br1\b|o[13]-", name))
    why = []
    value = 0.0
    speed = measured.get("tps") or 0
    delay = measured.get("ttft") or 0
    accuracy = measured.get("correct", 0) / max(1, measured.get("checks", 0))
    if goal == "fastest":
        if not speed:
            return None
        value = speed * 1000 - min(1, delay / 1000)
        why.append("Highest measured generation speed")
    else:
        if device == "GPU":
            value += 12
        elif device == "NPU":
            value += 10
        if hw.get("mode")=="Performance" and speed and goal not in ("battery","summarize"):
            value+=min(25,speed/3)
            why.append("Throughput priority")
        if hw.get("mode")=="Eco" and device=="NPU":value+=15
        if device=="GPU" and (info.get("gpuLoad") or 0)>85 and info.get("gpuActivity")!="GT awake":
            value-=20
            why.append("GPU under load")
        if device=="CPU" and (info.get("cpuLoad") or 0)>75:
            value-=25
            why.append("CPU under load")
        if goal == "transcribe" and model.key == "whisper" and not info["unplugged"]:
            value += 25
            why.append("Large speech model on AC power")
        if goal == "coding" and code:
            value += 24
            why.append("Coding model")
        if goal == "reasoning" and think:
            value += 24
            why.append("Reasoning family")
        if goal in ("coding", "reasoning"):
            # A much larger general model beats a small specialist.
            value += 15 * capacity(model)
        economical = (
            goal in ("battery", "summarize")
            or hw.get("coolMode")
            or info["hot"]
            or info["low"]
            or (info["unplugged"] and goal in ("balanced", "private", "downloaded"))
        )
        if economical:
            watts = measured.get("watts")
            if watts and speed and goal == "battery":
                # A rough whole-system sample. Avoid treating it as a device power meter.
                value += min(52, 32 * math.log1p(speed / watts))
                why.append(f"{watts:.1f} W on battery during test")
            elif device == "NPU":
                value += 36
                why.append("NPU preferred for low power")
            if goal == "summarize" and device == "NPU":
                value += 25
            value -= min(32, run["host"] / GIB * 2)
            if device == "GPU" and (info["hot"] or info["low"]):
                value -= 12
        else:
            # Mild preference for capacity with a good host margin.
            value += min(15, model.size / GIB * 1.5) + min(10, model.params / 4e9)
        if goal == "private":
            why.append("Runs offline on this machine")
        if goal == "downloaded":
            why.append("No download required")
        if goal == "summarize":
            why.append("Short text workflow")
        if measured:
            value += min(18, math.log1p(speed) * 4) + accuracy * 18 - (1 - accuracy) * 24
        if (
            goal in ("coding", "reasoning", "balanced", "private", "downloaded")
            and model.kind == "vision"
        ):
            value -= 9
        if "q4" in model.quant.lower():
            value += 3
        if run["host"] < info["available"] * 0.6:
            value += 4
    if (goal == "coding" and not code) or (goal == "reasoning" and not think):
        why.append(f"{model.params / 1e9:.0f}B general model" if model.params >= 1e10 else "General-purpose fallback")
    if speed:
        why.append(f"{speed:.1f} tok/s measured")
    if not why:
        why.append(
            "Available locally with memory to spare"
            if run["host"] < info["available"] * 0.6
            else "Fits available memory"
        )
    if hw.get("calibration") and goal != "fastest":
        import calibration
        setting = calibration.matched(model, device, hw)
        if setting:
            result = setting["selected"]
            value += 48
            why.insert(0, f'{setting["profile"]} · {result["tps"]:.1f} {result["unit"]} calibrated')
    return value, " · ".join(why)


def options(models, hw, records=None):
    records = history() if records is None else records
    import checkup
    saved = checkup.failures()
    result = {m.key: [plan(m, d, hw, records) for d in devices(m, hw)] for m in models.values()}
    if saved:
        for m in models.values():
            for run in result[m.key]:
                run["failed"] = checkup.failed(m, run["device"], hw, saved)
    return result


def billions(model):
    """Parameters from the file, or from a size in the name when the format has no header."""
    if model.params:
        return model.params / 1e9
    match = re.search(r"(?<![\w.])(\d+(?:\.\d+)?)\s?([bm])\b", model.title, re.I)
    return float(match[1]) / (1 if match[2].lower() == "b" else 1000) if match else 0


def worth(model, run):
    """Fitting is not enough to be suggested. An explicit choice skips this check."""
    if model.kind not in TEXT:
        return True
    measured = run["measured"] or {}
    checks = measured.get("checks", 0)
    return (not run.get("failed") and not 0 < billions(model) < 1
            and not (checks and measured["correct"] / checks < .34))


def ideal(hw):
    """The same machine, cool, plugged in and with other models closed."""
    sensors = dict(hw["sensors"], available=hw["total"], hot=False, low=False, unplugged=False, throttle=False,
                   cpuTemp=None, gpuTemp=None, npuTemp=None)
    native = dict(hw["native"])
    if native.get("free") is not None:
        native["free"] = native.get("capacity", native["free"])
    return dict(hw, sensors=sensors, native=native, gpuFree=hw["gpuRam"] or hw["gpuFree"], busy=())


def ranked(models, routes, hw, goal="balanced", device="Auto", key=None, preferences=None):
    if goal not in GOALS or device not in DEVICES:
        raise ValueError("Unknown route or workload")
    result = []
    if preferences is None:
        preferences = personal.profile(models)
    for model in models.values():
        if key and key != model.key:
            continue
        if not match_goal(model, goal) and not (
            key and goal == "balanced" and model.kind in ("speech", "transcribe")
        ):
            continue
        for run in routes[model.key]:
            if run["blocked"] or device not in ("Auto", run["device"]) or not (key or worth(model, run)):
                continue
            rank = score(model, run, goal, hw)
            if rank:
                value, why = rank
                if not key:
                    value, why = personal.adjust(preferences, goal, model.key, value, why)
                result.append(
                    (value, dict(key=model.key, why=why, device=run["device"], host=run["host"]))
                )
    ranked_items = [r for _, r in sorted(result, key=lambda entry: -entry[0])]
    default = preferences.get("defaults", {}).get(goal)
    if not key and default and ranked_items and ranked_items[0]["key"] != default:
        ranked_items[0]["why"] = "Default unavailable · " + ranked_items[0]["why"]
    return ranked_items


def suggestions(models, hw, routes, preferences=None):
    if preferences is None:
        preferences = personal.profile(models)
    return {
        d: {
            goal: next(iter(ranked(models, routes, hw, goal, d, preferences=preferences)), None)
            for goal in GOALS
        }
        for d in DEVICES
    }


def select(models, hw, goal, device, key=None):
    if key and key not in models:
        raise ValueError("Model no longer available · rescan Library")
    if (
        key
        and not match_goal(models[key], goal)
        and not (goal == "balanced" and models[key].kind in ("speech", "transcribe"))
    ):
        raise ValueError("Choose a model compatible with this task")
    routes = options(models, hw)
    picks = ranked(models, routes, hw, goal, device, key)
    if not picks:
        if key:
            for route in routes[key]:
                if route["blocked"] and device in ("Auto", route["device"]):
                    raise ValueError(route["blocked"])
        if goal == "fastest":
            raise ValueError("Run a benchmark first")
        raise ValueError("No compatible local model fits this selection")
    best = picks[0]
    return models[best["key"]], best["device"], best["why"]
