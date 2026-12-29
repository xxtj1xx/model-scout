"""On-demand Wayland/Hyprland active-window vision Co-Pilot & confined local log tail analyzer."""

import json
import os
import re
import shutil
import subprocess as sp
import time
from pathlib import Path

import desktop_io
import inference
import inventory
import jobs
import telemetry
import workloads

MAX_LOG_TAIL_BYTES = 32768
MAX_LOG_LINES = 120
LOG_EXTS = {".log", ".txt", ".out", ".err", ".json", ".trace"}
UNIT_RE = re.compile(r"^[a-zA-Z0-9_.@-]{1,64}$")
ERROR_MARKERS = re.compile(
    r"(Traceback \(most recent call last\)|Error:|Exception|FAILED|panic:|error\[E\d+\]|Segmentation fault|CMake Error|\bFATAL\b)",
    re.I,
)


def _is_scout(window):
    return window.get("class") == "org.quickshell" and window.get("title") == "Model Scout"


def _window_beside_scout(hypr, scout):
    """Model Scout tiles like any app, so use the last window focused before it on its workspace."""
    res = sp.run([hypr, "clients", "-j"], stdin=sp.DEVNULL, stdout=sp.PIPE, stderr=sp.DEVNULL, timeout=4)
    rows = json.loads(res.stdout.decode("utf-8", errors="replace")) if res.returncode == 0 and res.stdout else []
    space = (scout.get("workspace") or {}).get("id")
    rows = [
        w for w in rows
        if not _is_scout(w) and w.get("mapped") and not w.get("hidden") and (w.get("workspace") or {}).get("id") == space
    ]
    if not rows:
        raise ValueError("Open Model Scout beside the window you want to ask about")
    time.sleep(0.5)  # Let the tiling animation settle before the capture.
    return min(rows, key=lambda w: w.get("focusHistoryID", 1 << 30))


def active_window_info():
    """Query Hyprland for the currently focused window metadata and validated geometry."""
    hypr = shutil.which("hyprctl")
    if not hypr:
        raise ValueError("Hyprland hyprctl is required for active-window capture")
    res = sp.run([hypr, "activewindow", "-j"], stdin=sp.DEVNULL, stdout=sp.PIPE, stderr=sp.DEVNULL, timeout=4)
    if res.returncode != 0 or not res.stdout:
        raise ValueError("Could not read active window from Hyprland")
    data = json.loads(res.stdout.decode("utf-8", errors="replace"))
    if not isinstance(data, dict):
        raise ValueError("Unexpected Hyprland window response")
    if _is_scout(data):
        data = _window_beside_scout(hypr, data)
    at = data.get("at")
    size = data.get("size")
    if (
        not isinstance(at, list)
        or len(at) != 2
        or not isinstance(size, list)
        or len(size) != 2
        or not all(isinstance(v, (int, float)) for v in at + size)
    ):
        raise ValueError("No active window geometry available")
    x, y = int(at[0]), int(at[1])
    w, h = int(size[0]), int(size[1])
    if not (16 <= w <= 16384 and 16 <= h <= 16384 and -16384 <= x <= 32768 and -16384 <= y <= 32768):
        raise ValueError("Invalid active window geometry")
    app_class = str(data.get("class", "")).strip()[:80]
    title = str(data.get("title", "")).strip()[:140]
    return {
        "class": app_class,
        "title": title,
        "at": [x, y],
        "size": [w, h],
        "geometry": f"{x},{y} {w}x{h}",
    }


def capture_active_window():
    """Capture only the active window rectangle into an ephemeral 0o600 PNG."""
    desktop_io.prune_stale()
    grim = shutil.which("grim")
    if not grim:
        raise ValueError("Install grim for active-window capture")
    info = active_window_info()
    import secrets

    out = desktop_io.captures_dir() / f"capture-{secrets.token_hex(6)}.png"
    out.touch(mode=0o600, exist_ok=False)
    try:
        res = sp.run([grim, "-g", info["geometry"], str(out)], stdin=sp.DEVNULL, stdout=sp.DEVNULL, stderr=sp.DEVNULL, timeout=10)
        if res.returncode != 0 or not out.is_file():
            raise ValueError("Active-window capture failed")
        os.chmod(out, 0o600)
        size = out.stat().st_size
        with out.open("rb") as image:
            if size > desktop_io.MAX_CAPTURE_BYTES or image.read(len(desktop_io.PNG_MAGIC)) != desktop_io.PNG_MAGIC:
                raise ValueError("Captured window image is invalid or too large")
        return dict(path=str(out), bytes=size, window=info)
    except BaseException:
        out.unlink(missing_ok=True)
        raise


def explain_active_window(question="", callouts=False, notify=lambda _: None):
    """Capture the focused window ephemerally, run local vision Q&A/callouts, and unlink the PNG."""
    notify("Capturing active window")
    cap = capture_active_window()
    info = cap["window"]
    win_label = f"{info['class']} — {info['title']}".strip(" —")
    q = str(question or "").strip()[:1000]
    if callouts:
        prompt = (
            f"Window: {win_label}\n"
            "Describe this screenshot using four structured headings: "
            "**[Top / Header]**, **[Main Content]**, **[Errors / Alerts]**, and **[Suggested Action]**."
        )
        if q:
            prompt += f"\nFocus specifically on: {q}"
    else:
        prompt = (
            f"Window: {win_label}\n"
            + (q or "Explain what is shown in this window, highlight any error or warning, and suggest the next step.")
        )
    try:
        workloads.request_api_yield()
        models = inventory.discover()
        hw = telemetry.overview()
        with workloads.reserve(models, hw, "vision", "Auto", "") as (model, chosen, _):
            notify(f"Inspecting window with {model.title} on {chosen}")
            res = inference.run(model, chosen, hw, prompt, False, cap["path"], notify=notify, limit=768)
            return dict(text=res["text"], window=info, model=model.title, device=chosen)
    finally:
        Path(cap["path"]).unlink(missing_ok=True)


def validate_log_path(path_text):
    """Allow reading only non-secret, non-symlink log files inside $HOME or user-owned /tmp."""
    raw = Path(str(path_text or "").strip()).expanduser()
    if not raw.is_absolute():
        raise ValueError("Use an absolute log file path")
    if raw.is_symlink() or not raw.is_file():
        raise ValueError("Log file not found or symlink not allowed")
    if raw.name.startswith("."):
        raise ValueError("Hidden dotfiles cannot be analyzed")
    if raw.suffix.lower() not in LOG_EXTS:
        raise ValueError("Choose a .log, .txt, .out, .err, .json or .trace file")
    resolved = raw.resolve(strict=True)
    home = Path.home().resolve()
    in_tmp = resolved.is_relative_to(Path("/tmp").resolve()) and resolved.stat().st_uid == os.getuid()
    in_home = resolved.is_relative_to(home)
    if not (in_home or in_tmp):
        raise ValueError("Log file must live inside your home folder or /tmp")
    if in_home:
        rel_str = str(resolved.relative_to(home))
        for bad in jobs.FORBIDDEN_SUFFIXES:
            if rel_str == bad or rel_str.startswith(bad + "/"):
                raise ValueError("Sensitive configuration directory cannot be analyzed")
    return resolved


def extract_error_frames(text, limit=25):
    """Extract lines matching error/traceback/compiler markers plus brief trailing context."""
    lines = text.splitlines()
    picked = []
    seen = set()
    for idx, line in enumerate(lines):
        if ERROR_MARKERS.search(line):
            for j in range(idx, min(len(lines), idx + 3)):
                if j not in seen and lines[j].strip():
                    seen.add(j)
                    picked.append(lines[j][:240])
                    if len(picked) >= limit:
                        return picked
    return picked


def _read_log_tail(path_obj):
    size = path_obj.stat().st_size
    with path_obj.open("rb") as f:
        if size > MAX_LOG_TAIL_BYTES:
            f.seek(size - MAX_LOG_TAIL_BYTES)
        raw = f.read(MAX_LOG_TAIL_BYTES)
    lines = raw.decode("utf-8", errors="replace").splitlines()[-MAX_LOG_LINES:]
    return "\n".join(lines), size


def _read_journal_tail(unit):
    if not UNIT_RE.fullmatch(unit):
        raise ValueError("Invalid systemd user unit name")
    exe = shutil.which("journalctl")
    if not exe:
        raise ValueError("journalctl is not available")
    res = sp.run(
        [exe, "--user", "-u", unit, "-n", "80", "--no-pager"],
        stdin=sp.DEVNULL,
        stdout=sp.PIPE,
        stderr=sp.DEVNULL,
        timeout=8,
    )
    if res.returncode != 0:
        raise ValueError("Could not read user journal unit")
    raw = (res.stdout or b"")[-MAX_LOG_TAIL_BYTES:]
    text = raw.decode("utf-8", errors="replace")
    return text, len(raw)


def _send_alert(label, first_err):
    exe = shutil.which("omarchy-notification-send")
    if not exe:
        return False
    try:
        sp.run(
            [exe, "--app-name", "Model Scout", "Model Scout · Log Alert", f"{label}: {first_err[:80]}"],
            stdin=sp.DEVNULL,
            stdout=sp.DEVNULL,
            stderr=sp.DEVNULL,
            timeout=5,
        )
        return True
    except (OSError, sp.SubprocessError):
        return False


def analyze_log_tail(path="", unit="", question="", alert=False, notify=lambda _: None):
    """Read a bounded tail of a local log or user journal unit and diagnose root cause locally."""
    import conversation

    if unit:
        tail, total_bytes = _read_journal_tail(str(unit).strip())
        label = f"journal:{str(unit).strip()}"
    elif path:
        target = validate_log_path(path)
        tail, total_bytes = _read_log_tail(target)
        label = target.name
    else:
        raise ValueError("Provide a local log file path or user systemd unit")
    if not tail.strip():
        raise ValueError("Log tail is empty")
    frames = extract_error_frames(tail)
    q = str(question or "").strip()[:600]
    prompt = f"Analyze this bounded log tail from `{label}`.\n"
    if frames:
        prompt += "Detected error lines:\n" + "\n".join(frames) + "\n\n"
    prompt += "Log tail:\n" + tail[-8000:] + "\n\n"
    prompt += q or "Explain the root cause concisely and propose the minimal fix."
    notify(f"Analyzing {label}")
    ans = conversation.reply(
        dict(messages=[dict(role="user", content=prompt[:11500])], persona="Developer", limit=640),
        notify,
        None,
    )
    notified = False
    if alert and frames:
        notified = _send_alert(label, frames[0])
    return dict(
        text=ans.get("text", ""),
        source=label,
        bytesRead=min(total_bytes, MAX_LOG_TAIL_BYTES),
        errorFrames=frames,
        alertSent=notified,
        model=ans.get("title", ""),
        device=ans.get("device", ""),
    )


def summary():
    models = inventory.discover()
    has_vision = any(m.kind == "vision" and m.complete for m in models.values())
    return dict(
        windowReady=bool(shutil.which("hyprctl") and shutil.which("grim")) and has_vision,
        journalReady=bool(shutil.which("journalctl")),
    )


def dispatch(req, notify=lambda _: None):
    action = req.get("action", "status")
    if action == "status":
        return summary()
    if action == "window-info":
        return active_window_info()
    if action == "window-qa":
        return explain_active_window(
            question=req.get("question", ""),
            callouts=bool(req.get("callouts", False)),
            notify=notify,
        )
    if action == "log-analyze":
        return analyze_log_tail(
            path=req.get("path", ""),
            unit=req.get("unit", ""),
            question=req.get("question", ""),
            alert=bool(req.get("alert", False)),
            notify=notify,
        )
    raise ValueError("Unknown copilot action")
