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


def main(model, cache):
    import openvino_genai as genai

    start = time.monotonic()
    pipe = genai.LLMPipeline(model, "NPU", MAX_PROMPT_LEN=4096, MIN_RESPONSE_LEN=1024, CACHE_DIR=cache)
    loading = round(time.monotonic() - start, 2)
    answers = []
    for text, limit in json.loads(sys.stdin.read(64000)):
        prompt = (
            "<|im_start|>user\n" + text + "<|im_end|>\n<|im_start|>assistant\n<think>\n\n</think>\n\n"
        )
        start = time.monotonic()
        result = pipe.generate(
            [prompt], max_new_tokens=limit, do_sample=False, apply_chat_template=False
        )
        metrics = result.perf_metrics
        answers.append(
            dict(
                text=result.texts[0].strip()[:12000],
                seconds=round(time.monotonic() - start, 3),
                tokens=metrics.get_num_generated_tokens(),
                ttft=metric(metrics.get_ttft),
                tps=metric(metrics.get_throughput),
            )
        )
    print(json.dumps([answers, loading, resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * 1024]))


def transcribe(model):
    import numpy as np
    import openvino_genai as genai

    audio = np.frombuffer(sys.stdin.buffer.read(), dtype="<f4")
    pipe = genai.WhisperPipeline(model, "NPU")
    output = pipe.generate(audio, task="transcribe")
    print(json.dumps({"text": " ".join(output.texts).strip()[:12000]}))


if __name__ == "__main__":
    if sys.argv[1] == "transcribe":
        transcribe(sys.argv[2])
    else:
        main(*sys.argv[1:])
