"""Optional OpenVINO GenAI and local speech adapters."""

import json
import os
import shutil
import subprocess as sp
import sys
import tempfile
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
import catalog
import volumes
from catalog import DATA, GIB

STACK = Path.home() / "Work/pi-model-stack"
NPU = STACK / "npu"
MODELS = catalog.read(catalog.ROOT / "npu-models.json", {})
RAM = {"0.6": 5, "1.7": 7, "4": 10}
NPU_SPEECH = catalog.read(catalog.ROOT / "npu-speech.json", {})
KOKORO = STACK / "runtimes/kokoro-venv/bin/python"
WHISPER = STACK / "runtimes/whisper.cpp/build/bin/whisper-cli"
AUDIO = STACK / "models/kokoro"
ASR = STACK / "models/whisper/ggml-large-v3-turbo.bin"


def bundles():
    return {**MODELS, **NPU_SPEECH}


def bundle_info(key):
    spec = bundles()[key]
    return dict(
        title=spec.get("title", f"Qwen3 {key}B"),
        kind=spec.get("kind", "npu"),
        ram=spec.get("ram", RAM.get(key)),
        quant=spec.get("quant", "INT4"),
    )


def runtime():
    python = NPU / ".venv/bin/python"
    env = dict(
        os.environ,
        OPENVINO_TELEMETRY_DISABLED="1",
        HF_HUB_OFFLINE="1",
        OMP_NUM_THREADS="2",
        OPENBLAS_NUM_THREADS="1",
    )
    if python.is_file():
        libs = list((NPU / ".venv/lib").glob("python*/site-packages/openvino/libs"))
        env["LD_LIBRARY_PATH"] = ":".join(map(str, [NPU / "local/usr/lib", *libs]))
    return str(python) if python.is_file() else sys.executable, env


def probe():
    nodes = list(Path("/sys/class/accel").glob("accel*"))
    name = "No NPU detected"
    for node in nodes:
        driver = (node / "device/driver").resolve().name
        if driver in ("intel_vpu", "ivpu", "amdxdna"):
            name = ("AMD XDNA" if driver == "amdxdna" else "Intel NPU") + " · runtime unavailable"
    python, env = runtime()
    try:
        code = """import openvino as ov, json
c = ov.Core()
device = next(d for d in c.available_devices if d.split('.')[0]=='NPU')
try:
    import openvino_genai as genai
except (ImportError,OSError):
    genai = None
print(json.dumps([c.get_property(device,'FULL_DEVICE_NAME'),hasattr(genai,'LLMPipeline'),hasattr(genai,'WhisperPipeline')]))"""
        result = sp.check_output(
            [python, "-I", "-c", code], env=env, timeout=12, stderr=sp.DEVNULL, text=True
        )
        name, ready, whisper = json.loads(result)
        return dict(
            name=name + (" · OpenVINO" if ready else " · GenAI missing"),
            ready=ready,
            whisper=bool(whisper and shutil.which("ffmpeg")),
        )
    except (OSError, sp.SubprocessError, ValueError):
        return dict(name=name, ready=False, whisper=False)


def complete(folder, files, allow_links=False):
    try:
        if not files or folder.is_symlink() or folder.parent.is_symlink():
            return False
        for name, size, _ in files:
            path = folder / name
            if path.is_symlink():
                if not allow_links or folder.parent.name != "snapshots":
                    return False
                if not path.resolve(strict=True).is_relative_to(folder.parent.parent.resolve()):
                    return False
            if not path.is_file() or path.stat().st_size != size:
                return False
        return True
    except (OSError, RuntimeError):
        return False


def hf_root():
    cache = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    home = Path(os.environ.get("HF_HOME") or cache / "huggingface")
    return Path(os.environ.get("HF_HUB_CACHE") or home / "hub")


def managed_location(spec,*,strict=False):
    folder=DATA/"npu"/spec["repo"].split("/")[1]
    key=next((key for key,item in bundles().items() if item==spec),None)
    return volumes.location("npu-"+key,folder,strict=strict) if key else folder


def pi_location(name):
    # The Pi stack can relocate a whole bundle to removable storage.
    # Keep individual files subject to the normal no-symlink checks.
    path = NPU / name
    if path.is_symlink():
        try:
            target = path.resolve(strict=True)
        except (RuntimeError, OSError):
            return path
        if target.name == name and target.parent.name == "npu":
            return target
    return path


def location(spec):
    name = spec["repo"].split("/")[1]
    target=managed_location(spec)
    if target!=DATA/"npu"/name:return target
    for folder in (
        target,
        pi_location(name),
        hf_root() / ("models--" + spec["repo"].replace("/", "--")) / "snapshots" / spec["sha"],
    ):
        if complete(folder, spec["files"], allow_links=True):
            return folder
    return DATA / "npu" / name


def inventory(free, device=None):
    if device is None:
        device = probe()
    options = []
    for key, spec in bundles().items():
        folder = location(spec)
        size = sum(f[1] for f in spec["files"])
        local = complete(folder, spec["files"], allow_links=True)
        info = bundle_info(key)
        enabled = device.get("whisper", False) if info["kind"] == "transcribe" else device["ready"]
        options.append(
            dict(
                key=key,
                title=info["title"] + " · " + info["quant"],
                size=size,
                local=local,
                kind=info["kind"],
                ram=info["ram"],
                fits=free >= info["ram"] * GIB,
                ready=enabled,
            )
        )
    options.sort(key=lambda x: (x["fits"], x["local"], x["ram"]), reverse=True)
    speech = []
    for key, title, files in [
        (
            "kokoro",
            "Kokoro 82M · Text to speech",
            [KOKORO, AUDIO / "kokoro-v1.0.onnx", AUDIO / "voices-v1.0.bin"],
        ),
        ("whisper", "Whisper Large v3 Turbo · Transcribe", [WHISPER, ASR]),
    ]:
        if all(f.is_file() for f in files):
            speech.append(dict(key=key, title=title, local=True, fits=True))
    return dict(device=device, models=options, speech=speech)


def install(key, download, *, repair=False):
    spec = bundles()[key]
    if (DATA/"removed"/("npu-"+key+".json")).exists():
        raise ValueError("Restore the earlier copy from Library storage first")
    files = spec["files"]
    folder = location(spec)
    if complete(folder, files, allow_links=True) and not repair:
        return "Already downloaded · ready in NPU"
    if folder != managed_location(spec,strict=True) or folder.parent.is_symlink() or folder.is_symlink():
        raise ValueError("External OpenVINO models are read-only")
    catalog.revision_info(spec["repo"], spec["sha"])
    folder.parent.mkdir(parents=True, exist_ok=True)
    download(
        folder,
        dict(files=files, size=sum(f[1] for f in files), label=bundle_info(key)["title"]),
        [(spec["repo"], spec["sha"])] * len(files),
    )
    return "Installed · ready in NPU"


def generate(folder, cache):
    from npu_worker import load_pipeline

    pipe, device = load_pipeline(folder, cache, True)
    if device == "CPU":
        print("[NPU compilation failed, using local CPU]")
    prompt = (
        "<|im_start|>user\n"
        + sys.stdin.read()
        + "<|im_end|>\n<|im_start|>assistant\n<think>\n\n</think>\n\n"
    )
    print(pipe.generate(prompt, max_new_tokens=512, do_sample=False, apply_chat_template=False))


def speak(folder, dest):
    import soundfile
    from kokoro_onnx import Kokoro

    engine = Kokoro(folder + "/kokoro-v1.0.onnx", folder + "/voices-v1.0.bin")
    samples, rate = engine.create(sys.stdin.read(), voice="af_heart", speed=1.0, lang="en-us")
    soundfile.write(dest, samples, rate)
    print("Saved " + dest)


def run(key, text, free, *, output=None):
    import engines

    if not text.strip() or len(text) > 3000:
        raise ValueError("Enter 1–3000 characters")
    env = dict(os.environ, OMP_NUM_THREADS="2")
    if key in MODELS:
        if free < RAM[key] * GIB:
            raise ValueError("Free more RAM before starting the NPU")
        spec = MODELS[key]
        folder = location(spec)
        for name, size, digest in spec["files"]:
            path = folder / name
            if not path.is_file() or path.stat().st_size != size or engines.digest(path) != digest:
                raise ValueError("Missing or damaged NPU file · " + name)
        python, env = runtime()
        cache = Path.home() / ".cache/model-scout/openvino" / spec["sha"]
        cache.mkdir(parents=True, exist_ok=True)
        cmd = [python, "-I", "-B", __file__, "generate", str(folder), str(cache)]
    elif key == "kokoro":
        target = Path.home() / "Music"
        target.mkdir(exist_ok=True)
        with tempfile.NamedTemporaryFile(
            dir=target, prefix="Scout-", suffix=".wav", delete=False
        ) as wav:
            dest = Path(wav.name)
        cmd = [KOKORO, "-I", "-B", __file__, "speak", AUDIO, dest]
    elif key == "whisper":
        source = Path(text.strip()).expanduser().resolve()
        if not source.is_file() or source.suffix.lower() not in (".wav", ".mp3", ".flac", ".ogg"):
            raise ValueError("Enter a local WAV, MP3, FLAC or OGG path")
        cmd = [WHISPER, "-m", ASR, "-f", source, "-nt", "-np", "-l", "auto"]
        text = ""
    else:
        raise ValueError("Unknown model")
    try:
        result = (output or sp.check_output)(
            cmd, input=text, env=env, text=True, stderr=sp.PIPE, timeout=300
        ).strip()
        if not result:
            if key == "kokoro":
                dest.unlink(missing_ok=True)
            raise ValueError("No speech detected · check the audio input")
        return result
    except KeyboardInterrupt:
        if key == "kokoro":
            dest.unlink(missing_ok=True)
        raise
    except (OSError, sp.SubprocessError) as exc:
        if key == "kokoro":
            dest.unlink(missing_ok=True)
        raise ValueError("Local inference failed · check runtime, input and available memory") from exc


if __name__ == "__main__":
    if sys.argv[1] == "generate":
        generate(*sys.argv[2:])
    elif sys.argv[1] == "speak":
        speak(*sys.argv[2:])
