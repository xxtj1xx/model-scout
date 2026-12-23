"""Single-use local workers. No prompts in process lists, logs or saved benchmarks."""

import base64
import fcntl
import http.client
import json
import math
import os
import re
import secrets
import signal
import socket
import subprocess as sp
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

import catalog
import inventory
import local_models
import routing
import telemetry
import workloads

STANDARD = (
    "Make a numbered list of five short practical steps to organize a desk. Use at least 50 words."
)
CHECKS = [
    ("Calculate 17 times 3, plus 4. Reply with only the number.", "55"),
    ("Which is not a fruit: pear, plum, spoon? Return just the odd word.", "spoon"),
    ("Return only the word 'stressed' with the letters in reverse order.", "desserts"),
]
MAX_TEXT = 12000


def batch(prompt, benchmark):
    return ([(STANDARD, 64)] + [(q, 48) for q, _ in CHECKS]) if benchmark else [(prompt, 512)]


def answer_matches(text, expected):
    return text.strip().lower().strip(" \t\n.!\"'\x60*") == expected


def answer_correct(text, expected):
    # Grade the stated conclusion, separately from exact-format compliance.
    # Do not accept a mention elsewhere, a number within another number, or a negation.
    line = re.split(r"[.!?\n]", text.strip().lower(), maxsplit=1)[0]
    words = re.findall(r"-?\w+", line)
    return (
        bool(words)
        and words[-1] == expected
        and not any(x in words for x in ("not", "never", "isnt", "isn", "incorrect", "wrong"))
    )


def peak(pid):
    value = re.search(r"VmHWM:\s*(\d+)", telemetry.read(Path(f"/proc/{pid}/status")))
    return int(value[1]) * 1024 if value else 0


def stopped(*_):
    raise KeyboardInterrupt


@contextmanager
def owned_process(cmd, env, *, stdin=None, stdout=None, stderr=None):
    previous = signal.signal(signal.SIGTERM, stopped)
    try:
        with sp.Popen(
            cmd,
            env=env,
            stdin=stdin or sp.DEVNULL,
            stdout=stdout or sp.DEVNULL,
            stderr=stderr or sp.DEVNULL,
        ) as worker:
            try:
                yield worker
            finally:
                if worker.poll() is None:
                    worker.terminate()
                    try:
                        worker.wait(timeout=6)
                    except sp.TimeoutExpired:
                        worker.kill()
                        worker.wait()
    finally:
        signal.signal(signal.SIGTERM, previous)


class LocalConnection(http.client.HTTPConnection):
    def __init__(self, addr, timeout):
        self.addr = addr
        super().__init__("127.0.0.1", addr if isinstance(addr, int) else 80, timeout=timeout)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()

    def connect(self):
        if isinstance(self.addr, int):
            return super().connect()
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self.addr)


def image_input(path):
    file = Path(path).expanduser()
    if not inventory.normal(file) or file.stat().st_size > 8 * 1024**2:
        raise ValueError("Choose a local PNG or JPEG up to 8 MiB")
    data = file.read_bytes()
    mime = (
        "image/png"
        if data.startswith(b"\x89PNG\r\n\x1a\n")
        else "image/jpeg"
        if data.startswith(b"\xff\xd8\xff")
        else None
    )
    if not mime:
        raise ValueError("Expected PNG or JPEG data")
    return "data:" + mime + ";base64," + base64.b64encode(data).decode()


def server_command(model, device, hw, folder, vision):
    native = hw["native"]
    if native["unix"]:
        addr = str(folder / "scout.sock")
        binding = ["--host", addr]
    else:
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            addr = s.getsockname()[1]
        binding = ["--host", "127.0.0.1", "--port", str(addr)]
    # HF snapshots resolve shard links to digest-named blobs. Recreate just the
    # conventional shard names in the private session so llama.cpp finds all parts.
    weights = [p.path for p in model.parts if p.role == "model"]
    main = weights[0]
    if len(weights) > 1 and not inventory.SPLIT.search(main.name):
        for i, path in enumerate(weights, 1):
            alias = folder / f"model-{i:05}-of-{len(weights):05}.gguf"
            alias.symlink_to(path)
            if i == 1:
                main = alias
    secret = secrets.token_hex(32)
    auth = folder / "session"
    auth.write_text(secret + "\n")
    cmd = [
        "llama-server",
        *binding,
        "--api-key-file",
        str(auth),
        "--offline",
        "--no-webui",
        "--model",
        str(main),
        "--alias",
        "scout-local",
        "--ctx-size",
        "4096",
        "--verbosity",
        "4",
        "--log-colors",
        "off",
        "--parallel",
        "1",
        "--threads",
        str(min(6, max(1, (os.cpu_count() or 2) // 2))),
        "--jinja",
    ]
    if native.get("reasoning"):
        cmd.extend(["--reasoning", "off"])
    if device == "CPU":
        cmd.extend(["--device", "none", "--gpu-layers", "0"])
    elif device == "GPU" and native["gpu"]:
        cmd.extend(["--device", native["gpu"], "--gpu-layers", "99"])
    else:
        raise ValueError("Requested runtime unavailable")
    if vision:
        projector = next((p.path for p in model.parts if p.role == "projector"), None)
        if not projector:
            raise ValueError("A matching projector is required")
        cmd.extend(["--mmproj", str(projector)])
        if device == "CPU":
            cmd.append("--no-mmproj-offload")
    return cmd, addr, secret


def ready(addr, secret, worker):
    end = time.monotonic() + 150
    while time.monotonic() < end:
        if worker.poll() is not None:
            raise ValueError("llama.cpp could not load this model · check model format and free memory")
        try:
            with LocalConnection(addr, 1) as c:
                c.request("GET", "/v1/models")
                res = c.getresponse()
                res.read(8192)
                if res.status == 503:
                    time.sleep(0.15)
                    continue
                if res.status not in (401, 403):
                    raise ValueError("Session authentication unavailable")
            with LocalConnection(addr, 2) as c:
                c.request("GET", "/v1/models", headers={"Authorization": "Bearer " + secret})
                res = c.getresponse()
                if res.status == 200 and any(
                    m.get("id") == "scout-local" for m in json.loads(res.read(65536)).get("data", [])
                ):
                    return
        except (OSError, http.client.HTTPException):
            pass
        time.sleep(0.15)
    raise ValueError("Model load timed out")


def ask(addr, secret, text, limit, picture="", stream=None):
    content = text
    if picture:
        content = [{"type": "text", "text": text}, {"type": "image_url", "image_url": {"url": picture}}]
    body = dict(
        model="scout-local",
        messages=[dict(role="user", content=content)],
        stream=True,
        stream_options={"include_usage": True},
        temperature=0,
        max_tokens=limit,
        chat_template_kwargs={"enable_thinking": False},
    )
    parts = []
    tokens = 0
    first = None
    rate = None
    with LocalConnection(addr, 100) as c:
        start = time.monotonic()
        c.request(
            "POST",
            "/v1/chat/completions",
            json.dumps(body),
            {"Authorization": "Bearer " + secret, "Content-Type": "application/json"},
        )
        res = c.getresponse()
        if res.status != 200:
            raise ValueError("Model rejected the input · try a shorter prompt or a smaller image")
        for _ in range(4096):
            raw = res.readline(128 * 1024)
            if time.monotonic() - start > 300:
                raise ValueError("Local generation timed out")
            if not raw or raw.strip() == b"data: [DONE]":
                break
            if not raw.startswith(b"data:"):
                continue
            obj = json.loads(raw[5:])
            timings = obj.get("timings") or {}
            tokens = (
                (obj.get("usage") or {}).get("completion_tokens")
                or timings.get("predicted_n")
                or tokens
            )
            rate = timings.get("predicted_per_second") or rate
            for choice in obj.get("choices", []):
                piece = choice.get("delta", {}).get("content")
                if piece:
                    first = first or time.monotonic()
                    parts.append(piece)
                    if stream:
                        stream(piece)
        end = time.monotonic()
    text = "".join(parts).strip()
    if not text or first is None:
        raise ValueError("No visible answer · check the model's chat template")
    if not rate and tokens > 1 and end > first:
        rate = (tokens - 1) / (end - first)
    return dict(
        text=text[:MAX_TEXT],
        tokens=tokens or None,
        tps=round(rate, 2) if rate else None,
        ttft=round((first - start) * 1000),
        seconds=round(end - start, 3),
    )


def llama(model, hw, device, prompts, picture="", stream=None):
    with tempfile.TemporaryDirectory(prefix="ms-", dir="/tmp") as scratch:
        cmd, addr, secret = server_command(model, device, hw, Path(scratch), bool(picture))
        env = {k: v for k, v in os.environ.items() if not k.startswith(("LLAMA_", "HF_"))}
        env.update(HF_HUB_OFFLINE="1", OMP_NUM_THREADS="2")
        start = time.monotonic()
        with (
            tempfile.TemporaryFile(dir=scratch) as log,
            owned_process(cmd, env, stderr=log, stdout=log) as worker,
        ):
            ready(addr, secret, worker)
            buffers = None
            if device == "GPU":
                data = os.pread(log.fileno(), 2**20, 0)
                sizes = re.findall(
                    rb"(?:Vulkan|CUDA|ROCm|HIP|SYCL)\d+\s+(?:model|KV|compute) buffer size\s*=\s*([0-9.]+) MiB",
                    data,
                )
                if sizes:
                    buffers = round(sum(float(size) for size in sizes) * 1024**2)
                if not re.search(
                    rb"offload(?:ed|ing)\s+[1-9]\d*(?:/\d+)?\s+(?:repeating )?layers", data, re.I
                ):
                    raise ValueError("Could not confirm GPU offload · try CPU")
            # Stop keeping even temporary startup logs before the user's prompt.
            os.ftruncate(log.fileno(), 0)
            elapsed = time.monotonic() - start
            answers = [ask(addr, secret, text, limit, picture, stream) for text, limit in prompts]
            answers[0]["gpuBuffers"] = buffers
            return answers, round(elapsed, 2), peak(worker.pid)


def npu(model, prompts):
    python, env = local_models.runtime()
    spec = local_models.bundles()[model.npu]
    cache = Path.home() / ".cache/model-scout/openvino" / spec["sha"]
    cache.mkdir(parents=True, exist_ok=True, mode=0o700)
    cmd = [
        python,
        "-I",
        "-B",
        str(catalog.ROOT / "npu_worker.py"),
        str(local_models.location(spec)),
        str(cache),
    ]
    with owned_process(cmd, env, stdin=sp.PIPE, stdout=sp.PIPE) as worker:
        data, _ = worker.communicate(json.dumps(prompts, ensure_ascii=False).encode(), timeout=360)
        if worker.returncode or not data:
            raise ValueError(
                "OpenVINO NPU failed · try a shorter prompt or check runtime compatibility"
            )
        results = json.loads(data.splitlines()[-1])
        if not all(a["text"] for a in results[0]):
            raise ValueError("No NPU answer returned")
        return results


def record_benchmark(model, device, hw, result, answers):
    sample = {
        k: result[k]
        for k in ("tps", "tokens", "ttft", "seconds", "rss", "load", "watts", "temperature")
    }
    if not sample["tps"] or not math.isfinite(sample["tps"]) or sample["tps"] <= 0:
        raise ValueError("No valid token timings from this runtime")
    sample.update(
        gpuBuffers=result.get("gpuBuffers"),
        title=model.title,
        quant=model.quant,
        key=model.key,
        device=device,
        kind=model.kind,
        version=routing.BENCH_VERSION,
        machine=routing.hardware_key(hw, device),
        signature=model.signature,
        at=int(time.time()),
        checks=len(CHECKS),
        exact=sum(answer_matches(a["text"], expected) for a, (_, expected) in zip(answers[1:], CHECKS)),
        correct=sum(
            answer_correct(a["text"], expected) for a, (_, expected) in zip(answers[1:], CHECKS)
        ),
    )
    catalog.state_dir().mkdir(parents=True, exist_ok=True, mode=0o700)
    with (catalog.state_dir() / "benchmarks.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        catalog.save(catalog.state_dir() / "benchmarks.json", (routing.history() + [sample])[-250:])
    return sample


def npu_transcribe(model, text, notify):
    source = Path(text.strip()).expanduser().resolve()
    if not inventory.normal(source) or source.suffix.lower() not in (".wav", ".mp3", ".flac", ".ogg"):
        raise ValueError("Enter a local WAV, MP3, FLAC or OGG path")
    notify("Preparing audio for the NPU")
    command = [
        "ffmpeg",
        "-nostdin",
        "-loglevel",
        "error",
        "-protocol_whitelist",
        "file,pipe",
        "-format_whitelist",
        "wav,mp3,flac,ogg",
        "-i",
        str(source),
        "-vn",
        "-sn",
        "-dn",
        "-t",
        "301",
        "-ac",
        "1",
        "-ar",
        "16000",
        "-f",
        "f32le",
        "-",
    ]
    with owned_process(command, dict(os.environ), stdout=sp.PIPE) as decoder:
        audio, _ = decoder.communicate(timeout=60)
        if decoder.returncode or not audio:
            raise ValueError("Audio could not be decoded")
        if len(audio) > 16000 * 4 * 300:
            raise ValueError("Use a clip up to 5 minutes or choose CPU Whisper")
    notify("Transcribing with Whisper Tiny on NPU")
    python, env = local_models.runtime()
    location = local_models.location(local_models.bundles()[model.npu])
    command = [python, "-I", "-B", str(catalog.ROOT / "npu_worker.py"), "transcribe", str(location)]
    with owned_process(command, env, stdin=sp.PIPE, stdout=sp.PIPE) as worker:
        data, _ = worker.communicate(audio, timeout=360)
        if worker.returncode or not data:
            raise ValueError("Whisper failed · check the OpenVINO NPU runtime")
        answer = json.loads(data.splitlines()[-1])["text"]
        if not answer:
            raise ValueError("No speech detected")
        return dict(text=answer)


def speech_output(command, *, input, env, timeout, **_):
    with owned_process(command, env, stdin=sp.PIPE, stdout=sp.PIPE) as worker:
        data, _ = worker.communicate(input.encode(), timeout=timeout)
        if worker.returncode:
            raise sp.CalledProcessError(worker.returncode, command)
        return data.decode(errors="replace")


def run(model, device, hw, text, benchmark=False, image="", notify=lambda s: None, stream=None):
    if not benchmark and (not text.strip() or len(text) > 3100):
        raise ValueError("Enter 1–3000 characters")
    if image and (model.kind != "vision" or benchmark):
        raise ValueError("Select a vision model to include an image")
    if model.kind in ("image", "music"):
        raise ValueError("Start this pipeline from Library")
    if model.kind not in routing.TEXT:
        if benchmark or model.kind not in ("speech", "transcribe"):
            raise ValueError("Select a local text model for benchmarking")
        if model.npu:
            if not model.verified:
                notify("Checking local files")
                inventory.verify(model)
            return npu_transcribe(model, text, notify)
        return dict(
            text=local_models.run(model.key, text, hw["sensors"]["available"], output=speech_output)
        )
    picture = image_input(image) if image else ""
    if not model.verified:
        notify("Checking local files")
        inventory.verify(model)
    notify("Loading " + model.title + " on " + device)
    prompts = batch(text, benchmark)
    before = telemetry.power()
    answers, loading, rss = (
        npu(model, prompts)
        if device == "NPU"
        else llama(model, hw, device, prompts, picture, None if benchmark else stream)
    )
    after = telemetry.power()
    power = None
    if before["unplugged"] and after["unplugged"] and before["watts"] and after["watts"]:
        power = round((before["watts"] + after["watts"]) / 2, 1)
    result = dict(
        answers[0], load=loading, rss=rss, watts=power, temperature=telemetry.temperatures()["cpuTemp"]
    )
    if benchmark:
        return record_benchmark(model, device, hw, result, answers)
    return result


def execute(request, notify=lambda s: None, stream=None):
    goal = request.get("goal", "balanced")
    benchmark = request.get("benchmark", False)
    key = request.get("key", "")
    device = request.get("device", "Auto")
    text = request.get("text", "")
    if (
        not isinstance(benchmark, bool)
        or not all(isinstance(v, str) for v in (goal, device, key, text, request.get("image", "")))
        or len(text) > 3000
    ):
        raise ValueError("Invalid playground input · use up to 3000 characters")
    if goal == "summarize" and text.strip():
        text = "Summarize the following in three concise bullets.\n\n" + text
    catalog.CACHE.mkdir(parents=True, exist_ok=True, mode=0o700)
    models = inventory.discover()
    notify("Checking memory and devices")
    hw = telemetry.overview()
    with workloads.reserve(models, hw, goal, device, key) as (model, chosen, why):
        result = run(model, chosen, hw, text, benchmark, request.get("image", ""), notify, stream)
        return dict(result, why=why, device=chosen, title=model.title, key=model.key, quant=model.quant)
