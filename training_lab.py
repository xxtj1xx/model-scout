"""Governed local LoRA training monitor, teacher-to-student distillation & A/B adapter diff lab."""

import json
import math
import os
import re
import secrets
import select
import shutil
import statistics
import subprocess as sp
import time
from pathlib import Path

import adapters
import arena
import catalog
import conversation
import inference
import inventory
import jobs
import telemetry
import vitals
import workloads

MAX_RUNS = 25
MAX_LOSS_POINTS = 240
TID = re.compile(r"^[a-f0-9]{12}$")
LOSS_RE = re.compile(
    r"(?:step|iter(?:ation)?)\s*[=:\s]\s*(\d+).*?loss\s*[=:\s]\s*([0-9]+(?:\.[0-9]+)?)",
    re.I,
)


def _dir():
    d = catalog.state_dir() / "training"
    if d.is_symlink():
        raise ValueError("Unexpected training directory")
    d.mkdir(mode=0o700, parents=True, exist_ok=True)
    return d


def _run_path(tid):
    if not isinstance(tid, str) or not TID.fullmatch(tid):
        raise ValueError("Invalid training run ID")
    p = _dir() / f"{tid}.json"
    if p.is_symlink():
        raise ValueError("Unexpected training record")
    return p


def _cancel_flag(tid):
    if not isinstance(tid, str) or not TID.fullmatch(tid):
        raise ValueError("Invalid training run ID")
    return _dir() / f"{tid}.cancel"


def _save_run(rec):
    catalog.save(_run_path(rec["id"]), rec)


def _load_run(tid):
    p = _run_path(tid)
    if not p.is_file():
        raise ValueError("Training run not found")
    return inventory.small_json(p, {}, 2 * 1024**2)


def parse_loss_points(log_text, limit=MAX_LOSS_POINTS):
    """Parse step/loss metrics from llama-finetune, trl, or PyTorch stdout lines."""
    points = []
    now = int(time.time())
    for line in str(log_text or "").splitlines():
        m = LOSS_RE.search(line)
        if not m:
            continue
        try:
            step = int(m.group(1))
            loss = float(m.group(2))
        except ValueError:
            continue
        if not math.isfinite(loss) or loss < 0:
            continue
        points.append(dict(at=now + len(points), step=step, loss=round(loss, 4)))
    return points[-limit:]


def _trainer():
    exe = shutil.which("llama-finetune")
    if not exe:
        return None
    try:
        help_text = sp.run([exe, "--help"], stdin=sp.DEVNULL, stdout=sp.PIPE, stderr=sp.STDOUT,
                           timeout=3, text=True, errors="replace").stdout
    except (OSError, sp.SubprocessError):
        return None
    if all(flag in help_text.split() for flag in ("--lora-out", "--lora-r", "--epochs")):
        return exe
    return None


def listing():
    runs = []
    for p in sorted(_dir().glob("*.json")):
        if not TID.fullmatch(p.stem) or p.is_symlink():
            continue
        rec = inventory.small_json(p, {}, 2 * 1024**2)
        if rec and isinstance(rec.get("id"), str):
            runs.append(rec)
    runs.sort(key=lambda r: -r.get("updatedAt", 0))
    ab_last = inventory.small_json(_dir() / "ab_last.json", {})
    return dict(
        runs=runs[:MAX_RUNS],
        abLast=ab_last if isinstance(ab_last, dict) and ab_last else None,
        trainerReady=bool(_trainer()),
    )


def create_run(req):
    ds_name = str(req.get("dataset", "")).strip().lower()
    if not adapters.SLUG.fullmatch(ds_name):
        raise ValueError("Choose a valid dataset name")
    ds_path = adapters._datasets_dir() / f"{ds_name}.jsonl"
    if not ds_path.is_file() or ds_path.is_symlink():
        raise ValueError("Dataset not found")
    model_key = str(req.get("model", "")).strip()
    model = inventory.discover().get(model_key)
    if not model or not model.complete or model.fmt != "GGUF":
        raise ValueError("Select a complete local GGUF base model")
    epochs = int(req.get("epochs", 1))
    rank = int(req.get("rank", 8))
    min_batt = int(req.get("minBattery", 30))
    max_temp = int(req.get("maxTemp", 82))
    if not 1 <= epochs <= 10:
        raise ValueError("Choose 1–10 epochs")
    if rank not in (4, 8, 16, 32):
        raise ValueError("Choose LoRA rank 4, 8, 16, or 32")
    if not 10 <= min_batt <= 95 or not 65 <= max_temp <= 88:
        raise ValueError("Set battery (10–95%) and thermal (65–88 °C) thresholds")
    existing = listing()["runs"]
    if len(existing) >= MAX_RUNS:
        raise ValueError("Delete an old training run before creating another")
    recipe_info = adapters.export_finetune_recipe(ds_name, model_key, rank=rank, epochs=epochs)
    tid = secrets.token_hex(6)
    out_adapter = adapters._datasets_dir() / f"{ds_name}-{tid}-out" / "adapter.gguf"
    rec = dict(
        id=tid,
        title=str(req.get("title") or f"{ds_name} · r{rank}").strip()[:60],
        dataset=ds_name,
        model=model_key,
        modelTitle=model.title,
        epochs=epochs,
        rank=rank,
        minBattery=min_batt,
        maxTemp=max_temp,
        status="queued",
        reason="",
        recipe=recipe_info["recipe"],
        outputAdapter=str(out_adapter),
        importedAdapterId="",
        lossPoints=[],
        updatedAt=int(time.time()),
    )
    _save_run(rec)
    return dict(run=rec, **listing())


def cancel_run(tid):
    rec = _load_run(tid)
    _cancel_flag(tid).touch(mode=0o600)
    if rec.get("status") in ("queued", "running", "paused"):
        rec["status"] = "cancelled"
        rec["reason"] = "Cancelled by user"
        rec["updatedAt"] = int(time.time())
        _save_run(rec)
    return dict(run=rec, **listing())


def _default_trainer_cmd(rec):
    exe = _trainer()
    if exe:
        model = inventory.discover().get(rec["model"])
        if not model or not model.complete:
            raise ValueError("Base model no longer available")
        ds = adapters._datasets_dir() / f"{rec['dataset']}.jsonl"
        out = Path(rec["outputAdapter"])
        out.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        return [
            exe,
            "-m",
            str(model.parts[0].path),
            "-f",
            str(ds),
            "--lora-out",
            str(out),
            "--lora-r",
            str(rec["rank"]),
            "--epochs",
            str(rec["epochs"]),
        ]
    raise ValueError(
        "LoRA training requires llama-finetune with --lora-out, --lora-r and --epochs"
    )


def execute_run(tid, runner=None, notify=lambda _: None):
    """Run a queued training job under battery/thermal governance and track step/loss metrics."""
    with workloads.lock("training.lock") as handle:
        if handle is None:
            raise ValueError("Another training run is active")
        return _execute_run(tid, runner, notify)


def _execute_run(tid, runner, notify):
    rec = _load_run(tid)
    if rec["status"] == "complete":
        raise ValueError("Training run already started")
    flag = _cancel_flag(tid)
    if rec["status"] == "cancelled" or flag.exists():
        return cancel_run(tid)
    hw = telemetry.overview()
    status, reason = jobs.check_governance(tid, rec, hw=hw)
    if status != "ok":
        rec["status"] = status
        rec["reason"] = reason
        rec["updatedAt"] = int(time.time())
        _save_run(rec)
        return dict(run=rec, **listing())

    workloads.request_api_yield()
    rec.update(status="running", reason="", updatedAt=int(time.time()))
    _save_run(rec)

    def should_stop():
        if flag.exists():
            rec.update(status="cancelled", reason="Cancelled by user")
        else:
            state, reason = jobs.check_governance(tid, rec, hw=telemetry.overview())
            if state == "ok":
                return False
            rec.update(status=state, reason=reason)
        return True

    log = bytearray()
    try:
        notify(f"Training {rec['title']}")
        if runner is not None:
            for line in runner(rec):
                log.extend((str(line) + "\n").encode())
                del log[:-1048576]
                if should_stop():
                    break
            else:
                rec["status"] = "complete"
        else:
            cmd = _default_trainer_cmd(rec)
            with sp.Popen(cmd, stdin=sp.DEVNULL, stdout=sp.PIPE, stderr=sp.STDOUT) as proc:
                try:
                    next_check = 0
                    pipe = [proc.stdout]
                    while True:
                        if time.monotonic() >= next_check:
                            if should_stop():
                                break
                            rec["lossPoints"] = parse_loss_points(log.decode(errors="replace"))
                            rec["updatedAt"] = int(time.time())
                            _save_run(rec)
                            next_check = time.monotonic() + 1
                        if not pipe and proc.poll() is not None:
                            rec["status"] = "complete" if proc.returncode == 0 else "failed"
                            if proc.returncode:
                                rec["reason"] = f"Trainer exited with code {proc.returncode}"
                            break
                        if select.select(pipe, [], [], 0.5)[0]:
                            chunk = os.read(proc.stdout.fileno(), 65536)
                            if not chunk:
                                pipe.clear()
                            log.extend(chunk)
                            del log[:-1048576]
                finally:
                    if proc.poll() is None:
                        proc.terminate()
                        try:
                            proc.wait(timeout=5)
                        except sp.TimeoutExpired:
                            proc.kill()
    except Exception as exc:
        rec.update(status="failed", reason=str(exc)[:160], updatedAt=int(time.time()))
        _save_run(rec)
        raise

    rec["lossPoints"] = parse_loss_points(log.decode(errors="replace"))
    out_path = Path(rec["outputAdapter"])
    if rec["status"] == "complete" and (not out_path.is_file() or out_path.is_symlink()):
        rec.update(status="failed", reason="Trainer produced no adapter")
    if rec["status"] == "complete":
        try:
            imp = adapters.import_adapter(str(out_path), title=rec["title"], base_family="", notify=notify)
            rec["importedAdapterId"] = imp["adapter"]["id"]
        except (ValueError, OSError) as exc:
            rec.update(status="failed", reason=str(exc)[:160])
    rec["updatedAt"] = int(time.time())
    _save_run(rec)
    return dict(run=rec, **listing())


def distill_dataset(name, seeds=None, teacher_key="", suite="", use_council=False, notify=lambda _: None):
    """Run a local teacher (or Council) over seed tasks and keep only verified passing pairs."""
    slug = re.sub(r"[^a-z0-9_-]+", "-", str(name or "").strip().lower()).strip("-")[:40]
    if not adapters.SLUG.fullmatch(slug):
        raise ValueError("Enter a dataset name (letters, digits, hyphens)")
    tasks = []
    if suite:
        suites = arena.all_suites()
        if suite not in suites:
            raise ValueError("Choose a valid Arena suite")
        for item in suites[suite]:
            tasks.append(dict(prompt=arena.question(suite, item), expected=item[1]))
    elif isinstance(seeds, list) and seeds:
        for s in seeds[:24]:
            if isinstance(s, dict) and str(s.get("prompt", "")).strip():
                tasks.append(dict(prompt=str(s["prompt"]).strip()[:2000], expected=s.get("expected")))
    if not tasks:
        raise ValueError("Provide seed tasks or choose an Arena suite for distillation")

    kept = []
    discarded = 0
    for idx, task in enumerate(tasks, 1):
        notify(f"Distilling task {idx}/{len(tasks)}")
        if use_council:
            import council

            ans = council.run_council(dict(prompt=task["prompt"], mode="judge", limit=384), notify=notify)
            text = ans.get("final", "")
        else:
            ans = conversation.reply(
                dict(messages=[dict(role="user", content=task["prompt"])], key=teacher_key, limit=384),
                notify,
                None,
            )
            text = ans.get("text", "")
        if not text.strip():
            discarded += 1
            continue
        exp = task.get("expected")
        if exp is not None and exp != "":
            if not arena.check(text, exp):
                discarded += 1
                continue
        kept.append(
            dict(
                messages=[
                    dict(role="user", content=task["prompt"]),
                    dict(role="assistant", content=text.strip()),
                ]
            )
        )
    if not kept:
        raise ValueError("No teacher answers passed verification")
    out = adapters._datasets_dir() / f"{slug}.jsonl"
    if out.is_symlink():
        raise ValueError("Unexpected dataset path")
    with out.open("w") as f:
        os.fchmod(f.fileno(), 0o600)
        for row in kept:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    return dict(
        name=slug,
        path=inventory.display_path(out),
        total=len(tasks),
        kept=len(kept),
        discarded=discarded,
    )


def ab_compare(model_key, adapter_id, suite="coding", scales=(0.0, 0.5, 1.0), device="Auto", notify=lambda _: None):
    """Compare base model vs LoRA adapter scales on an Arena suite and recommend the best scale."""
    models = inventory.discover()
    model = models.get(str(model_key or ""))
    if not model or not model.complete or model.fmt != "GGUF":
        raise ValueError("Select a complete local GGUF base model")
    ad_state = adapters._load()
    meta = next((a for a in ad_state["adapters"] if a["id"] == adapter_id), None)
    if not meta:
        raise ValueError("Select an imported LoRA adapter")
    ad_path = adapters._dir() / meta["id"] / meta["file"]
    if not inventory.normal(ad_path, meta.get("size")):
        raise ValueError("Adapter file is missing or modified")
    suites = arena.all_suites()
    if suite not in suites:
        raise ValueError("Choose a valid Arena suite")
    clean_scales = []
    for s in scales[:4]:
        fs = round(float(s), 2)
        if not 0.0 <= fs <= 2.0:
            raise ValueError("Adapter scale must be between 0.0 and 2.0")
        if fs not in clean_scales:
            clean_scales.append(fs)
    if 0.0 not in clean_scales:
        clean_scales.insert(0, 0.0)
    questions = suites[suite]
    prompts = [(arena.question(suite, item), arena.TOKENS) for item in questions]
    hw = telemetry.overview()
    results = []
    base_quality = 0.0
    for idx, scale in enumerate(clean_scales):
        if idx > 0:
            vitals.cooldown(hw, notify)
        notify(f"A/B diff · {model.title} · scale {scale}")
        active_ad = [(ad_path, scale)] if scale > 0 else None
        with workloads.reserve(models, hw, "balanced", device, model.key) as (m, chosen, _):
            answers, _, _ = inference.llama(m, hw, chosen, prompts, "", adapters=active_ad)
        correct = [bool(arena.check(a["text"], q[1])) for a, q in zip(answers, questions)]
        quality = round(100.0 * sum(correct) / len(correct), 1)
        speeds = [a["tps"] for a in answers if a.get("tps") and math.isfinite(a["tps"]) and a["tps"] > 0]
        tps = round(statistics.median(speeds), 2) if speeds else None
        if scale == 0.0:
            base_quality = quality
        results.append(dict(scale=scale, quality=quality, tps=tps, checks=correct, deltaQuality=round(quality - base_quality, 1)))
    best = max(results, key=lambda r: (r["quality"], r["tps"] or 0.0))
    summary = dict(
        at=int(time.time()),
        model=model.key,
        modelTitle=model.title,
        adapterId=adapter_id,
        adapterTitle=meta["title"],
        suite=suite,
        variants=results,
        recommendedScale=best["scale"],
        bestQuality=best["quality"],
        verdict=f"Best scale: {best['scale']} ({best['quality']}% vs base {base_quality}%)",
    )
    catalog.save(_dir() / "ab_last.json", summary)
    return summary


def dispatch(req, notify=lambda _: None):
    action = req.get("action", "list")
    if action == "list":
        return listing()
    if action == "create":
        return create_run(req)
    if action == "run":
        return execute_run(str(req.get("id", "")), notify=notify)
    if action == "cancel":
        return cancel_run(str(req.get("id", "")))
    if action == "distill":
        return distill_dataset(
            req.get("name", ""),
            seeds=req.get("seeds"),
            teacher_key=str(req.get("teacherKey", "")),
            suite=str(req.get("suite", "")),
            use_council=bool(req.get("useCouncil", False)),
            notify=notify,
        )
    if action == "ab-compare":
        raw_scales = req.get("scales") or [0.0, 0.5, 1.0]
        return ab_compare(
            str(req.get("model", "")),
            str(req.get("adapterId", "")),
            suite=str(req.get("suite", "coding")),
            scales=raw_scales,
            device=str(req.get("device", "Auto")),
            notify=notify,
        )
    raise ValueError("Unknown training lab action")
