"""Durable, single-consumer transfers with validated byte ranges and independent controls."""

import fcntl
import hashlib
import http.client
import os
import re
import shutil
import signal
import time
from contextlib import contextmanager, nullcontext
from pathlib import Path
from urllib.error import URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

import catalog
import hardware
import inventory
import local_models
import scout
import telemetry
import workloads

ACTIVE = ("checking", "downloading", "pausing", "cancelling", "committing")
PENDING = ("queued", "paused", "interrupted", "error")
FINAL = ("complete", "cancelled")


class Control(Exception):
    pass


def root():
    return catalog.state_dir() / "transfers"


@contextmanager
def guard(name, blocking=True):
    root().mkdir(mode=0o700, parents=True, exist_ok=True)
    with (root() / name).open("a") as stream:
        try:
            fcntl.flock(stream, fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB))
        except BlockingIOError:
            yield False
            return
        yield stream


def jobs():
    path = root() / "jobs.json"
    items = catalog.read(path) if path.exists() else []
    if not isinstance(items, list) or any(
        not isinstance(j, dict)
        or not isinstance(j.get("id"), str)
        or not inventory.UID.fullmatch(j["id"])
        or j.get("state") not in ACTIVE + PENDING + FINAL
        for j in items
    ):
        raise ValueError("Invalid download index")
    return items


def store(items):
    catalog.save(root() / "jobs.json", items)


def snapshot():
    with guard("index"):
        items = jobs()
        with guard("worker", False) as idle:
            if idle:
                for job in items:
                    if job["state"] in ACTIVE or (
                        job["state"] == "queued" and time.time() - job.get("queuedAt", 0) > 5
                    ):
                        job.update(
                            state="interrupted",
                            message="Worker stopped · resume to continue",
                            speed=0,
                            eta=None,
                        )
        return items


def cached_request(key, repo, revision, index, recipe="", fingerprint="", target="Auto"):
    if not re.fullmatch("popular|[a-f0-9]{16}", key) or not catalog.REPO.fullmatch(repo):
        raise ValueError("Invalid catalog selection")
    data = catalog.read(catalog.CACHE / (key + ".json"), {})
    row = next(
        (
            r
            for r in data.get("rows", [])
            if (r["repo"], r["sha"], r["recipe"]) == (repo, revision, recipe)
        ),
        None,
    )
    if not row or not 0 <= int(index) < len(row["quants"]):
        raise ValueError("Refresh the catalog to select this model")
    q = row["quants"][int(index)]
    if (
        fingerprint
        and catalog.install_id(repo, revision, q["files"], hardware.KINDS[row["group"]]) != fingerprint
    ):
        raise ValueError("Files changed · review the selection again")
    return dict(row={**row, "quants": [q]}, target=target)


def spec_files(spec):
    if "npu" in spec:
        return local_models.bundles()[spec["npu"]]["files"]
    return spec["row"]["quants"][0]["files"]


def enqueue(spec):
    files = spec_files(spec)
    if (
        not files
        or len(files) > 256
        or any(
            not inventory.DIGEST.fullmatch(f[2]) or not 0 < f[1] <= inventory.MAX_BLOB for f in files
        )
    ):
        raise ValueError("A complete checksum manifest is required")
    identity = sorted((size, digest) for name, size, digest in files)
    if "npu" in spec:
        title = local_models.bundle_info(spec["npu"])["title"] + " · NPU"
    else:
        row = spec["row"]
        if not row["public"] or row["gated"]:
            raise ValueError("Restricted model")
        title = row.get("title", row["repo"]) + " · " + row["quants"][0]["label"]
    key = inventory.key_for([identity, spec.get("repair", "")])
    with guard("index"):
        records = jobs()
        existing = next((r for r in records if r["id"] == key), None)
        if existing and existing["state"] not in FINAL:
            raise ValueError("Already in Downloads · resume or clear that entry")
        if sum(r["state"] not in FINAL for r in records) >= 30:
            raise ValueError("Queue full · clear completed or unwanted jobs")
        catalog.save(root() / (key + ".json"), spec)
        records = [r for r in records if r["id"] != key]
        records.append(
            dict(
                id=key,
                title=inventory.label(title),
                state="queued",
                created=time.time(),
                queuedAt=time.time(),
                total=sum(f[1] for f in files),
                done=0,
                speed=0,
                eta=None,
                message="Queued",
            )
        )
        # Keep the latest finished transfers and all unfinished jobs.
        old = [r for r in records if r["state"] in FINAL][:-60]
        store([r for r in records if r not in old])
        for item in old:
            (root() / (item["id"] + ".json")).unlink(missing_ok=True)
    return key


def control(key, action):
    if not inventory.UID.fullmatch(key):
        raise ValueError("Invalid transfer")
    with guard("index"):
        records = jobs()
        job = next((r for r in records if r["id"] == key), None)
        if not job:
            raise ValueError("Transfer no longer exists")
        state = job["state"]
        with guard("worker", False) as idle:
            if idle and state in ACTIVE:
                state = "interrupted"
        if action == "pause" and state in ("checking", "downloading", "queued"):
            job.update(
                state="paused" if state == "queued" else "pausing", message="Paused", speed=0, eta=None
            )
        elif action == "resume" and state in PENDING:
            job.update(state="queued", queuedAt=time.time(), message="Queued", speed=0, eta=None)
        elif action == "cancel" and state in PENDING + ("checking", "downloading", "pausing"):
            job.update(state="cancelling", message="Cancelling", speed=0, eta=None)
        elif action == "clear" and state in FINAL:
            records.remove(job)
            (root() / (key + ".json")).unlink(missing_ok=True)
        else:
            raise ValueError("Transfer status changed · refresh")
        store(records)


def update(key, state, *, force=False, **changes):
    with guard("index"):
        records = jobs()
        job = next(r for r in records if r["id"] == key)
        if not force and job["state"] in ("pausing", "cancelling"):
            raise Control(job["state"])
        job.update(state=state, **changes)
        store(records)


def validate_range(src, offset, size):
    status = getattr(src, "status", 200)
    if status == 200:
        return 0
    if status == 206:
        header = src.headers.get("Content-Range", "")
        if header == f"bytes {offset}-{size - 1}/{size}":
            return offset
    raise ValueError("Invalid resume response · retry")


class Transfer:
    def __init__(self, key):
        self.key = key
        self.last = 0
        self.speed = 0.0
        self.received = 0
        self.base = time.monotonic()

    def progress(self, done, total, force=False):
        now = time.monotonic()
        if not force and now - self.last < 0.35:
            return
        self.last = now
        if now - self.base > 0.25:
            speed = self.received / (now - self.base)
            self.speed = 0.25 * self.speed + 0.75 * speed if self.speed else speed
            self.base = now
            self.received = 0
        update(
            self.key,
            "downloading",
            done=done,
            speed=round(self.speed),
            eta=round((total - done) / self.speed) if self.speed > 0 else None,
            message="Downloading" if done < total else "Checking files",
        )

    def fetch(self, url, part, name, size, digest, done, total):
        if part.is_symlink() or (part.exists() and not part.is_file()):
            raise ValueError("Unsafe partial file")
        offset = part.stat().st_size if part.exists() else 0
        if offset >= size:
            if scout.verify(part, size, digest):
                return
            part.unlink()
            offset = 0
        headers = {"User-Agent": "ModelScout/3.0", "Accept-Encoding": "identity"}
        if offset:
            headers["Range"] = f"bytes={offset}-"
        self.progress(done + offset, total, True)
        previous = signal.signal(signal.SIGALRM, scout.download_timeout)
        try:
            signal.setitimer(signal.ITIMER_REAL, scout.download_deadline(size))
            with urlopen(Request(url, headers=headers), timeout=20) as src:
                saved = offset
                offset = validate_range(src, offset, size)
                if shutil.disk_usage(part.parent).free < size - saved + catalog.GIB:
                    raise ValueError("Not enough disk for the remaining bytes")
                self.progress(done + offset, total, True)
                if not offset and part.exists():
                    part.unlink()
                h = hashlib.sha256()
                if offset:
                    with part.open("rb") as old:
                        while block := old.read(4 * 1024**2):
                            h.update(block)
                            self.progress(done + offset, total)
                count = offset
                with part.open("ab" if offset else "xb") as dst:
                    read = getattr(src, "read1", src.read)
                    while block := read(1024**2):
                        count += len(block)
                        if count > size:
                            raise ValueError("Transfer exceeded pinned size")
                        h.update(block)
                        dst.write(block)
                        self.received += len(block)
                        self.progress(done + count, total)
                    dst.flush()
                    os.fsync(dst.fileno())
                if count != size:
                    raise ValueError("Transfer interrupted · resume to continue")
                if h.hexdigest() != digest:
                    part.unlink()
                    raise ValueError("SHA-256 mismatch · invalid bytes discarded")
        finally:
            signal.setitimer(signal.ITIMER_REAL, 0)
            signal.signal(signal.SIGALRM, previous)

    def download(self, folder, q, sources):
        if folder.is_symlink():
            raise ValueError("Invalid install directory")
        folder.mkdir(mode=0o700, exist_ok=True)
        todo = []
        done = 0
        total = q["size"]
        need = 0
        for record, source in zip(q["files"], sources, strict=True):
            name, size, digest = record
            dest = folder / Path(name).name
            if dest.is_symlink():
                raise ValueError("Invalid model file")
            if scout.verify(dest, size, digest):
                done += size
                continue
            part = folder / (".scout-" + digest + ".part")
            legacy = folder / "download.part"
            if not part.exists() and scout.verify(legacy, size, digest):
                legacy.rename(part)
            saved = part.stat().st_size if inventory.normal(part) else 0
            need += max(0, size - saved) if saved <= size else size
            todo.append((record, source, dest, part))
        if need and shutil.disk_usage(folder).free < need + catalog.GIB:
            raise ValueError("Not enough disk for remaining files plus 1 GiB")
        staged = []
        for (name, size, digest), (repo, sha), dest, part in todo:
            url = catalog.HF + repo + "/resolve/" + sha + "/" + quote(name)
            self.fetch(url, part, name, size, digest, done, total)
            if name.lower().endswith(".gguf"):
                with part.open("rb") as f:
                    if f.read(4) != b"GGUF":
                        part.unlink()
                        raise ValueError("Invalid GGUF header")
            staged.append((part, dest))
            done += size
            self.progress(done, total, True)
        # Pause/cancel must leave the original installation untouched, even during repairs.
        update(self.key, "committing", done=total, speed=0, eta=None, message="Saving to Library")
        for part, dest in staged:
            part.replace(dest)


def cleanup(spec):
    """Only remove the worker's own partial files and uncommitted Scout staging files."""
    if "npu" in spec:
        meta = local_models.bundles()[spec["npu"]]
        directory = catalog.DATA / "npu" / meta["repo"].split("/")[1]
        staging = False
    else:
        row = spec["row"]
        uid = spec.get("repair") or catalog.install_id(
            row["repo"], row["sha"], spec_files(spec), hardware.KINDS[row["group"]]
        )
        if not inventory.UID.fullmatch(uid):
            raise ValueError("Invalid install directory")
        staging = not (catalog.DATA / uid).exists()
        directory = (catalog.CACHE if staging else catalog.DATA) / uid
    if directory.is_symlink() or directory.parent.is_symlink():
        return
    for name, size, digest in spec_files(spec):
        if not inventory.DIGEST.fullmatch(digest):
            continue
        (directory / (".scout-" + digest + ".part")).unlink(missing_ok=True)
        if staging:
            (directory / Path(name).name).unlink(missing_ok=True)
    if staging or ("npu" in spec and not spec.get("repair")):
        try:
            directory.rmdir()
        except OSError:
            pass


def perform(job):
    key = job["id"]
    spec = catalog.read(root() / (key + ".json"))
    if not isinstance(spec, dict):
        raise ValueError("Transfer request unavailable · clear and add again")
    transfer = Transfer(key)
    catalog.CACHE.mkdir(mode=0o700, parents=True, exist_ok=True)
    guard_model = workloads.model_lock(spec["repair"]) if spec.get("repair") else nullcontext()
    with (catalog.CACHE / "lock").open("a") as lock, guard_model:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            update(key, "checking", message="Verifying sources and local files")
            prefs = inventory.small_json(catalog.state_dir() / "preferences.json", {})
            if prefs.get("online", True) is not True:
                update(key, "paused", speed=0, eta=None, message="Offline · resume when online")
                return
            if "npu" in spec:
                uid = "npu-" + spec["npu"]
                message = local_models.install(
                    spec["npu"], transfer.download, repair=bool(spec.get("repair"))
                )
            else:
                row = spec["row"]
                kind = hardware.KINDS[row["group"]]
                items = scout.installed()
                files = spec_files(spec)
                native = telemetry.native()
                supported = native["gpu"] if spec.get("target") == "GPU" else native["cpu"]
                external = None
                if (
                    not spec.get("repair")
                    and supported
                    and (kind == "chat" or (kind == "vision" and native["vision"]))
                    and not scout.matching_install(items, files, row["recipe"])
                ):
                    external = inventory.external_match(files, kind)
                if external:
                    uid = external.key
                    message = "Already downloaded · available in " + external.source
                else:
                    uid = scout.install(
                        "popular",
                        row["repo"],
                        row["sha"],
                        0,
                        hardware.profile(),
                        items,
                        row["recipe"],
                        snapshot=row,
                        downloader=transfer.download,
                        repair=spec.get("repair", ""),
                        target=spec.get("target", "Auto"),
                        native=native,
                    )
                    if not uid:
                        raise ValueError("Could not save to Library")
                    message = "Ready in Library"
            update(key, "complete", done=job["total"], speed=0, eta=None, message=message, modelKey=uid)
        except Exception as exc:
            # Respect controls received while waiting on the network, including a failing request.
            with guard("index"):
                records = jobs()
                current = next(r for r in records if r["id"] == key)
                if current["state"] == "cancelling":
                    cleanup(spec)
                    current.update(state="cancelled", speed=0, eta=None, message="Cancelled")
                elif current["state"] == "pausing":
                    current.update(state="paused", speed=0, eta=None, message="Paused")
                else:
                    if isinstance(
                        exc, (URLError, TimeoutError, ConnectionError, http.client.HTTPException)
                    ):
                        message = "Connection interrupted · resume when online"
                    else:
                        message = (
                            str(exc)[:160]
                            if isinstance(exc, ValueError)
                            else "Transfer failed · check storage and retry"
                        )
                    current.update(state="error", speed=0, eta=None, message=message)
                store(records)


def drain():
    """Hand off under the index lock so an enqueue cannot miss a retiring worker."""
    with guard("worker", False) as leader:
        if not leader:
            return
        recovering = True
        while True:
            with guard("index"):
                records = jobs()
                if recovering:
                    for entry in records:
                        if entry["state"] in ACTIVE and entry["state"] != "cancelling":
                            entry.update(
                                state="interrupted",
                                message="Worker stopped · resume to continue",
                                speed=0,
                                eta=None,
                            )
                    store(records)
                    recovering = False
                job = next((r for r in records if r["state"] == "cancelling"), None)
                job = job or next((r for r in records if r["state"] == "queued"), None)
                if not job:
                    fcntl.flock(leader, fcntl.LOCK_UN)
                    return
                if job["state"] == "queued":
                    job.update(state="checking", message="Checking local files", speed=0, eta=None)
                    store(records)
            try:
                perform(job)
            except Exception as exc:
                if isinstance(
                    exc, (URLError, TimeoutError, ConnectionError, http.client.HTTPException)
                ):
                    message = "Connection interrupted · resume when online"
                else:
                    message = (
                        str(exc)[:160]
                        if isinstance(exc, ValueError)
                        else "Transfer failed · check storage and retry"
                    )
                update(job["id"], "error", force=True, speed=0, eta=None, message=message)
