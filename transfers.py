"""Durable, single-consumer transfers with validated byte ranges and independent controls."""
import volumes

import errno
import fcntl
import hashlib
import http.client
import os
import re
import shutil
import signal
import stat
import tempfile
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
import trending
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
    if not re.fullmatch("popular|trending|[a-f0-9]{16}", key) or not catalog.REPO.fullmatch(repo):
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
    trending.apply([row])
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


def identity(spec):
    pairs = sorted((size, digest) for _, size, digest in spec_files(spec))
    return inventory.key_for([pairs, spec.get("repair", "")])


def validate_spec(spec):
    files = spec_files(spec)
    if (
        not files
        or len(files) > 256
        or any(
            not inventory.DIGEST.fullmatch(f[2]) or not 0 < f[1] <= inventory.MAX_BLOB for f in files
        )
    ):
        raise ValueError("A complete checksum manifest is required")
    if "npu" in spec:
        title = local_models.bundle_info(spec["npu"])["title"] + " · NPU"
    else:
        row = spec["row"]
        if not row["public"] or row["gated"]:
            raise ValueError("Restricted model")
        title = row.get("title", row["repo"]) + " · " + row["quants"][0]["label"]
    return files, inventory.label(title)


def enqueue(spec):
    files, title = validate_spec(spec)
    key = identity(spec)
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
                title=title,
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
        elif action in ("earlier", "later") and state == "queued":
            position = records.index(job)
            direction = -1 if action == "earlier" else 1
            for index in range(position + direction, len(records) if direction > 0 else -1, direction):
                if records[index]["state"] == "queued":
                    records[position], records[index] = records[index], records[position]
                    break
            else:
                raise ValueError("Queue order changed · refresh")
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


def _file_state(path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(info.st_mode):
        raise ValueError("Invalid model file")
    # Link counts and ctime can change as other names for the same inode are saved.
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def _commit(folder, staged):
    """Publish verified files under the Library lock. Never write through an old hard link."""
    backup = None
    changed = []
    try:
        for part, dest, incoming, original in staged:
            if incoming is None or _file_state(dest) != original or _file_state(part) != incoming:
                raise ValueError("Model files changed during download · retry")
            if len(staged) == 1:
                part.replace(dest)
                return
            if backup is None:
                backup = Path(tempfile.mkdtemp(dir=folder, prefix=".scout-rollback-"))
            old = backup / dest.name
            changed.append((part, dest, incoming, original, old))
            if original is not None:
                try:
                    os.link(dest, old, follow_symlinks=False)
                except OSError as exc:
                    if exc.errno not in (errno.EOPNOTSUPP, errno.EPERM, errno.EMLINK):
                        raise
                    # Removable drives may not support hard links.
                    dest.rename(old)
            part.replace(dest)
    except BaseException:
        if backup is None:
            raise
        failed = False
        for part, dest, incoming, original, old in reversed(changed):
            try:
                current = _file_state(dest)
                if current == incoming:
                    if _file_state(part) is not None:
                        failed = True
                        continue
                    dest.rename(part)  # keep the verified bytes for Resume
                    current = None
                if current is None and original is not None and _file_state(old) == original:
                    old.rename(dest)
                elif current != original:
                    failed = True
            except (OSError, ValueError):
                failed = True
        if failed:
            raise ValueError(f"Repair interrupted · inspect originals in {backup.name}")
        shutil.rmtree(backup)
        raise
    if backup is not None:
        shutil.rmtree(backup)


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
        try:
            initial = part.lstat()
        except FileNotFoundError:
            initial = None
        if initial and not stat.S_ISREG(initial.st_mode):
            raise ValueError("Unsafe partial file")
        offset = initial.st_size if initial else 0
        if offset >= size:
            if scout.verify(part, size, digest):
                return
            part.unlink()
            offset = 0
        if offset and initial.st_nlink > 1:
            raise ValueError("Cannot resume into a shared file · cancel and retry")
        headers = {"User-Agent": catalog.USER_AGENT, "Accept-Encoding": "identity"}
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
                count = offset
                with part.open("r+b" if offset else "xb") as dst:
                    if offset:
                        # Recheck the opened file after waiting for the remote response.
                        opened = os.fstat(dst.fileno())
                        if (opened.st_nlink != 1 or opened.st_size != offset
                                or not os.path.samestat(opened, initial)):
                            raise ValueError("Partial file changed · retry")
                        while block := dst.read(4 * 1024**2):
                            h.update(block)
                            self.progress(done + offset, total)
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
        if folder.is_symlink() or folder.parent.is_symlink():
            raise ValueError("Invalid install directory")
        folder.mkdir(mode=0o700, exist_ok=True)
        names = {Path(name).name for name, _, _ in q["files"]}
        if (len(names) != len(q["files"]) or names.intersection({"", "..", "download.part"})
                or any(name.startswith(".scout-") for name in names)):
            raise ValueError("Incomplete or conflicting files")
        todo = []
        done = 0
        total = q["size"]
        need = 0
        sizes = {}
        for record, source in zip(q["files"], sources, strict=True):
            name, size, digest = record
            dest = folder / Path(name).name
            original = _file_state(dest)
            if scout.verify(dest, size, digest):
                done += size
                continue
            part = folder / (".scout-" + digest + ".part")
            if part in sizes:
                if sizes[part] != size:
                    raise ValueError("Conflicting sizes for identical content")
                need += size
                todo.append((record, source, dest, original, part, True))
                continue
            sizes[part] = size
            legacy = folder / "download.part"
            if not part.exists() and scout.verify(legacy, size, digest):
                legacy.rename(part)
            saved = part.stat().st_size if inventory.normal(part) else 0
            need += max(0, size - saved) if saved <= size else size
            todo.append((record, source, dest, original, part, False))
        if need and shutil.disk_usage(folder).free < need + catalog.GIB:
            raise ValueError("Not enough disk for remaining files plus 1 GiB")
        staged = []
        copies = (tempfile.TemporaryDirectory(dir=folder, prefix=".scout-copies-")
                  if len(todo) > len(sizes) else nullcontext())
        with copies as scratch:
            for (name, size, digest), (repo, sha), dest, original, part, duplicate in todo:
                if duplicate:
                    import storage
                    # Resume by digest, but publish one independent file per destination.
                    copy = Path(scratch) / dest.name
                    storage.copy_part(part, copy, digest, lambda _: self.progress(done, total))
                    part = copy
                else:
                    url = catalog.HF + repo + "/resolve/" + sha + "/" + quote(name)
                    self.fetch(url, part, name, size, digest, done, total)
                if name.lower().endswith(".gguf"):
                    with part.open("rb") as f:
                        if f.read(4) != b"GGUF":
                            part.unlink()
                            raise ValueError("Invalid GGUF header")
                staged.append((part, dest, _file_state(part), original))
                done += size
                self.progress(done, total, True)
            # Pause/cancel must leave the original installation untouched, even during repairs.
            update(self.key, "committing", done=total, speed=0, eta=None, message="Saving to Library")
            _commit(folder, staged)


def cleanup(spec):
    """Only remove the worker's own partial files and uncommitted Scout staging files."""
    if "npu" in spec:
        meta = local_models.bundles()[spec["npu"]]
        directory = local_models.managed_location(meta,strict=True)
        staging = False
    else:
        row = spec["row"]
        uid = spec.get("repair") or catalog.install_id(
            row["repo"], row["sha"], spec_files(spec), hardware.KINDS[row["group"]]
        )
        if not inventory.UID.fullmatch(uid):
            raise ValueError("Invalid install directory")
        target=volumes.location(uid,strict=True)
        staging=not target.exists()
        directory=catalog.CACHE/uid if staging else target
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


def preview(spec, progress=None):
    """Inspect local files before queuing. Only matching external candidates need hashing."""
    files, title = validate_spec(spec)
    match = ""
    managed = {}
    external = {}
    if "npu" in spec:
        key = spec["npu"]
        meta = local_models.bundles()[key]
        if (catalog.DATA/"removed"/("npu-"+key+".json")).exists():
            raise ValueError("Restore the earlier copy from Library storage first")
        local_models.managed_location(meta,strict=True)
        folder = local_models.location(meta)
        revision = meta["sha"]
        source = meta["repo"]
        license_id = "Pinned OpenVINO"
        if not spec.get("repair") and local_models.complete(folder, files, allow_links=True):
            match = "npu-" + key
    else:
        row = spec["row"]
        source = row["repo"]
        revision = row["sha"]
        license_id = row.get("license", "")
        kind = hardware.KINDS[row["group"]]
        uid = spec.get("repair") or catalog.install_id(source, revision, files, kind)
        if not inventory.UID.fullmatch(uid):
            raise ValueError("Invalid install directory")
        if (catalog.DATA/"removed"/(uid+".json")).exists():
            raise ValueError("Restore the earlier copy from Library storage first")
        folder = volumes.location(uid,strict=True)
        if not folder.exists():
            folder = catalog.CACHE / uid
        items = scout.installed()
        managed = catalog.local_files(items, catalog.DATA)
        if not spec.get("repair"):
            match = scout.matching_install(items, files, row["recipe"]) or ""
            if not match and kind in ("chat", "vision"):
                native = telemetry.native()
                supported = native["gpu"] if spec.get("target") == "GPU" else native["cpu"]
                if supported and (kind == "chat" or native["vision"]):
                    found = inventory.external_match(files, kind, progress)
                    if found:
                        match = found.key
        if not match:
            external = inventory.by_hash(inventory.external_entries(), files)
    if folder.is_symlink() or folder.parent.is_symlink():
        raise ValueError("Invalid target directory")
    destination = folder
    while not destination.exists() and destination != destination.parent:
        destination = destination.parent
    parts = []
    reusable = partial = copies = remaining = 0
    legacy = folder / "download.part"
    pending = set()
    for filename, size, digest in files:
        dest = folder / Path(filename).name
        staged = folder / (".scout-" + digest + ".part")
        left = size
        status = "Download"
        source_path=managed.get((size,digest))
        if not match and source_path and not dest.exists() and source_path.stat().st_dev!=destination.stat().st_dev:
            status="Local copy"
            copies+=size
            left=0
        elif match or source_path or inventory.normal(dest, size):
            status = "In Library" if match else "Reuse after verification"
            reusable += size
            left = 0
        elif (size, digest) in pending or ((size, digest) in external and not dest.exists()):
            status = "Local copy"
            copies += size
            left = 0
        elif inventory.normal(staged) and staged.stat().st_size <= size:
            saved = staged.stat().st_size
            partial += saved
            left -= saved
            status = "Resume" if left else "Verify staged file"
        elif legacy and inventory.normal(legacy, size):
            legacy = None
            status = "Verify staged file"
            partial += size
            left = 0
        if left or status == "Verify staged file":
            pending.add((size, digest))
        remaining += left
        parts.append(dict(name=filename, size=size, remaining=left, status=status))
    free = shutil.disk_usage(destination).free
    key = identity(spec)
    existing = next((j for j in snapshot() if j["id"] == key and j["state"] not in FINAL), None)
    need = remaining + copies
    required = need + catalog.GIB if need else 0
    return dict(
        title=title,
        source=source,
        revision=revision,
        license=license_id,
        files=parts,
        total=sum(f[1] for f in files),
        remaining=remaining,
        reusable=reusable,
        copies=copies,
        partial=partial,
        free=free,
        required=required,
        fits=required <= free,
        match=match,
        existing=existing["state"] if existing else "",
    )
