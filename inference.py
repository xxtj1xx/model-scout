"""Single-use local workers. No prompts in process lists, logs or saved benchmarks."""

import base64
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
from contextlib import ExitStack, contextmanager
from pathlib import Path

import catalog
import experiments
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
    ("A shirt costs 40 dollars after a 20 percent discount. What was the original price in dollars? "
     "Reply with only the number.", "50"),
    ("What does this Python code print? print(sum(x for x in range(10) if x % 3 == 0)) "
     "Reply with only the output.", "18"),
    ("What does this Python code print? print(len([1, 2, 3][1:]) * 'ab'.count('b') + len('cat')) "
     "Reply with only the output.", "5"),
    ("Tom is taller than Ann. Ann is taller than Raj. Who is the shortest? Reply with only the name.", "raj"),
    ("If today is Wednesday, what day of the week is it 10 days from now? Reply with only the day.", "saturday"),
    ("What is the chemical symbol for sodium? Reply with only the symbol.", "na"),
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


def endpoint(folder):
    native = telemetry.native()
    if native.get("unix"):
        addr = str(Path(folder) / "scout.sock")
        return addr, ["--host", addr]
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        addr = s.getsockname()[1]
    return addr, ["--host", "127.0.0.1", "--port", str(addr)]


def _weight_path(weights, folder, prefix):
    """llama.cpp derives every sibling's path from the first shard's name."""
    first = weights[0]
    count = len(weights)
    if count == 1:
        return first
    split = inventory.SPLIT.search(first.name)
    if split:
        base = first.name[:split.start()]
        if all(path == first.with_name(f"{base}-{i:05}-of-{count:05}.gguf")
               for i, path in enumerate(weights, 1)):
            return first
    # A shared table may have a different prefix even in the same directory.
    # HF snapshots can also resolve to digest-named blobs. Leave both stores alone.
    for i, path in enumerate(weights, 1):
        (folder / f"{prefix}-{i:05}-of-{count:05}.gguf").symlink_to(path.absolute())
    return folder / f"{prefix}-00001-of-{count:05}.gguf"


def server_command(model, device, hw, folder, vision, *, draft=None, adapters=None):
    import calibration
    hw = calibration.apply(model,device,hw)
    native = hw["native"]
    if native.get("unix"):
        addr = str(folder / "scout.sock")
        binding = ["--host", addr]
    else:
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            addr = s.getsockname()[1]
        binding = ["--host", "127.0.0.1", "--port", str(addr)]
    weights = [p.path for p in model.parts if p.role == "model"]
    main = _weight_path(weights, folder, "model")
    secret = secrets.token_hex(32)
    auth = folder / "session"
    auth.write_text(secret + "\n")
    workers = min(2 if hw.get("coolMode") else 6, max(1, (os.cpu_count() or 2) // 2))
    workers = min(workers, hw.get("threads", workers))
    import insights
    ctx = insights.effective_context(model, device, hw)
    import runtime_health
    runtime = native.get("runtime")
    exe = runtime_health.executable(runtime) if runtime else "llama-server"
    if not exe or (native.get("stamp") and inventory.fingerprint(Path(exe)) != native["stamp"]):
        raise ValueError("Runtime changed · rescan before starting")
    cmd = [
        exe,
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
        str(ctx),
        "--verbosity",
        "4",
        "--log-colors",
        "off",
        "--parallel",
        "1",
        "--threads",
        str(workers),
        "--jinja",
    ]
    kv_cache = hw.get("kvCache", "f16")
    if kv_cache in ("q8_0", "q4_0"):
        cmd.extend(["--cache-type-k", kv_cache, "--cache-type-v", kv_cache])
    if draft is not None and not vision:
        draft_weights = [p.path for p in draft.parts if p.role == "model"] if hasattr(draft, "parts") else [Path(draft)]
        if draft_weights:
            cmd.extend(["--model-draft", str(_weight_path(draft_weights, folder, "draft"))])
    if draft is None and not vision and not adapters and model.mtp and native.get("mtp") and hw.get("speculative"):
        cmd.extend(["--spec-type", "draft-mtp"])
    if adapters:
        specs = ",".join(f"{Path(p)}:{float(scale):.2f}" for p, scale in adapters)
        cmd.extend(["--lora-scaled", specs])
    if hw.get("cores") and native.get("cpuRange"):
        cmd.extend(["--cpu-range", hw["cores"], "--cpu-range-batch", hw["cores"]])
    if hw.get("coolMode") or hw.get("mode")=="Balanced":
        if native.get("batchThreads"):
            cmd.extend(["--threads-batch", str(workers)])
        if native.get("poll"):
            cmd.extend(["--poll", "0"])
        if native.get("pollBatch"):
            cmd.extend(["--poll-batch", "0"])
    if native.get("reasoning"):
        cmd.extend(["--reasoning", "off"])
    if device == "CPU":
        cmd.extend(["--device", "none", "--gpu-layers", "0"])
    elif device == "GPU" and native["gpu"]:
        cmd.extend(["--device", native["gpu"], "--gpu-layers", str(hw.get("gpuLayers",99))])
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


def load_error(log):
    """llama.cpp's own reason for a failed start. Runs before any prompt is sent."""
    size = os.fstat(log.fileno()).st_size
    text = os.pread(log.fileno(), 65536, max(0, size - 65536)).decode("utf-8", "replace")
    for line in text.splitlines():
        match = re.search(r"\b(unsupported [\w :.-]+|unknown (?:model architecture|pre-tokenizer type)[^\n]*|"
                          r"missing tensor [^\n]*|wrong number of tensors[^\n]*)", line)
        if match and "/" not in match[1]:
            return "llama.cpp cannot run it · " + " ".join(match[1].split())[:100]
    return ""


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


def extract_inline_tool_calls(text, tools):
    """Normalize XML/fenced/bare JSON function-call text emitted by local GGUFs into OpenAI tool_calls."""
    allowed = {
        t["function"]["name"]
        for t in (tools or [])
        if isinstance(t, dict)
        and isinstance(t.get("function"), dict)
        and isinstance(t["function"].get("name"), str)
        and t["function"]["name"]
    }
    if not allowed or not isinstance(text, str) or not text.strip():
        return [], text

    def to_calls(payload):
        if isinstance(payload, dict):
            payload = [payload]
        if not isinstance(payload, list) or not payload:
            return None
        out = []
        for item in payload:
            if not isinstance(item, dict):
                return None
            name = item.get("name")
            if name not in allowed:
                return None
            if "arguments" in item:
                raw_args = item["arguments"]
            elif "parameters" in item:
                raw_args = item["parameters"]
            else:
                return None
            arg_str = raw_args if isinstance(raw_args, str) else json.dumps(raw_args, ensure_ascii=False)
            out.append(
                {
                    "id": "call_" + secrets.token_hex(6),
                    "type": "function",
                    "function": {"name": name, "arguments": arg_str},
                }
            )
        return out

    # 1. XML tags: <function_call>{...}</function_call> or <tool_call>{...}</tool_call>
    xml_pat = re.compile(r"<(?:tool_call|function_call)>\s*(.*?)\s*</(?:tool_call|function_call)>", re.S | re.I)
    xml_matches = list(xml_pat.finditer(text))
    if xml_matches:
        extracted = []
        for m in xml_matches:
            try:
                parsed = json.loads(m.group(1))
            except ValueError:
                continue
            calls = to_calls(parsed)
            if calls:
                extracted.extend(calls)
        if extracted:
            cleaned = xml_pat.sub("", text)
            cleaned = re.sub(r"</?response>", "", cleaned, flags=re.I)
            cleaned = re.sub(r"```\w*\s*```", "", cleaned).strip()
            return extracted, cleaned

    # 2. Fenced code block: ```json\n[{"name":...}]\n``` or ```\n{...}\n```
    fence_pat = re.compile(r"```(?:\w+)?\s*(\[.*?\]|\{.*?\})\s*```", re.S)
    for m in fence_pat.finditer(text):
        try:
            parsed = json.loads(m.group(1))
        except ValueError:
            continue
        calls = to_calls(parsed)
        if calls:
            cleaned = (text[: m.start()] + text[m.end() :]).strip()
            return calls, cleaned

    # 3. Bare JSON object or array
    stripped = text.strip()
    if stripped.startswith(("{", "[")):
        try:
            parsed = json.loads(stripped)
        except ValueError:
            return [], text
        calls = to_calls(parsed)
        if calls:
            return calls, ""

    return [], text


class StillThinking(ValueError):
    """The token limit ended the reasoning before any answer."""


THINKING_LIMIT = 768


def ask(addr, secret, text, limit, picture="", stream=None, *, tools=None, tool_choice=None, response_format=None):
    messages=[dict(m) for m in text] if isinstance(text,list) else [dict(role="user",content=text)]
    if picture:
        messages[-1]["content"]=[{"type":"text","text":messages[-1]["content"]},{"type":"image_url","image_url":{"url":picture}}]
    body = dict(
        model="scout-local",
        messages=messages,
        stream=True,
        stream_options={"include_usage": True},
        temperature=0,
        max_tokens=limit,
        chat_template_kwargs={"enable_thinking": False},
    )
    if tools:
        body["tools"] = tools
        if tool_choice is not None:
            body["tool_choice"] = tool_choice
    if response_format:
        body["response_format"] = response_format
    parts = []
    tool_acc = {}
    thought = False
    tokens = 0
    first = None
    rate = None
    finish_reason = "stop"
    buffer_stream = bool(tools and stream)
    flushed = False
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
                if choice.get("finish_reason"):
                    finish_reason = choice["finish_reason"]
                delta = choice.get("delta") or {}
                thought = thought or bool(delta.get("reasoning_content"))
                piece = delta.get("content")
                if piece:
                    first = first or time.monotonic()
                    parts.append(piece)
                    if stream:
                        if buffer_stream and not flushed:
                            lead = "".join(parts).lstrip()
                            if lead and not (lead.startswith(("<", "`", "[", "{"))):
                                stream("".join(parts))
                                flushed = True
                        else:
                            stream(piece)
                for tc in delta.get("tool_calls") or []:
                    first = first or time.monotonic()
                    idx = tc.get("index", 0)
                    slot = tool_acc.setdefault(
                        idx,
                        {"id": "", "type": "function", "function": {"name": "", "arguments": ""}},
                    )
                    if tc.get("id"):
                        slot["id"] = tc["id"]
                    if tc.get("type"):
                        slot["type"] = tc["type"]
                    fn = tc.get("function") or {}
                    if fn.get("name"):
                        slot["function"]["name"] += fn["name"]
                    if fn.get("arguments"):
                        slot["function"]["arguments"] += fn["arguments"]
        end = time.monotonic()
    text = "".join(parts).strip()
    tool_calls = [tool_acc[i] for i in sorted(tool_acc)]
    if tools and not tool_calls and text:
        extracted, cleaned = extract_inline_tool_calls(text, tools)
        if extracted:
            tool_calls = extracted
            text = cleaned
            finish_reason = "tool_calls"
    if buffer_stream and not flushed and not tool_calls and text and stream:
        stream(text)
    if not text and not tool_calls and thought and finish_reason == "length":
        raise StillThinking("Ran out of room while thinking · no answer within " + str(limit) + " tokens")
    if (not text and not tool_calls) or first is None:
        raise ValueError("No visible answer · check the model's chat template")
    if tool_calls and finish_reason == "stop":
        finish_reason = "tool_calls"
    if not rate and tokens > 1 and end > first:
        rate = (tokens - 1) / (end - first)
    result = dict(
        text=text[:MAX_TEXT],
        tokens=tokens or None,
        tps=round(rate, 2) if rate else None,
        ttft=round((first - start) * 1000),
        seconds=round(end - start, 3),
        finish_reason=finish_reason,
    )
    if tool_calls:
        result["tool_calls"] = tool_calls
    return result


def llama(model, hw, device, prompts, picture="", stream=None, *, adapters=None, tools=None, tool_choice=None, response_format=None):
    with tempfile.TemporaryDirectory(prefix="ms-", dir="/tmp") as scratch:
        cmd, addr, secret = server_command(model, device, hw, Path(scratch), bool(picture), adapters=adapters)
        env = {k: v for k, v in os.environ.items() if not k.startswith(("LLAMA_", "HF_"))}
        env.update(HF_HUB_OFFLINE="1", OMP_NUM_THREADS="2")
        start = time.monotonic()
        with (
            tempfile.TemporaryFile(dir=scratch) as log,
            owned_process(cmd, env, stderr=log, stdout=log) as worker,
        ):
            try:
                ready(addr, secret, worker)
            except ValueError as exc:
                raise ValueError(load_error(log) or str(exc)) from None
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
            answers, floor = [], 0
            for text, limit in prompts:
                def attempt(room):
                    return ask(addr, secret, text, room, picture, stream, tools=tools, tool_choice=tool_choice, response_format=response_format)
                try:
                    answers.append(attempt(max(limit, floor)))
                except StillThinking:
                    if max(limit, floor) >= THINKING_LIMIT:
                        raise
                    # Some models always reason first. Give the rest of this session the same room.
                    floor = THINKING_LIMIT
                    answers.append(attempt(floor))
            answers[0]["gpuBuffers"] = buffers
            return answers, round(elapsed, 2), peak(worker.pid)


class WarmLlama:
    """Keeps one local llama-server loaded across API requests until idle, switched, or yielded."""

    def __init__(self, idle_seconds=180):
        self.idle_seconds = idle_seconds
        self.stack = None
        self.worker = None
        self.addr = None
        self.secret = None
        self.buffers = None
        self.identity = None
        self.model = None
        self.device = None
        self.why = ""
        self.last_used = 0.0

    def active(self):
        return self.worker is not None and self.worker.poll() is None

    def expired(self):
        return self.worker is not None and (
            self.worker.poll() is not None
            or time.monotonic() - self.last_used >= self.idle_seconds
        )

    def matches(self, models, hw, key, device, *, adapters=None):
        if not self.active() or not self.identity:
            return False
        if getattr(self, "runtime_stamp", None) != hw.get("native", {}).get("stamp"):
            return False
        mkey, sig, dev, mode, extra = self.identity
        model = models.get(mkey)
        if not model or not model.complete or model.signature != sig:
            return False
        import calibration
        if getattr(self,"tuned",None) != calibration.matched(model,dev,hw):
            return False
        if hw.get("mode", "") != mode:
            return False
        want_extra = (
            hw.get("context", 4096),
            hw.get("kvCache", "f16"),
            bool(hw.get("speculative")),
            tuple((str(p), round(float(s), 2)) for p, s in (adapters or ())),
        )
        if extra != want_extra:
            return False
        if key and key != mkey:
            return False
        if device not in ("Auto", dev):
            return False
        if max(hw["sensors"].get(k) or 0 for k in ("cpuTemp", "gpuTemp", "npuTemp")) >= hw.get("limit", 85):
            return False
        self.model = model
        return True

    def close(self):
        stack, self.stack = self.stack, None
        self.worker = self.addr = self.secret = self.buffers = None
        self.identity = self.model = self.device = None
        self.why = ""
        if stack is not None:
            stack.close()

    def start(self, model, hw, device, why, lock_stack, *, draft=None, adapters=None):
        self.close()
        try:
            scratch = lock_stack.enter_context(tempfile.TemporaryDirectory(prefix="ms-", dir="/tmp"))
            cmd, addr, secret = server_command(model, device, hw, Path(scratch), False, draft=draft, adapters=adapters)
            env = {k: v for k, v in os.environ.items() if not k.startswith(("LLAMA_", "HF_"))}
            env.update(HF_HUB_OFFLINE="1", OMP_NUM_THREADS="2")
            log = lock_stack.enter_context(tempfile.TemporaryFile(dir=scratch))
            start = time.monotonic()
            worker = lock_stack.enter_context(owned_process(cmd, env, stderr=log, stdout=log))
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
            os.ftruncate(log.fileno(), 0)
            self.stack = lock_stack
            self.worker = worker
            self.addr = addr
            self.secret = secret
            self.buffers = buffers
            extra = (
                hw.get("context", 4096),
                hw.get("kvCache", "f16"),
                bool(hw.get("speculative")),
                tuple((str(p), round(float(s), 2)) for p, s in (adapters or ())),
            )
            import calibration
            self.tuned = calibration.matched(model,device,hw)
            self.runtime_stamp = hw.get("native", {}).get("stamp")
            self.identity = (model.key, model.signature, device, hw.get("mode", ""), extra)
            self.model = model
            self.device = device
            self.why = why
            self.last_used = time.monotonic()
            return round(time.monotonic() - start, 2)
        except BaseException:
            lock_stack.close()
            raise

    def query(self, messages, limit, stream=None, load_time=0.0, *, tools=None, tool_choice=None, response_format=None):
        try:
            answer = ask(
                self.addr,
                self.secret,
                messages,
                limit,
                "",
                stream,
                tools=tools,
                tool_choice=tool_choice,
                response_format=response_format,
            )
        except BaseException:
            if not self.active():
                self.close()
            raise
        self.last_used = time.monotonic()
        answer["gpuBuffers"] = self.buffers
        return dict(
            answer,
            load=load_time,
            rss=peak(self.worker.pid),
            watts=None,
            temperature=telemetry.temperatures()["cpuTemp"],
        )


class WarmPool:
    """Maintains independent warm llama-server slots per device class (CPU, GPU)."""

    def __init__(self, idle_seconds=180):
        self.slots = {dev: WarmLlama(idle_seconds=idle_seconds) for dev in ("CPU", "GPU")}

    def slot(self, device):
        return self.slots.get(device)

    def find(self, models, hw, key, device, *, adapters=None):
        order = [device] if device in self.slots else ["GPU", "CPU"]
        for dev in order:
            w = self.slots[dev]
            if w.matches(models, hw, key, device, adapters=adapters):
                return dev, w
        return None, None

    def close_expired(self):
        for w in self.slots.values():
            if w.expired():
                w.close()

    def close(self):
        for w in self.slots.values():
            w.close()


def npu(model, prompts, stream=None, allow_cpu=False):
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
    if allow_cpu:
        cmd.append("--allow-cpu")
    if stream is not None:
        cmd.append("--stream")
    with owned_process(cmd, env, stdin=sp.PIPE, stdout=sp.PIPE) as worker:
        payload = json.dumps(prompts, ensure_ascii=False).encode()
        if stream is None:
            data, _ = worker.communicate(payload, timeout=360)
            if worker.returncode == 3:
                raise ValueError("The NPU driver cannot compile this model")
            if worker.returncode or not data:
                raise ValueError(
                    "OpenVINO NPU failed · try a shorter prompt or check runtime compatibility"
                )
            parsed = json.loads(data.splitlines()[-1])
            results = parsed["result"] if isinstance(parsed, dict) and "result" in parsed else parsed
        else:
            worker.stdin.write(payload)
            worker.stdin.close()
            results = None
            deadline = time.monotonic() + 360
            for raw in worker.stdout:
                if time.monotonic() > deadline:
                    raise ValueError("OpenVINO NPU timed out")
                line = raw.decode(errors="replace").strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except ValueError:
                    continue
                if isinstance(obj, dict) and "delta" in obj:
                    stream(obj["delta"])
                elif isinstance(obj, dict) and "result" in obj:
                    results = obj["result"]
                elif isinstance(obj, list):
                    results = obj
            worker.wait(timeout=30)
            if worker.returncode or results is None:
                raise ValueError(
                    "OpenVINO NPU failed · try a shorter prompt or check runtime compatibility"
                )
        if not all(a["text"] for a in results[0]):
            raise ValueError("No NPU answer returned")
        return results


def record_benchmark(model, device, hw, result, answers, *, persist=True):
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
        size=model.size,setup=hw.get("stack",""),runtime=hw["native"].get("version",""),system=hw.get("system",""),mode=hw.get("mode",""),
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
    return experiments.save(sample) if persist else sample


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


def run(
    model,
    device,
    hw,
    text,
    benchmark=False,
    image="",
    notify=lambda s: None,
    stream=None,
    *,
    persist=True,
    limit=512,
    adapters=None,
    tools=None,
    tool_choice=None,
    response_format=None,
):
    if not benchmark and not isinstance(text,list) and (not text.strip() or len(text) > 3100):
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
    prompts = batch(text, benchmark) if benchmark else [(text,limit)]
    before = telemetry.power()
    answers, loading, rss = (
        npu(model, prompts, stream=None if benchmark else stream, allow_cpu=not benchmark and not hw.get("calibrating"))
        if device == "NPU"
        else (llama(model, hw, device, prompts, picture, None if benchmark else stream,
                    adapters=adapters, tools=tools, tool_choice=tool_choice, response_format=response_format)
              if (adapters or tools or tool_choice is not None or response_format)
              else llama(model, hw, device, prompts, picture, None if benchmark else stream))
    )
    after = telemetry.power()
    power = None
    if before["unplugged"] and after["unplugged"] and before["watts"] and after["watts"]:
        power = round((before["watts"] + after["watts"]) / 2, 1)
    result = dict(
        answers[0], load=loading, rss=rss, watts=power, temperature=telemetry.temperatures()["cpuTemp"]
    )
    if benchmark:
        return record_benchmark(model, device, hw, result, answers, persist=persist)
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
    if benchmark and ("allDevices" in request or "repeats" in request):
        if text or request.get("image"):
            raise ValueError("Benchmarks use the fixed built-in prompts")
        return experiments.benchmark(request, notify)
    if goal == "summarize" and text.strip():
        text = "Summarize the following in three concise bullets.\n\n" + text
    catalog.CACHE.mkdir(parents=True, exist_ok=True, mode=0o700)
    models = inventory.discover()
    notify("Checking memory and devices")
    hw = telemetry.overview()
    with workloads.reserve(models, hw, goal, device, key) as (model, chosen, why):
        result = run(model, chosen, hw, text, benchmark, request.get("image", ""), notify, stream)
        if not benchmark:
            import vitals
            vitals.note_use(model,goal)
        return dict(
            result,
            why="NPU compilation failed, using local CPU" if result.get("fallback_device") else why,
            device=result.get("fallback_device", chosen),
            title=model.title,
            key=model.key,
            quant=model.quant,
            signature=model.signature,
        )
