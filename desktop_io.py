"""Ephemeral Wayland clipboard and region screenshot capture for local vision OCR."""

import os
import re
import secrets
import shutil
import subprocess as sp
import time
from pathlib import Path

import catalog
import studio

MAX_CAPTURE_BYTES = 8 * 1024**2
STALE_SECONDS = 1800
GEOM = re.compile(r"^\d+,\d+ \d+x\d+$")
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"


def captures_dir():
    d = catalog.CACHE / "captures"
    if d.is_symlink():
        raise ValueError("Unexpected captures directory")
    d.mkdir(mode=0o700, parents=True, exist_ok=True)
    return d


def prune_stale():
    now = time.time()
    for p in captures_dir().glob("capture-*.png"):
        try:
            if not p.is_symlink() and now - p.stat().st_mtime > STALE_SECONDS:
                p.unlink(missing_ok=True)
        except OSError:
            pass


def clear_captures():
    removed = 0
    for p in captures_dir().glob("capture-*.png"):
        try:
            if not p.is_symlink():
                p.unlink(missing_ok=True)
                removed += 1
        except OSError:
            pass
    return dict(removed=removed)


def _write_png(data):
    if not data or not data.startswith(PNG_MAGIC):
        raise ValueError("Expected PNG image data")
    if len(data) > MAX_CAPTURE_BYTES:
        raise ValueError("Image exceeds the 8 MiB local limit")
    out = captures_dir() / f"capture-{secrets.token_hex(6)}.png"
    with out.open("xb") as f:
        os.fchmod(f.fileno(), 0o600)
        f.write(data)
    return out


def clipboard_image():
    prune_stale()
    exe = shutil.which("wl-paste")
    if not exe:
        raise ValueError("Install wl-clipboard to paste screenshots")
    res = sp.run([exe, "--type", "image/png"], stdin=sp.DEVNULL, stdout=sp.PIPE, stderr=sp.DEVNULL, timeout=5)
    if res.returncode != 0 or not res.stdout:
        raise ValueError("No PNG image found in clipboard")
    out = _write_png(res.stdout)
    return dict(path=str(out), bytes=out.stat().st_size, source="clipboard")


def region_capture():
    prune_stale()
    grim = shutil.which("grim")
    slurp = shutil.which("slurp")
    if not grim or not slurp:
        raise ValueError("Install grim and slurp for region capture")
    sel = sp.run([slurp], stdin=sp.DEVNULL, stdout=sp.PIPE, stderr=sp.DEVNULL, timeout=30)
    if sel.returncode != 0:
        raise ValueError("Region selection cancelled")
    geom = sel.stdout.decode("utf-8", errors="replace").strip()
    if not GEOM.fullmatch(geom):
        raise ValueError("Invalid screen region geometry")
    out = captures_dir() / f"capture-{secrets.token_hex(6)}.png"
    res = sp.run([grim, "-g", geom, str(out)], stdin=sp.DEVNULL, stdout=sp.DEVNULL, stderr=sp.DEVNULL, timeout=10)
    if res.returncode != 0 or not out.is_file():
        out.unlink(missing_ok=True)
        raise ValueError("Region capture failed")
    try:
        os.chmod(out, 0o600)
    except OSError:
        pass
    data = out.read_bytes()
    if not data.startswith(PNG_MAGIC) or len(data) > MAX_CAPTURE_BYTES:
        out.unlink(missing_ok=True)
        raise ValueError("Captured image is invalid or too large")
    return dict(path=str(out), bytes=len(data), source="region")


def dispatch(req, notify=lambda _: None):
    action = req.get("action")
    if action == "clipboard-image":
        return clipboard_image()
    if action == "clear":
        return clear_captures()
    if action == "clipboard-ocr":
        notify("Reading clipboard image")
        cap = clipboard_image()
        try:
            return studio.ocr(cap["path"], notify)
        finally:
            Path(cap["path"]).unlink(missing_ok=True)
    if action == "region-ocr":
        notify("Select a screen region")
        cap = region_capture()
        try:
            return studio.ocr(cap["path"], notify)
        finally:
            Path(cap["path"]).unlink(missing_ok=True)
    raise ValueError("Unknown desktop action")
