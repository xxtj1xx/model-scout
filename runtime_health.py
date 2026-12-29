"""Local feature probes and reversible, tested runtime selections."""
import os
import shutil
import time
from pathlib import Path

import catalog
import inventory
import personal

# This is deliberately a closed list. A request can never supply a command or path.
RUNTIMES = ("system", "pi-stack")
DEVICES = ("CPU", "GPU", "NPU")


def executable(runtime=None):
    if runtime is None:
        runtime = inventory.small_json(catalog.state_dir() / "runtime.json", {}).get("active", "system")
    if runtime == "system":
        return shutil.which("llama-server")
    if runtime == "pi-stack":
        import local_models
        path = local_models.STACK / "runtimes/llama-b13494/llama-server"
        if path.is_file() and os.access(path, os.X_OK):
            return str(path)
    return None


def _features(hw, sandbox, trainer):
    native, local = hw["native"], hw["local"]
    npu = local["device"]
    speech = {row["key"] for row in local["speech"] if row.get("local")}
    result = []

    def add(name, ok, ready, remedy):
        result.append(dict(name=name, ready=bool(ok), detail=ready if ok else remedy))

    version = native.get("version", "")
    if native.get("build") and native["build"]!=version:
        version += " · build " + native["build"]
    add("CPU inference", native["cpu"], "llama.cpp " + version,
        "Install an offline-capable llama-server or switch runtime")
    add("GPU inference", native["gpu"], native["gpu"], "Check device access and the GPU backend under Hardware")
    add("NPU inference", npu.get("ready"), npu["name"], npu["name"] + " · check OpenVINO GenAI and device access")
    add("Vision", native["vision"], "Requires matching projector weights", "Select a llama-server build with --mmproj")
    add("Transcription", shutil.which("ffmpeg") and ("whisper" in speech or (
        npu.get("whisper") and any(x.get("local") and x["kind"] == "transcribe" for x in local["models"]))),
        "Whisper and FFmpeg available", "Install FFmpeg and a local Whisper model")
    add("Speech", "kokoro" in speech and shutil.which("pw-play"), "Kokoro and PipeWire available",
        "Install Kokoro, its voices and pw-play")
    add("Isolated tests", sandbox["status"] == "pass", sandbox["detail"], "Enable Bubblewrap user namespaces")
    add("LoRA CLI", trainer, "Adapter export and rank flags detected",
        "llama-finetune requires --lora-out, --lora-r and --epochs")
    return result


def inspect():
    import doctor
    import routing
    import telemetry
    import training_lab
    import maintenance

    hw = telemetry.overview()
    models = inventory.discover()
    routes = routing.options(models, hw)
    files = []
    for m in models.values():
        rows = routes[m.key]
        reasons = [r["device"] + " · " + r["blocked"] for r in rows if r["blocked"]]
        available = [r["device"] for r in rows if not r["blocked"]]
        if not rows:
            if not m.complete:
                reasons = [m.issue or "Incomplete files"]
            elif m.kind in ("embedding", "reranker"):
                if hw["native"]["cpu"] and m.fmt == "GGUF":
                    available = ["CPU · " + m.kind]
                else:
                    reasons = ["Auxiliary GGUF runtime unavailable"]
            elif m.fmt not in ("GGUF", "OpenVINO", "ONNX", "GGML") and m.kind not in ("image","music"):
                reasons = ["Unsupported model format · " + m.fmt]
            else:
                reasons = ["Required device or runtime unavailable"]
        files.append(dict(key=m.key, title=m.title, ready=bool(available), devices=available,
                          detail=" · ".join(available + reasons)))
    state = personal.load("runtime")
    active = state.get("active", "system")
    choices = [name for name in RUNTIMES if executable(name)]
    return dict(active=active, choices=choices, features=_features(hw, doctor._check_bwrap(), training_lab._trainer()),
                snapshots=list(state.get("good", {}).values()), models=files,
                fixes=maintenance.runtime_fixes(hw), canUndo=bool(state.get("undo")))


def _config():
    import vitals
    prefs = vitals.preferences()
    return dict(runtime=personal.load("runtime").get("active", "system"),
                context=prefs["context"], kvCache=prefs["kvCache"], speculative=prefs["speculative"])


def _record(model, device, hw):
    if device not in DEVICES:
        raise ValueError("Unknown device")
    config = _config()
    if device != "NPU":
        config.update(runtime=hw["native"].get("runtime", config["runtime"]),
                      stamp=hw["native"].get("stamp", ""))
    return dict(config, device=device, model=model.key, title=model.title, signature=model.signature,
                at=int(time.time()), stack=hw.get("stack", ""))


def verify(req, notify):
    import inference
    import telemetry
    import workloads
    import vitals

    device = req.get("device", "CPU")
    if device not in DEVICES:
        raise ValueError("Select CPU, GPU or NPU")
    models = inventory.discover()
    key = req.get("model", "")
    if key and key not in models:
        raise ValueError("Select an installed model")
    runtime = req.get("runtime") or _config()["runtime"]
    if runtime not in RUNTIMES:
        raise ValueError("Unknown runtime")
    hw = dict(telemetry.overview())
    if device != "NPU":
        hw["native"] = telemetry.native(runtime)
        hw["stack"] = vitals.hardware_id(hw["native"])
    hw["calibrating"] = True
    hw["speculative"] = False
    with workloads.reserve(models, hw, "balanced", device, key) as (model, chosen, _):
        if model.kind not in ("text", "vision", "npu"):
            raise ValueError("Select a local chat model")
        answer = inference.run(model, chosen, hw, "Reply with just OK.", limit=24, notify=notify)
        if answer.get("fallback_device"):
            raise ValueError("Device fallback cannot verify the requested runtime")
        if not answer.get("text", "").strip():
            raise ValueError("The runtime returned no text")
        entry = _record(model, chosen, hw)
        entry["speculative"] = False
    with personal.edit("runtime") as state:
        state.setdefault("good", {})[device] = entry
    return dict(verified=entry, message=f"Verified {entry['title']} on {chosen}")


def _apply(config, undo):
    import telemetry
    import vitals
    runtime = config["runtime"]
    if runtime not in RUNTIMES or config["context"] not in vitals.CONTEXTS or config["kvCache"] not in vitals.KV_CACHES:
        raise ValueError("Invalid runtime configuration")
    if config.get("device") != "NPU":
        native = telemetry.native(runtime)
        if not native["cpu"] or (config.get("device") == "GPU" and not native["gpu"]):
            raise ValueError("Runtime is unavailable · check Hardware")
        if config.get("stamp") and config["stamp"] != native.get("stamp"):
            raise ValueError("Runtime changed on disk · verify again before applying")
    else:
        import local_models
        if not local_models.probe()["ready"]:
            raise ValueError("NPU unavailable")
    previous = _config()
    with personal.edit("runtime") as state:
        with personal.edit("tuning") as tuning:
            for key in ("context", "kvCache", "speculative"):
                tuning[key] = config[key]
        if config.get("device") != "NPU":
            state["active"] = runtime
        if undo:
            state.pop("undo", None)
        else:
            state["undo"] = previous
    return dict(message="Restored previous settings" if undo else "Applied verified settings", settings=_config())


def dispatch(req, notify=lambda _: None):
    action = req.get("action", "inspect")
    if action == "inspect":
        notify("Checking devices, sandbox and model compatibility")
        return inspect()
    if action == "verify":
        return verify(req, notify)
    if action in ("restore", "undo"):
        state = personal.load("runtime")
        undo = action == "undo"
        config = state.get("undo") if undo else state.get("good", {}).get(req.get("device"))
        if not config:
            raise ValueError("No tested configuration for this device")
        if not undo:
            model = inventory.discover().get(config["model"])
            if not model or not model.complete or model.signature != config["signature"]:
                raise ValueError("Model changed · verify again")
        return _apply(config, undo)
    raise ValueError("Unknown runtime action")
