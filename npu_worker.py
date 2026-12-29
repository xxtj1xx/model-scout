"""Executed with isolated Python in the OpenVINO GenAI environment."""

import json
import math
import resource
import sys
import time


def metric(getter):
    try:
        value = getter().mean
        return round(value, 2) if value > 0 and math.isfinite(value) else None
    except (RuntimeError, AttributeError):
        return None


def format_prompt(text):
    messages = text if isinstance(text, list) else [dict(role="user", content=text)]
    prompt = ""
    for m in messages:
        content = m["content"].replace("<|", "< |")
        prompt += "<|im_start|>" + m["role"] + "\n" + content + "<|im_end|>\n"
    return prompt + "<|im_start|>assistant\n<think>\n\n</think>\n\n"


def generate_one(pipe, prompt, limit, stream_mode):
    pieces = []
    first_ts = None
    start = time.monotonic()

    def on_token(subword):
        nonlocal first_ts
        if not subword:
            return False
        first_ts = first_ts or time.monotonic()
        pieces.append(subword)
        print(json.dumps({"delta": subword}, ensure_ascii=False), flush=True)
        return False

    if stream_mode:
        result = pipe.generate(
            prompt,
            max_new_tokens=limit,
            do_sample=False,
            apply_chat_template=False,
            streamer=on_token,
        )
    else:
        result = pipe.generate(
            [prompt], max_new_tokens=limit, do_sample=False, apply_chat_template=False
        )
    end_ts = time.monotonic()
    elapsed = round(end_ts - start, 3)
    if hasattr(result, "texts") and result.texts:
        text = result.texts[0]
    elif isinstance(result, str):
        text = result
    else:
        text = "".join(pieces)
    text = text.strip()[:12000]
    metrics = getattr(result, "perf_metrics", None)
    if metrics is not None:
        tokens = metrics.get_num_generated_tokens()
        ttft = metric(metrics.get_ttft)
        tps = metric(metrics.get_throughput)
    else:
        tokens = len(pieces) or max(1, len(text.split()))
        ttft = round((first_ts - start) * 1000, 2) if first_ts is not None else None
        if tokens > 1 and first_ts is not None and (end_ts - first_ts) >= 0.02:
            tps = round((tokens - 1) / (end_ts - first_ts), 2)
        else:
            tps = round(tokens / max(0.05, end_ts - start), 2) if tokens > 0 else None
    return dict(text=text, seconds=elapsed, tokens=tokens, ttft=ttft, tps=tps)


def load_pipeline(model, cache, allow_cpu):
    import openvino_genai as genai

    try:
        return genai.LLMPipeline(model, "NPU", MAX_PROMPT_LEN=4096, MIN_RESPONSE_LEN=1024, CACHE_DIR=cache), "NPU"
    except RuntimeError as exc:
        if "Compilation failed" not in str(exc):
            raise
        if not allow_cpu:
            sys.exit(3)
        return genai.LLMPipeline(model, "CPU", INFERENCE_NUM_THREADS=4), "CPU"


def main(model, cache, stream_mode=False):
    start = time.monotonic()
    pipe, device = load_pipeline(model, cache, "--allow-cpu" in sys.argv)
    loading = round(time.monotonic() - start, 2)
    answers = []
    for text, limit in json.loads(sys.stdin.read(64000)):
        prompt = format_prompt(text)
        answers.append(generate_one(pipe, prompt, limit, stream_mode))
    if device == "CPU":
        answers[0]["fallback_device"] = device
    payload = [answers, loading, resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * 1024]
    if stream_mode:
        print(json.dumps({"result": payload}, ensure_ascii=False), flush=True)
    else:
        print(json.dumps(payload, ensure_ascii=False), flush=True)


def transcribe(model):
    import numpy as np
    import openvino_genai as genai

    audio = np.frombuffer(sys.stdin.buffer.read(), dtype="<f4")
    pipe = genai.WhisperPipeline(model, "NPU")
    output = pipe.generate(audio, task="transcribe")
    print(json.dumps({"text": " ".join(output.texts).strip()[:12000]}))


if __name__ == "__main__":
    args = sys.argv[1:]
    stream_mode = False
    if "--stream" in args:
        args.remove("--stream")
        stream_mode = True
    if args[0] == "transcribe":
        transcribe(args[1])
    else:
        main(args[0], args[1], stream_mode=stream_mode)
