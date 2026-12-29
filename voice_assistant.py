"""Live voice assistant: PCM RMS VAD auto-stop, sentence-streamed TTS with barge-in & meeting transcription."""

import math
import os
import re
import shutil
import signal
import struct
import subprocess
import tempfile
import time
import wave
from pathlib import Path

import catalog
import inference
import inventory
import local_models
import telemetry
import workloads

RATE = 16000
CHANNELS = 1
SAMPLE_WIDTH = 2
FRAME_SAMPLES = 1600  # 100 ms at 16 kHz
FRAME_BYTES = FRAME_SAMPLES * SAMPLE_WIDTH
AUDIO_EXTS = {".wav", ".mp3", ".m4a", ".ogg", ".flac", ".webm"}
MAX_AUDIO_BYTES = 64 * 1024**2
MAX_SEGMENTS = 12


def _flag(name):
    p = catalog.state_dir() / name
    if p.is_symlink():
        raise ValueError("Invalid voice control flag")
    return p


def _touch_flag(name):
    p = _flag(name)
    p.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    p.touch(mode=0o600)
    return p


def stop_speak():
    """Interrupt any active sentence-streamed TTS playback (barge-in)."""
    _touch_flag("voice.barge")
    return dict(stopped=True)


def pcm_rms(chunk):
    """Compute RMS amplitude for 16-bit signed little-endian PCM bytes."""
    count = len(chunk) // 2
    if count <= 0:
        return 0.0
    samples = struct.unpack(f"<{count}h", chunk[: count * 2])
    total = 0.0
    for s in samples:
        total += s * s
    return math.sqrt(total / count)


def write_pcm_wav(wav_path, pcm, rate=RATE):
    """Write raw mono S16_LE PCM bytes to a standard RIFF/WAV file with 0o600 mode."""
    p = Path(wav_path)
    with wave.open(str(p), "wb") as wf:
        wf.setnchannels(CHANNELS)
        wf.setsampwidth(SAMPLE_WIDTH)
        wf.setframerate(int(rate))
        wf.writeframes(pcm)
    try:
        os.chmod(p, 0o600)
    except OSError:
        pass
    return p


def vad_record(
    wav_path,
    max_seconds=30,
    silence_seconds=1.4,
    min_rms=320.0,
    env=None,
    notify=lambda _: None,
):
    """Capture mono 16 kHz PCM from arecord using adaptive RMS VAD auto-stop."""
    if not isinstance(max_seconds, (int, float)) or not 5 <= max_seconds <= 120:
        max_seconds = 30
    if not isinstance(silence_seconds, (int, float)) or not 0.6 <= silence_seconds <= 5.0:
        silence_seconds = 1.4
    if not isinstance(min_rms, (int, float)) or not 40.0 <= min_rms <= 12000.0:
        min_rms = 320.0
    # Barge-in any active speech playback before listening.
    _touch_flag("voice.barge")
    finish_flag = _flag("voice.finish")
    finish_flag.unlink(missing_ok=True)
    max_frames = int(max_seconds * 10)
    tail_limit = max(3, int(round(silence_seconds * 10)))
    noise_samples = []
    threshold = float(min_rms)
    speech_frames = 0
    silent_tail = 0
    heard_speech = False
    auto_stopped = False
    chunks = []
    notify(f"Listening with auto-stop · up to {int(max_seconds)} s")
    cmd = ["arecord", "-q", "-t", "raw", "-f", "S16_LE", "-r", str(RATE), "-c", str(CHANNELS)]
    run_env = env if env is not None else dict(os.environ, OMP_NUM_THREADS="2", OPENBLAS_NUM_THREADS="1")
    with inference.owned_process(cmd, run_env, stdout=subprocess.PIPE) as proc:
        out = getattr(proc, "stdout", None)
        if out is None:
            raise ValueError("Microphone stream unavailable")
        for _ in range(max_frames):
            if finish_flag.exists():
                finish_flag.unlink(missing_ok=True)
                auto_stopped = True
                break
            frame = out.read(FRAME_BYTES)
            if not frame:
                break
            chunks.append(frame)
            amp = pcm_rms(frame)
            if not heard_speech and len(noise_samples) < 3 and amp < min_rms * 1.6:
                noise_samples.append(amp)
                noise_floor = sum(noise_samples) / len(noise_samples)
                threshold = max(float(min_rms), noise_floor * 2.4)
            if amp >= threshold:
                speech_frames += 1
                silent_tail = 0
                if speech_frames >= 2:
                    heard_speech = True
            elif heard_speech:
                silent_tail += 1
                if silent_tail >= tail_limit:
                    auto_stopped = True
                    break
        try:
            if hasattr(proc, "poll") and proc.poll() is None:
                proc.send_signal(signal.SIGINT)
                try:
                    proc.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    proc.kill()
        except OSError:
            pass
    pcm = b"".join(chunks)
    if len(pcm) < FRAME_BYTES:
        raise ValueError("No audio recorded · check your microphone")
    write_pcm_wav(wav_path, pcm, rate=RATE)
    return dict(
        bytes=len(pcm),
        duration=round(len(pcm) / (RATE * SAMPLE_WIDTH), 2),
        speechDetected=heard_speech,
        autoStopped=auto_stopped,
    )


def vad_listen(req, notify=lambda _: None):
    """Reserve Whisper, capture via VAD auto-stop, and transcribe ephemerally."""
    models = inventory.discover()
    hw = telemetry.overview()
    device = req.get("device", "Auto")
    max_seconds = req.get("seconds", 30)
    if max_seconds not in (5, 8, 15, 30, 60, 120):
        max_seconds = 30
    silence_seconds = req.get("silenceSeconds", 1.4)
    min_rms = req.get("minRms", 320.0)
    env = dict(os.environ, OMP_NUM_THREADS="2", OPENBLAS_NUM_THREADS="1")
    with (
        workloads.reserve(models, hw, "transcribe", device, "") as (model, chosen, _),
        tempfile.TemporaryDirectory(prefix="scout-vad-") as d,
    ):
        wav = Path(d) / "turn.wav"
        rec = vad_record(
            wav,
            max_seconds=max_seconds,
            silence_seconds=silence_seconds,
            min_rms=min_rms,
            env=env,
            notify=notify,
        )
        notify("Transcribing on " + chosen)
        res = inference.run(model, chosen, hw, str(wav), notify=notify)
        return dict(
            text=res["text"],
            duration=rec["duration"],
            speechDetected=rec["speechDetected"],
            autoStopped=rec["autoStopped"],
            model=model.title,
            device=chosen,
        )


def split_sentences(text, max_chunk=360):
    """Split text on sentence boundaries, coalescing tiny fragments and wrapping long lines."""
    clean = str(text or "").strip()
    if not clean:
        return []
    raw_parts = [p.strip() for p in re.split(r"(?<=[.!?])\s+|\n+", clean) if p.strip()]
    merged = []
    for part in raw_parts:
        if len(part) > max_chunk:
            words = part.split()
            buf = ""
            for w in words:
                cand = f"{buf} {w}".strip()
                if buf and len(cand) > max_chunk:
                    merged.append(buf)
                    buf = w
                else:
                    buf = cand
            if buf:
                merged.append(buf)
        elif merged and len(merged[-1]) < 24 and len(merged[-1]) + 1 + len(part) <= max_chunk:
            merged[-1] = merged[-1] + " " + part
        else:
            merged.append(part)
    return merged


def _synthesize_wav(text, target_path, env):
    inference.speech_output(
        [local_models.KOKORO, "-I", "-B", local_models.__file__, "speak", local_models.AUDIO, target_path],
        input=text,
        env=env,
        timeout=90,
    )


def _play_with_barge(wav_path, barge_flag, env):
    """Play WAV via pw-play while polling voice.barge for immediate interruption."""
    if barge_flag.exists():
        barge_flag.unlink(missing_ok=True)
        return True
    with inference.owned_process(["pw-play", str(wav_path)], env) as proc:
        if not hasattr(proc, "poll"):
            rc = proc.wait(timeout=180)
            if rc:
                raise ValueError("Could not play local audio")
            return False
        deadline = time.monotonic() + 180
        while proc.poll() is None:
            if barge_flag.exists():
                barge_flag.unlink(missing_ok=True)
                try:
                    proc.terminate()
                    try:
                        proc.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                except OSError:
                    pass
                return True
            if time.monotonic() >= deadline:
                proc.kill()
                raise ValueError("Local audio playback timed out")
            time.sleep(0.08)
        if proc.returncode:
            raise ValueError("Could not play local audio")
    return False


def stream_speak(text, notify=lambda _: None):
    """Synthesize sentence N+1 while playing sentence N, supporting instant barge-in."""
    from concurrent.futures import ThreadPoolExecutor

    body = str(text or "").strip()
    if not body or len(body) > 12000 or "\0" in body:
        raise ValueError("Use up to 12000 characters")
    sentences = split_sentences(body)
    if not sentences:
        return dict(played=False, interrupted=False, spokenSentences=0, totalSentences=0)
    barge_flag = _flag("voice.barge")
    barge_flag.unlink(missing_ok=True)
    models = inventory.discover()
    hw = telemetry.overview()
    env = dict(os.environ, OMP_NUM_THREADS="2", OPENBLAS_NUM_THREADS="1")
    spoken = 0
    interrupted = False
    with (
        workloads.reserve(models, hw, "speech", "CPU", ""),
        tempfile.TemporaryDirectory(prefix="scout-tts-") as d,
        ThreadPoolExecutor(max_workers=1) as pool,
    ):
        slots = [Path(d) / "curr.wav", Path(d) / "next.wav"]
        notify("Preparing local speech")
        fut = pool.submit(_synthesize_wav, sentences[0], slots[0], env)
        for i in range(len(sentences)):
            if barge_flag.exists():
                barge_flag.unlink(missing_ok=True)
                interrupted = True
                break
            fut.result(timeout=95)
            curr = slots[i % 2]
            next_fut = None
            if i + 1 < len(sentences):
                next_slot = slots[(i + 1) % 2]
                next_fut = pool.submit(_synthesize_wav, sentences[i + 1], next_slot, env)
            notify(f"Playing sentence {i + 1}/{len(sentences)}")
            interrupted = _play_with_barge(curr, barge_flag, env)
            if interrupted:
                if next_fut is not None:
                    try:
                        next_fut.result(timeout=95)
                    except Exception:
                        pass
                break
            spoken += 1
            fut = next_fut
    return dict(
        played=True,
        interrupted=interrupted,
        spokenSentences=spoken,
        totalSentences=len(sentences),
    )


def _validate_audio_path(audio_path, *, maximum=MAX_AUDIO_BYTES):
    p = Path(str(audio_path or "").strip()).expanduser()
    if not p.is_absolute() or p.suffix.lower() not in AUDIO_EXTS or p.is_symlink() or not p.is_file():
        raise ValueError("Choose a local WAV, MP3, M4A, OGG, FLAC or WebM file")
    resolved = p.resolve(strict=True)
    home = Path.home().resolve()
    in_tmp = resolved.is_relative_to(Path("/tmp").resolve()) and resolved.stat().st_uid == os.getuid()
    if not (resolved.is_relative_to(home) or in_tmp):
        raise ValueError("Audio file must live inside your home folder or /tmp")
    if resolved.stat().st_size == 0 or resolved.stat().st_size > maximum:
        raise ValueError(f"Choose a non-empty recording up to {maximum // 1024**2} MiB")
    return resolved


def _fmt_ts(seconds):
    s = max(0, int(seconds))
    return f"{s // 60:02d}:{s % 60:02d}"


def transcribe_segments(audio_path, segment_seconds=30, summarize=True, notify=lambda _: None):
    """Split local audio into timestamped segments, transcribe ephemerally, and optionally summarize."""
    src = _validate_audio_path(audio_path)
    if type(segment_seconds) is not int or not 10 <= segment_seconds <= 120:
        segment_seconds = 30
    exe = shutil.which("ffmpeg")
    if not exe:
        raise ValueError("Install ffmpeg to transcribe multi-segment audio files")
    models = inventory.discover()
    hw = telemetry.overview()
    segments = []
    with tempfile.TemporaryDirectory(prefix="scout-meet-") as tmp:
        notify("Splitting local audio into segments")
        out_pattern = str(Path(tmp) / "seg-%03d.wav")
        cmd = [
            exe,
            "-nostdin",
            "-loglevel",
            "error",
            "-protocol_whitelist",
            "file",
            "-i",
            str(src),
            "-t",
            str(segment_seconds * MAX_SEGMENTS + 1),
            "-ac",
            "1",
            "-ar",
            str(RATE),
            "-f",
            "segment",
            "-segment_time",
            str(segment_seconds),
            out_pattern,
        ]
        res = subprocess.run(cmd, timeout=60, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if res.returncode != 0:
            raise ValueError("Could not decode local audio file")
        files = sorted(Path(tmp).glob("seg-*.wav"))
        truncated = len(files) > MAX_SEGMENTS
        files = files[:MAX_SEGMENTS]
        if not files:
            raise ValueError("No audio segments produced")
        with workloads.reserve(models, hw, "transcribe", "Auto", "") as (model, chosen, _):
            for idx, seg_path in enumerate(files):
                if seg_path.stat().st_size <= 44:
                    continue
                start_s = idx * segment_seconds
                end_s = (idx + 1) * segment_seconds
                label = f"[{_fmt_ts(start_s)}–{_fmt_ts(end_s)}]"
                notify(f"Transcribing segment {idx + 1}/{len(files)} on {chosen}")
                out = inference.run(model, chosen, hw, str(seg_path), notify=notify)
                text = str(out.get("text", "")).strip()
                if text:
                    segments.append(dict(index=idx, start=start_s, end=end_s, label=label, text=text))
    transcript_text = "\n".join(f"{s['label']} {s['text']}" for s in segments)
    summary_text = ""
    if summarize and transcript_text:
        import conversation

        notify("Summarizing transcript & action items")
        prompt = (
            "Summarize this local transcript clearly with three short headings: "
            "**Summary**, **Decisions**, and **Action Items**.\n\n"
            + transcript_text[:9000]
        )
        ans = conversation.reply(
            dict(_composed=True, useMemory=False, messages=[dict(role="user", content=prompt)], persona="Assistant", limit=512),
            notify,
            None,
        )
        summary_text = ans.get("text", "")
    combined = transcript_text
    if summary_text:
        combined = f"{summary_text}\n\n---\nTranscript:\n{transcript_text}"
    if truncated:
        combined = f"Partial transcript · first {segment_seconds * MAX_SEGMENTS} seconds only.\n\n" + combined
    return dict(
        truncated=truncated,
        text=combined,
        transcript=transcript_text,
        summary=summary_text,
        segments=segments,
        segmentCount=len(segments),
    )


def summary():
    models = inventory.discover()
    has_whisper = any(m.kind == "transcribe" and m.complete for m in models.values())
    has_kokoro = any(m.kind == "speech" and m.complete for m in models.values())
    return dict(
        vadReady=bool(shutil.which("arecord")) and has_whisper,
        ttsReady=bool(shutil.which("pw-play")) and has_kokoro,
        ffmpegReady=bool(shutil.which("ffmpeg")),
    )


def dispatch(req, notify=lambda _: None):
    action = req.get("action", "status")
    if action == "status":
        return summary()
    if action == "vad-listen":
        return vad_listen(req, notify=notify)
    if action == "speak":
        return stream_speak(req.get("text", ""), notify=notify)
    if action == "barge":
        return stop_speak()
    if action == "meeting":
        return transcribe_segments(
            req.get("path", ""),
            segment_seconds=int(req.get("segmentSeconds", 30)),
            summarize=bool(req.get("summarize", True)),
            notify=notify,
        )
    raise ValueError("Unknown voice assistant action")
