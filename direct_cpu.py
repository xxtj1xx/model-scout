"""One-shot, local text generation using the selected llama.cpp installation.

This is an explicit CPU mode for machines without a running API. A private
prompt file keeps user content out of process listings. No shell is involved.
"""
import json
import os
from pathlib import Path
import re
import tempfile
import time

import catalog
import hardware
import inference
import inventory
import runtime_health
import telemetry
import vitals


def executable(hw):
    server = runtime_health.executable(hw["native"].get("runtime"))
    if not server:
        raise ValueError("Select a llama.cpp runtime in Work → Runtime")
    program = Path(server).with_name("llama-completion")
    if not program.is_file() or not os.access(program, os.X_OK):
        raise ValueError("The selected runtime does not include llama-completion")
    return program


def profile(hw):
    return dict(program=inventory.fingerprint(executable(hw)), context=4096, threads=min(1 if hw["sensors"].get("unplugged") else 2,hw.get("threads",2)),
                cache="f16", temperature=0, seed=42, drafter=False, mode="direct-cpu")


def _protect(hw, metrics):
    available = hardware.meminfo().get("MemAvailable")
    temp = vitals.hottest(telemetry.temperatures())
    if available:
        metrics["minAvailable"] = min(available, metrics.get("minAvailable",available))
        if available < min(hw["total"]//6, 3*catalog.GIB):
            raise ValueError("Stopped to keep free memory for the desktop")
    if temp:
        metrics["maxTemp"] = max(temp, metrics.get("maxTemp",0))
        if temp >= hw.get("limit",82):
            raise ValueError("CPU temperature limit reached. Retry after cooling.")
    power = telemetry.power()
    if power["unplugged"] and power["battery"] is not None and power["battery"] <= 15:
        raise ValueError("Connect power before continuing a CPU run")


def decode_output(data):
    # llama-completion appends this display marker after an end-of-generation token.
    return data.decode("utf-8",errors="replace").strip().removesuffix(" [end of text]").strip()


def generate(model, hw, prompt, limit, *, system="", metrics=None, timeout=120, schema=None):
    weights = [p for p in model.parts if p.role=="model"]
    if model.fmt!="GGUF" or len(weights)!=1 or not model.complete or not model.verified:
        raise ValueError("Direct CPU needs one verified GGUF weight file")
    if len(prompt)+len(system)>14000 or not 1<=limit<=2048:
        raise ValueError("Shorten the request or reduce its token budget")
    if metrics is None:
        metrics={}
    cfg = profile(hw)
    _protect(hw,metrics)
    start=time.monotonic()
    with tempfile.TemporaryDirectory(prefix="scout-cpu-") as tmp:
        home=Path(tmp)
        source=home/"prompt"
        source.write_text(prompt,encoding="utf-8")
        cmd=[str(executable(hw)), "--offline", "--model", str(weights[0].path),
             "--conversation","--single-turn","--simple-io","--no-display-prompt",
             "--no-warmup","--no-escape","--color","off","--reasoning","off",
             "--device","none","--gpu-layers","0","--threads",str(cfg["threads"]),
             "--threads-batch",str(cfg["threads"]),"--ctx-size",str(cfg["context"]),
             "--temp","0","--seed","42","--predict",str(limit),"--file",str(source)]
        if schema:
            path=home/"format.json"
            path.write_text(json.dumps(schema),encoding="utf-8")
            cmd.extend(["--json-schema-file",str(path)])
        if system:
            path=home/"system"
            path.write_text(system,encoding="utf-8")
            cmd.extend(["--system-prompt-file",str(path)])
        env=dict(HOME=tmp,PATH="/usr/bin:/bin",XDG_CACHE_HOME=tmp,LANG="C.UTF-8",
                 HF_HUB_OFFLINE="1",OMP_NUM_THREADS=str(cfg["threads"]))
        with (tempfile.TemporaryFile(dir=tmp) as output, tempfile.TemporaryFile(dir=tmp) as log,
              inference.owned_process(cmd,env,stdout=output,stderr=log) as child):
            while child.poll() is None:
                if time.monotonic()-start>timeout:
                    raise ValueError("Direct CPU generation timed out")
                if os.fstat(output.fileno()).st_size>262144 or os.fstat(log.fileno()).st_size>2097152:
                    raise ValueError("Direct CPU output exceeded its limit")
                metrics["rss"]=max(metrics.get("rss",0),inference.peak(child.pid))
                _protect(hw,metrics)
                time.sleep(.25)
            if child.returncode:
                raise ValueError("Direct CPU failed. Check the model and selected runtime.")
            output.seek(0)
            text=output.read(262145)
            log.seek(0)
            diagnostic=log.read(2097152)
            if not text.strip() or len(text)>262144:
                raise ValueError("Direct CPU returned no usable answer")
            match=re.search(rb"\bload time\s*=\s*([0-9.]+) ms",diagnostic)
            load=float(match[1])/1000 if match else None
    return dict(text=decode_output(text),seconds=round(time.monotonic()-start,2),
                load=load,device="CPU",key=model.key,title=model.title)


def edit_schema():
    fields=("path","before","after")
    item=dict(type="object",properties={k:dict(type="string") for k in fields},
              required=list(fields),additionalProperties=False)
    return dict(type="object",properties=dict(edits=dict(type="array",items=item,minItems=1,maxItems=8)),
                required=["edits"],additionalProperties=False)


def draft(key,system,prompt,limit,notify):
    """Run only an explicitly selected local model for a project proposal."""
    import workloads
    if not isinstance(key,str) or not key:
        raise ValueError("Choose a local model for Direct CPU")
    models=inventory.discover()
    hw=telemetry.overview()
    if workloads.busy_devices():
        raise ValueError("Wait for the active Scout model before drafting on CPU")
    with workloads.reserve(models,hw,"coding","CPU",key,preempt=False) as (model,device,_):
        if model.key!=key or device!="CPU":
            raise ValueError("Selected CPU model unavailable")
        if not model.verified:
            notify("Checking model files")
            inventory.verify(model)
        notify("Drafting on CPU · "+model.title)
        return generate(model,hw,prompt,min(limit,768),system=system,timeout=180,schema=edit_schema())
