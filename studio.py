"""Unified local multimodal coordinator: Image OCR, Video Clip Q&A, Speech WAV Studio & media hand-off."""

import os
import re
import shutil
import subprocess as sp
import tempfile
import time
from pathlib import Path

import catalog
import inference
import inventory
import local_models
import scout
import telemetry
import workloads

MAX_VIDEO_BYTES = 64 * 1024**2
VIDEO_EXTS = {".mp4", ".webm", ".mkv", ".mov"}
IMAGE_EXTS = {".png", ".jpg", ".jpeg"}


def summary():
    models = inventory.discover()
    media = [
        dict(
            key=m.key,
            title=m.title,
            kind=m.kind,
            size=m.size,
            complete=m.complete,
            running=bool(scout.server_active(m.uid)) if m.uid else False,
        )
        for m in models.values()
        if m.kind in ("image", "music")
    ]
    return dict(
        ocrReady=any(m.kind == "vision" and m.complete for m in models.values()),
        clipReady=bool(shutil.which("ffmpeg")) and any(m.kind == "vision" and m.complete for m in models.values()),
        speechReady=any(m.kind == "speech" and m.complete for m in models.values()),
        media=media,
    )


def ocr(image_path, notify=lambda _: None):
    p = Path(str(image_path).strip()).expanduser()
    if not p.is_absolute() or p.suffix.lower() not in IMAGE_EXTS or not inventory.normal(p):
        raise ValueError("Choose a local PNG or JPEG up to 8 MiB")
    workloads.request_api_yield()
    models = inventory.discover()
    hw = telemetry.overview()
    prompt = "Extract all visible text faithfully as clean Markdown, preserving headings and lists."
    with workloads.reserve(models, hw, "vision", "Auto", "") as (model, chosen, _):
        notify(f"Extracting text with {model.title} on {chosen}")
        res = inference.run(model, chosen, hw, prompt, False, str(p), notify=notify, limit=1024)
        return dict(text=res["text"], model=model.title, device=chosen)


def _extract_frames(video_path, out_dir, count=3):
    exe = shutil.which("ffmpeg")
    if not exe:
        raise ValueError("Install ffmpeg to analyze video clips")
    out_pattern = str(Path(out_dir) / "frame-%02d.jpg")
    cmd = [
        exe,
        "-nostdin",
        "-loglevel",
        "error",
        "-protocol_whitelist",
        "file",
        "-i",
        str(video_path),
        "-vf",
        "fps=1/2,scale='min(768,iw)':-2",
        "-frames:v",
        str(count),
        "-q:v",
        "4",
        out_pattern,
    ]
    res = sp.run(cmd, timeout=30, stdin=sp.DEVNULL, stdout=sp.DEVNULL, stderr=sp.DEVNULL)
    if res.returncode:
        raise ValueError("Could not decode video clip frames")
    return sorted(Path(out_dir).glob("frame-*.jpg"))[:count]


def clip_qa(video_path, question, notify=lambda _: None):
    p = Path(str(video_path).strip()).expanduser()
    if not p.is_absolute() or p.suffix.lower() not in VIDEO_EXTS or not inventory.normal(p):
        raise ValueError("Choose a local MP4, WebM, MKV or MOV clip up to 64 MiB")
    if p.stat().st_size > MAX_VIDEO_BYTES:
        raise ValueError("Video clip exceeds the 64 MiB local limit")
    q = str(question or "").strip()
    if not q or len(q) > 1000:
        raise ValueError("Enter a question up to 1,000 characters")
    workloads.request_api_yield()
    models = inventory.discover()
    hw = telemetry.overview()
    with tempfile.TemporaryDirectory(prefix="scout-clip-") as tmp:
        notify("Sampling video frames")
        frames = _extract_frames(p, tmp, count=3)
        if not frames:
            raise ValueError("No frames extracted from clip")
        notes = []
        with workloads.reserve(models, hw, "vision", "Auto", "") as (model, chosen, _):
            for i, frame in enumerate(frames, 1):
                notify(f"Analyzing frame {i}/{len(frames)} on {chosen}")
                ans = inference.run(
                    model,
                    chosen,
                    hw,
                    f"Frame {i} of {len(frames)}. Briefly answer: {q}",
                    False,
                    str(frame),
                    notify=notify,
                    limit=256,
                )
                notes.append(f"Frame {i}: {ans['text']}")
        return dict(text="\n\n".join(notes), frames=len(frames), model=model.title, device=chosen)


def speech_batch(text, notify=lambda _: None):
    body = str(text or "").strip()
    if not body or len(body) > 8000 or "\0" in body:
        raise ValueError("Enter 1–8,000 characters for speech synthesis")
    music = Path.home() / "Music"
    music.mkdir(parents=True, exist_ok=True)
    target = music / f"scout-speech-{int(time.time())}.wav"
    env = dict(os.environ, OMP_NUM_THREADS="2", OPENBLAS_NUM_THREADS="1")
    notify("Synthesizing audio with Kokoro")
    inference.speech_output(
        [local_models.KOKORO, "-I", "-B", local_models.__file__, "speak", local_models.AUDIO, target],
        input=body,
        env=env,
        timeout=180,
    )
    if not target.is_file() or target.stat().st_size <= 44:
        raise ValueError("Speech synthesis produced no audio")
    return dict(path=inventory.display_path(target), bytes=target.stat().st_size)


def media_action(action, key, notify=lambda _: None):
    if action not in ("start", "stop") or not inventory.UID.fullmatch(str(key)):
        raise ValueError("Invalid media server request")
    if action == "start":
        notify("Yielding warm API workers for media server")
        workloads.request_api_yield()
        time.sleep(0.2)
    scout.action(action, key)
    return summary()


def dispatch(req, notify=lambda _: None):
    action = req.get("action")
    if action == "status":
        return summary()
    if action == "ocr":
        return ocr(req.get("image", ""), notify)
    if action == "clip-qa":
        return clip_qa(req.get("video", ""), req.get("question", ""), notify)
    if action == "speech-batch":
        return speech_batch(req.get("text", ""), notify)
    if action == "media":
        return media_action(req.get("op", ""), req.get("key", ""), notify)
    raise ValueError("Unknown studio action")
