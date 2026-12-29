"""Model Scout hardware, local library and explicit install/start actions."""
import volumes

import errno
import fcntl
import hashlib
import http.client
import os
import re
import secrets
import shutil
import signal
import socket
import subprocess as sp
import sys
import time
from pathlib import Path
from urllib.error import URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

import catalog
import engines
import hardware
import inventory
import local_models
from catalog import CACHE, DATA, GIB, HF, emit, file_record, read, revision_info, save
from hardware import KINDS, plan, present, profile, summary

LIB = DATA / "library.json"
MEDIA = DATA / "media.json"
STATUS = CACHE / "status.json"
PREFIX = "io.github.xxtj1xx.model-scout-"


def status(message, busy=True, *, stopping=False):
    path = CACHE / "stop.json" if stopping else STATUS
    save(path, dict(message=message, busy=busy, pid=os.getpid(), at=time.time_ns()))


def active(uid):
    return CACHE / (uid + ".container")


def installed():
    return {**read(LIB, {}), **read(MEDIA, {})}


def container(uid):
    label = "io.github.xxtj1xx.model-scout"
    try:
        cid = sp.check_output(
            [
                "podman",
                "ps",
                "--no-trunc",
                "--filter",
                "label=" + label + "=" + PREFIX + uid,
                "--format",
                "{{.ID}}",
            ],
            stderr=sp.DEVNULL,
            text=True,
            timeout=12,
        ).strip()
    except (OSError, sp.SubprocessError) as exc:
        raise ValueError("Cannot check Podman · retry from Library") from exc
    if not cid:
        return None
    if not re.fullmatch("[0-9a-f]{64}", cid):
        raise ValueError("Unexpected Podman result · check running containers")
    return cid


def server_active(uid):
    if not shutil.which("podman") and not active(uid).exists():
        # A CPU-only installation never created a container.
        return False
    return bool(container(uid))


def files_present(uid, item):
    files = [[Path(n).name, size, d] for n, size, d in item.get("files", [])]
    return local_models.complete(volumes.location(uid,DATA/uid), files)


def matching_install(items, files, recipe):
    # A publisher can rename a file or push a new revision without changing weights.
    def identity(records):
        return sorted((size, digest) for _, size, digest in records)

    if files and all(f[2] for f in files):
        for uid, item in items.items():
            if (
                item.get("recipe", "") == recipe
                and identity(item.get("files", [])) == identity(files)
                and files_present(uid, item)
            ):
                return uid


def library():
    state = read(STATUS, {})
    stop = read(CACHE / "stop.json", {})
    for job, lock in ((state, "lock"), (stop, "stop.lock")):
        if job.get("busy"):
            try:
                with (CACHE / lock).open("r") as stream:
                    fcntl.flock(stream, fcntl.LOCK_SH | fcntl.LOCK_NB)
            except BlockingIOError:
                continue
            except FileNotFoundError:
                pass
            job.update(message="Interrupted · retry the action", busy=False)
    if stop.get("busy") or (not state.get("busy") and stop.get("at", 0) > state.get("at", 0)):
        state = stop
    items = installed()
    for uid, item in items.items():
        item["complete"] = files_present(uid, item)
        try:
            item["running"] = bool(container(uid))
        except ValueError:
            item["running"] = None
    return dict(items=items, stopping=bool(stop.get("busy")), **state)


def check_sources(row, q, spec=None):
    files = q["files"]
    sources = q.get("sources", [[row["repo"], row["sha"]]] * len(files))
    names = {Path(f[0]).name for f in files}
    if (
        not files
        or len(sources) != len(files)
        or len(names) != len(files)
        or q["size"] != sum(f[1] for f in files)
    ):
        raise ValueError("Incomplete or conflicting files")
    if spec:
        current = catalog.bundle((row["recipe"], spec))["quants"][0]
        if any(current[k] != q.get(k) for k in ("sources", "files", "roles")):
            raise ValueError("Pipeline changed · refresh the catalog")
        return sources
    checked = {}
    for record, (repo, sha) in zip(files, sources):
        if (repo, sha) not in checked:
            info = revision_info(repo, sha)
            checked[repo, sha] = {f["rfilename"]: file_record(f) for f in info["siblings"][:2500]}
        if checked[repo, sha].get(record[0]) != record:
            raise ValueError("Missing or changed file metadata")
    return sources


def verify(path, size, digest):
    return (
        path.is_file()
        and not path.is_symlink()
        and path.stat().st_size == size
        and engines.digest(path) == digest
    )


def download_deadline(size):
    return min(4 * 3600, max(900, size // (2**19)))


def download_timeout(*_):
    raise ValueError("Download timed out · retry Install")


def download(folder, q, sources):
    folder.mkdir(mode=0o700, exist_ok=True)
    tmp = folder / "download.part"
    # A worker can exit between the final write and the atomic rename.
    for name, size, digest in q["files"]:
        if verify(tmp, size, digest):
            with tmp.open("rb") as stream:
                if not name.lower().endswith(".gguf") or stream.read(4) == b"GGUF":
                    tmp.replace(folder / Path(name).name)
            break
    tmp.unlink(missing_ok=True)
    remaining = q["size"]
    complete = set()
    for name, size, digest in q["files"]:
        dest = folder / Path(name).name
        if verify(dest, size, digest):
            complete.add(name)
            remaining -= size
        else:
            dest.unlink(missing_ok=True)
    if shutil.disk_usage(folder).free < remaining + GIB:
        raise ValueError(f"Not enough disk · need {remaining / GIB + 1:.2f} GiB free")
    done = q["size"] - remaining
    for (name, size, digest), (repo, sha) in zip(q["files"], sources):
        if name in complete:
            continue
        dest = folder / Path(name).name
        url = HF + repo + "/resolve/" + sha + "/" + quote(name)
        checksum = hashlib.sha256()
        received = last = 0
        deadline = download_deadline(size)
        start = time.monotonic()
        # The CLI runs downloads in its main thread. Interrupt even a read
        # that never fills its buffer because bytes keep arriving slowly.
        previous = signal.signal(signal.SIGALRM, download_timeout)
        try:
            signal.setitimer(signal.ITIMER_REAL, deadline)
            with (
                urlopen(Request(url, headers={"User-Agent": catalog.USER_AGENT}), timeout=60) as src,
                tmp.open("xb") as out,
            ):
                while chunk := src.read(2**20):
                    if time.monotonic() - start > deadline:
                        download_timeout()
                    received += len(chunk)
                    if received > size or (
                        received == len(chunk)
                        and name.lower().endswith(".gguf")
                        and chunk[:4] != b"GGUF"
                    ):
                        raise ValueError("Invalid model data")
                    checksum.update(chunk)
                    out.write(chunk)
                    if time.monotonic() - last >= 1:
                        status(
                            f"Downloading {q['label']} · {(done + received) / q['size']:.1%} of {q['size'] / GIB:.2f} GiB"
                        )
                        last = time.monotonic()
                out.flush()
                os.fsync(out.fileno())
            if received != size or checksum.hexdigest() != digest:
                raise ValueError("Download interrupted or SHA-256 mismatch · retry Install")
            tmp.replace(dest)
            done += size
        finally:
            signal.setitimer(signal.ITIMER_REAL, 0)
            signal.signal(signal.SIGALRM, previous)
            tmp.unlink(missing_ok=True)


def reuse_files(folder, files, items, external=None, *, stage=False):
    available = catalog.local_files(items, DATA)
    if folder.is_symlink() or folder.parent.is_symlink():
        raise ValueError("Invalid install directory")
    for name, size, digest in files:
        source = available.get((size, digest))
        target = folder / Path(name).name
        if stage:
            # A repair must not expose even a locally reused file until the
            # rest of the bundle has passed verification.
            if target.exists() or target.is_symlink():
                continue
            target = folder / (".scout-" + digest + ".part")
        if not source and external and not target.exists():
            source = external.get((size, digest))
            if source and verify(source, size, digest):
                folder.mkdir(mode=0o700, exist_ok=True)
                # External files remain independent even if their owning application writes in place.
                if shutil.disk_usage(folder).free < size + GIB:
                    raise ValueError("Use the read-only Library entry or free disk space")
                with source.open("rb") as src, target.open("xb") as dst:
                    shutil.copyfileobj(src, dst, length=4 * 1024**2)
            continue
        if source and not target.exists():
            folder.mkdir(mode=0o700, exist_ok=True)
            try:
                os.link(source, target, follow_symlinks=False)
            except FileExistsError:
                pass
            except OSError as exc:
                if exc.errno not in (errno.EXDEV,errno.EOPNOTSUPP,errno.EMLINK):
                    raise ValueError("Cannot reuse local weights · check library storage") from exc
                # A hard link cannot cross volumes. Never silently redownload these bytes.
                import storage
                storage.ensure_space(folder,size)
                temporary=folder/(".copy-"+secrets.token_hex(8))
                try:
                    storage.copy_part(source,temporary,digest,lambda _:None)
                    if target.exists() or target.is_symlink():raise ValueError("Target changed · retry")
                    temporary.rename(target)
                finally:
                    temporary.unlink(missing_ok=True)
    # download() hashes every linked file before counting it as complete.


def install(
    key,
    repo,
    revision,
    number,
    hw,
    items,
    recipe="",
    *,
    snapshot=None,
    downloader=None,
    repair="",
    target="Auto",
    native=None,
):
    transfer = downloader or download
    if not re.fullmatch("popular|[0-9a-f]{16}", key):
        raise ValueError("Unknown catalog")
    rows = [snapshot] if snapshot else read(CACHE / (key + ".json"), {}).get("rows", [])
    row = next(
        (r for r in rows if r["repo"] == repo and r["sha"] == revision and r["recipe"] == recipe), None
    )
    if not row or not 0 <= int(number) < len(row["quants"]):
        raise ValueError("Refresh the catalog and select a quant")
    q = row["quants"][int(number)]
    kind = KINDS[row["group"]]
    specs = dict(engines.recipes())
    if downloader:
        import telemetry

        hw = hardware.for_catalog(hw, native or telemetry.native(), target)
    cost = plan(hw, row, q, specs)
    if not row["public"] or row["gated"] or not all(f[2] for f in q["files"]):
        raise ValueError("Requires public, ungated MIT/Apache files with SHA-256")
    if kind not in hw["runtimes"] and not repair:
        raise ValueError("No compatible runtime")
    if kind == "vision" and not q.get("projector"):
        raise ValueError("No matching projector")
    if kind in ("sdcpp", "acestep"):
        spec = specs.get(recipe)
        if (
            not spec
            or (not repair and spec["runtime"] != hw["runtimes"][kind]["stem"])
            or not q.get("sources")
        ):
            raise ValueError("No matching pipeline")
    if not repair and cost["rank"] == 2:
        raise ValueError("Model exceeds the memory budget")
    if not repair and (not hw["unified"] or cost["device"]) and hw["gpuFree"] is None:
        raise ValueError("Free GPU memory is unknown")
    existing = matching_install(items, q["files"], recipe)
    if existing and not repair:
        if downloader:
            model = next(inventory.model_entries({existing: items[existing]}, DATA), None)
            if not model:
                raise ValueError("Invalid library entry")
            inventory.verify(model)
        return existing
    uid = catalog.install_id(repo, revision, q["files"], kind)
    if repair:
        if (
            not inventory.UID.fullmatch(repair)
            or repair not in items
            or items[repair]["files"] != q["files"]
            or items[repair]["revision"] != revision
            or items[repair]["repo"] != repo
        ):
            raise ValueError("Installation changed · refresh Library")
        if server_active(repair):
            raise ValueError("Stop the server before repairing it")
        uid = repair
    if (DATA/"removed"/(uid+".json")).exists():
        raise ValueError("Restore the earlier copy from Library storage first")
    if not downloader:
        status("Checking licenses, file sizes and hashes…")
    sources = check_sources(row, q, specs.get(recipe))
    folder = volumes.location(uid,DATA/uid,strict=True)
    if volumes.moved(uid) and not folder.is_dir():
        raise ValueError("Restore the moved model or reconnect its drive first")
    available = None
    if downloader:
        available = inventory.by_hash(inventory.external_entries(), q["files"])
    if not folder.exists():
        staging = CACHE / uid
        reuse_files(staging, q["files"], items, available)
        transfer(staging, q, sources)
        staging.rename(folder)
    else:
        reuse_files(folder, q["files"], items, available, stage=downloader is not None)
        transfer(folder, q, sources)
    if uid in items and recipe:
        # Several backends share identical pinned files. Reinstalling on a
        # different GPU should reuse those bytes with today's matching recipe.
        items[uid].update(recipe=recipe, roles=q["roles"])
        save(MEDIA, {**read(MEDIA, {}), uid: items[uid]})
    elif uid not in items:
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        if any(x["port"] == port for x in items.values()):
            raise ValueError("Port conflict · retry")
        if not (DATA / "key").exists():
            with (DATA / "key").open("x") as stream:
                stream.write(secrets.token_hex(32))
        items[uid] = dict(
            id=PREFIX + uid,
            repo=repo,
            label=q["label"],
            port=port,
            weights=q["size"],
            kv=row["kv"],
            file=Path(q["files"][0][0]).name,
            ctx=row["ctx"],
            revision=revision,
            engine=kind,
            projector=q.get("projector"),
            files=q["files"],
            roles=q.get("roles", {}),
            recipe=recipe,
            sources=sources,
        )
        target = MEDIA if recipe else LIB
        save(target, {**read(target, {}), uid: items[uid]})
    return uid


def start(uid, items, hw):
    item = items[uid]
    if container(uid):
        return "Already running"
    kind = item.get("engine")
    engine = hw["runtimes"].get(kind)
    if not engine:
        raise ValueError("No verified runtime · refresh or reinstall")
    specs = dict(engines.recipes())
    if item["recipe"] and specs.get(item["recipe"], {}).get("runtime") != engine["stem"]:
        raise ValueError("Installed pipeline needs its original runtime")
    cost = plan(hw, item, {"size": item["weights"]}, specs)
    if cost["rank"] or (not hw["unified"] and hw["gpuFree"] is None):
        return "Installed · check free RAM and GPU memory, then Start from Library"
    item["variant"] = cost["variant"]
    folder = volumes.location(uid,DATA/uid,strict=True)
    status("Verifying local files…")
    for name, size, digest in item["files"]:
        if not verify(folder / Path(name).name, size, digest):
            raise ValueError("Missing or damaged weights · repeat Install")
    status("Starting server · checking authentication and readiness")
    key = (DATA / "key").read_text().strip()
    if not re.fullmatch("[a-f0-9]{64}", key):
        raise ValueError("Invalid plugin API key")
    cmd = engines.command(engine, item, folder)
    result = sp.check_output(cmd, env={**os.environ, engine["key"]: key}, text=True, timeout=45).strip()
    if not re.fullmatch("[0-9a-f]{64}", result):
        raise ValueError("Container failed to start")
    try:
        save(active(uid), result)
        for i in range(240):
            time.sleep(1)
            if i % 4 == 0 and not container(uid):
                raise ValueError("Server exited · check architecture and available memory")
            try:
                if engines.ready(item, key):
                    if kind == "chat":
                        return "Ready · /reload in pi, then /model → Model Scout"
                    return f"Ready · {kind} on 127.0.0.1:{item['port']} · see README for API"
            except (OSError, http.client.HTTPException):
                continue
        raise ValueError("Startup timed out · stopped server")
    except BaseException:
        sp.run(["podman", "stop", result], timeout=30)
        raise


def action(op, *args):
    CACHE.mkdir(parents=True, exist_ok=True)
    stopping = op == "stop"
    with (CACHE / ("stop.lock" if stopping else "lock")).open("w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        try:
            status("Stopping server…" if stopping else "Checking local runtime…", stopping=stopping)
            items = installed()
            if stopping:
                uid = args[0]
                if uid not in items:
                    raise ValueError("Unknown installation")
                cid = container(uid)
                if cid:
                    sp.run(["podman", "stop", cid], check=True, timeout=30, stdout=sp.DEVNULL)
                    active(uid).unlink(missing_ok=True)
                message = "Stopped"
            elif op == "npu-install":
                message = local_models.install(args[0], download)
            else:
                hw = profile()
                uid = install(*args[:4], hw, items, *args[4:]) if op == "install" else args[0]
                message = start(uid, items, profile() if op == "install" else hw)
            status(message, False, stopping=stopping)
        except (URLError, TimeoutError, ConnectionError, http.client.HTTPException):
            status(
                "Stop failed · retry"
                if stopping
                else "HF unreachable or download interrupted · retry Install to restart",
                False,
                stopping=stopping,
            )
        except Exception as exc:
            message = str(exc) if isinstance(exc, (ValueError, OSError)) else type(exc).__name__
            status("Failed · " + message[:120], False, stopping=stopping)


if __name__ == "__main__":
    os.umask(0o077)
    op, *args = sys.argv[1:]
    if op in ("scan", "browse"):
        hw = profile()
        hw["local"] = local_models.inventory(hw["free"])
        if op == "scan":
            emit(summary(hw))
        else:
            emit(dict(hardware=summary(hw)))
            catalog.catalog(*args, publish=lambda obj: emit(present(obj, hw)))
    elif op == "infer":
        try:
            from hardware import meminfo

            emit(
                dict(text=local_models.run(args[0], sys.stdin.read(), meminfo().get("MemAvailable", 0)))
            )
        except (ValueError, OSError) as exc:
            emit(dict(text=str(exc)))
    elif op == "library":
        emit(library())
    elif op in ("install", "start", "stop", "npu-install"):
        action(op, *args)
