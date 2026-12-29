"""Ownership checks, reversible removal and metadata-only update discovery."""
import volumes

import fcntl
import json
import re
import shutil
import subprocess
import time
from contextlib import contextmanager
from pathlib import Path

import catalog
import engines
import hardware
import inventory
import local_models
import scout
import telemetry
import transfers
import workloads


@contextmanager
def exclusive():
    catalog.CACHE.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (catalog.CACHE / "lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError("Wait for the current Library operation") from None
        yield


def record_for(key):
    if not inventory.UID.fullmatch(key):
        raise ValueError("Invalid managed model")
    for name in ("library.json", "media.json"):
        path = catalog.DATA / name
        entries = inventory.small_json(path, {})
        if key in entries:
            return path, entries, entries[key]
    raise ValueError("Model no longer installed")


def transfer_pending():
    return any(j["state"] not in transfers.FINAL for j in transfers.snapshot())


def owned_folder(key):
    if key.startswith("npu-") and key[4:] in local_models.bundles():
        return local_models.managed_location(local_models.bundles()[key[4:]],strict=True)
    if inventory.UID.fullmatch(key):
        return volumes.location(key,strict=True)
    raise ValueError("External library entries are read-only")


def receipt_root():
    return catalog.DATA / "removed"


def recovery(key):
    if volumes.moved(key):
        return owned_folder(key).parent/(".removed-"+key)
    return receipt_root()/key


def validate_folder(folder, files):
    if (
        catalog.DATA.is_symlink()
        or folder.is_symlink()
        or folder.parent.is_symlink()
        or not folder.is_dir()
    ):
        raise ValueError("Unexpected model directory")
    if not isinstance(files, list) or not files or len(files) > 256:
        raise ValueError("Unexpected file list")
    expected = set()
    for f in files:
        if (
            not isinstance(f, (tuple, list))
            or len(f) != 3
            or not isinstance(f[0], str)
            or not isinstance(f[1], int)
            or not 0 < f[1] <= inventory.MAX_BLOB
            or not isinstance(f[2], str)
            or not inventory.DIGEST.fullmatch(f[2])
            or not Path(f[0]).name
            or Path(f[0]).name in ("..", ".")
        ):
            raise ValueError("Unexpected file record")
        expected.add(Path(f[0]).name)
    if len(expected) != len(files):
        raise ValueError("Duplicate file record")
    if any(p.name not in expected or not p.is_file() or p.is_symlink() for p in folder.iterdir()):
        raise ValueError("Unrecognized files · inspect this folder manually")


def remove(key, signature):
    """Keep the receipt and files until the user explicitly purges this one item."""
    with exclusive(), workloads.model_lock(key):
        model = inventory.discover().get(key)
        if not model or not model.managed or not signature or signature != model.signature:
            raise ValueError("Only unchanged Scout installations can be removed")
        if transfer_pending():
            raise ValueError("Finish or cancel pending downloads first")
        folder = owned_folder(key)
        if model.uid:
            index, items, record = record_for(key)
            files = record["files"]
            if scout.server_active(key):
                raise ValueError("Stop this server before removal")
        else:
            index = record = None
            files = local_models.bundles()[model.npu]["files"]
        validate_folder(folder, files)
        root = receipt_root()
        if root.is_symlink():
            raise ValueError("Invalid recovery directory")
        root.mkdir(mode=0o700, exist_ok=True)
        dest = recovery(key)
        receipt = root / (key + ".json")
        if dest.exists() or receipt.exists():
            raise ValueError("Resolve the earlier removed copy first")
        catalog.save(
            receipt,
            dict(
                key=key,
                title=model.title,
                record=record,
                index=index.name if index else "",
                at=int(time.time()),
                files=files,
            ),
        )
        try:
            folder.rename(dest)
            if index:
                del items[key]
                catalog.save(index, items)
        except Exception:
            if dest.exists() and not folder.exists():
                dest.rename(folder)
            receipt.unlink(missing_ok=True)
            raise
    return "Moved to Recently removed · restore or delete to free space"


def receipt(key):
    folder = owned_folder(key)
    path = receipt_root() / (key + ".json")
    record = inventory.small_json(path)
    if (
        not record
        or record.get("key") != key
        or record.get("index") not in ("library.json", "media.json", "")
    ):
        raise ValueError("Invalid recovery record")
    if key.startswith("npu-"):
        if (
            record["index"]
            or record.get("record")
            or record.get("files") != local_models.bundles()[key[4:]]["files"]
        ):
            raise ValueError("Invalid NPU recovery record")
    elif (
        not record["index"]
        or not isinstance(record.get("record"), dict)
        or record["record"].get("files") != record.get("files")
        or not isinstance(record["record"].get("port"), int)
    ):
        raise ValueError("Invalid Library recovery record")
    validate_folder(recovery(key), record.get("files"))
    return folder, path, record


def removed():
    root = receipt_root()
    result = []
    for path in list(root.glob("*.json"))[:512]:
        try:
            _, _, item = receipt(path.stem)
            parts = list(recovery(path.stem).iterdir())
            size = sum(p.stat().st_size for p in parts if p.stat().st_nlink == 1)
            result.append(
                dict(key=path.stem, title=inventory.label(item["title"]), size=size, at=item["at"])
            )
        except (KeyError, ValueError, TypeError, OSError):
            continue
    return result


def restore(key):
    with exclusive():
        folder, path, info = receipt(key)
        if (
            folder.parent.is_symlink()
            or folder.exists()
            or folder.is_symlink()
            or key in scout.installed()
        ):
            raise ValueError("A new copy is installed · will not overwrite it")
        index = None
        if info["index"]:
            index = catalog.DATA / info["index"]
            items = inventory.small_json(index) if index.exists() else {}
            if items is None:
                raise ValueError("Cannot safely read the Library")
            entry = info["record"]
            if any(item["port"] == entry["port"] for item in scout.installed().values()):
                raise ValueError("Port already in use · cannot restore")
            items[key] = entry
        source = recovery(key)
        source.rename(folder)
        try:
            if index:
                catalog.save(index, items)
        except Exception:
            folder.rename(source)
            raise
        path.unlink()
    return "Restored to Library"


def purge(key, confirmed):
    with exclusive():
        _, path, info = receipt(key)
        if confirmed != str(info["at"]):
            raise ValueError("Review this removal again")
        folder = recovery(key)
        for p in folder.iterdir():
            p.unlink()
        folder.rmdir()
        volumes.forget(key)
        path.unlink()
    return "Removed permanently"


def orphan_parts():
    # Only legacy, unclaimed staging files. Managed transfer parts have their own cancel action.
    found = []
    for path in catalog.CACHE.glob("????????????????/download.part"):
        if (
            inventory.UID.fullmatch(path.parent.name)
            and inventory.normal(path)
            and not path.parent.is_symlink()
            and not (catalog.DATA / path.parent.name).exists()
        ):
            found.append(
                dict(
                    key=path.parent.name,
                    size=path.stat().st_size,
                    stamp=inventory.key_for(inventory.fingerprint(path)),
                )
            )
    return found


def clear_part(key, stamp):
    with exclusive():
        if transfer_pending():
            raise ValueError("Finish pending downloads first")
        item = next((p for p in orphan_parts() if p["key"] == key and p["stamp"] == stamp), None)
        if not item:
            raise ValueError("This partial file has changed")
        (catalog.CACHE / key / "download.part").unlink()
    return "Old partial file deleted"


def repair_spec(key):
    if key.startswith("npu-"):
        folder = owned_folder(key)
        if not folder.is_dir():
            raise ValueError("Only Scout-managed models can be repaired")
        return dict(npu=key[4:], repair=key)
    _, _, item = record_for(key)
    if item.get("imported"): raise ValueError("Replace damaged local files by importing the original again")
    group = hardware.KINDS.index(item["engine"])
    q = dict(
        label=item["label"],
        files=item["files"],
        size=item["weights"],
        roles=item.get("roles", {}),
        projector=item.get("projector"),
    )
    if item.get("recipe"):
        spec = dict(engines.recipes()).get(item["recipe"])
        if not spec:
            raise ValueError("The original recipe is unavailable")
        current = catalog.bundle((item["recipe"], spec))["quants"][0]
        if current["files"] != item["files"]:
            raise ValueError("Recipe changed · review it in Discover")
        q = current
    row = dict(
        repo=item["repo"],
        sha=item["revision"],
        recipe=item["recipe"],
        group=group,
        ctx=item["ctx"],
        kv=item["kv"],
        public=True,
        gated=False,
        quants=[q],
    )
    return dict(row=row, repair=key)


def update_candidates(key, item, hw):
    if item.get("imported"):return []
    if item.get("recipe"):
        spec = dict(engines.recipes()).get(item["recipe"])
        if not spec:
            return []
        row = catalog.bundle((item["recipe"], spec))
    else:
        if not catalog.REPO.fullmatch(item["repo"]):
            return []
        row = catalog.detail(item["repo"])
    if not row or row["repo"].lower() != item["repo"].lower():
        return []
    installed = sorted((f[1], f[2]) for f in item["files"])
    from recommend import quality

    tier = quality(row, dict(label=item["label"], files=item["files"]))[0]
    new = []
    for q in row["quants"]:
        if not row["public"] or row["gated"] or not all(f[2] for f in q["files"]):
            continue
        if row["group"] == 1 and not q.get("projector"):
            continue
        if sorted((f[1], f[2]) for f in q["files"]) == installed:
            continue
        score = quality(row, q)[0]
        changed = q["label"] == item["label"] and row["sha"] != item["revision"]
        upgrade = (
            score > tier
            and score >= 2
            and hardware.plan(hw, row, q, dict(engines.recipes()))["rank"] == 0
        )
        if not (changed or upgrade):
            continue
        new.append((changed, score, -q["size"], q))
    if not new:
        return []
    changed, _, _, q = max(new, key=lambda t: t[:3])
    pinned = dict(row, quants=[q])
    available = catalog.local_files(scout.installed(), catalog.DATA)
    remaining = catalog.download_bytes(row, q, hardware.KINDS[row["group"]], available)
    return [
        dict(
            key=key,
            repo=row["repo"],
            revision=row["sha"],
            original=item["revision"],
            reason="Revision available" if changed else "Alternative quantization",
            quant=q["label"],
            size=q["size"],
            remaining=remaining,
            spec=dict(row=pinned),
        )
    ]


def check_updates():
    import concurrent.futures as futures

    hw = hardware.for_catalog(hardware.profile(), telemetry.native())
    items = scout.installed()
    rows = []
    failed = set()
    with futures.ThreadPoolExecutor(3) as pool:
        work = {pool.submit(update_candidates, k, item, hw): k for k, item in list(items.items())[:64]}
        for job, key in work.items():
            try:
                rows.extend(job.result())
            except (OSError, KeyError, ValueError, TypeError, IndexError):
                failed.add(key)
    # Keep only requests that actually failed. Successful empty checks clear old offers.
    if failed:
        rows.extend(dict(x, stale=True) for x in updates(True)["rows"] if x["key"] in failed)
    errors = len(failed) + max(0, len(items) - 64)
    catalog.save(catalog.CACHE / "updates.json", dict(rows=rows, errors=errors, at=int(time.time())))
    count = len(updates()["rows"])
    return f"{count} update options · {errors} checks unavailable"


def updates(include_specs=False):
    info = catalog.read(catalog.CACHE / "updates.json", dict(rows=[], errors=0, at=0))
    items = scout.installed()
    rows = []
    for x in info["rows"]:
        if items.get(x["key"], {}).get("revision") != x["original"]:
            continue
        q = x["spec"]["row"]["quants"][0]
        if scout.matching_install(items, q["files"], x["spec"]["row"]["recipe"]):
            continue
        rows.append(x if include_specs else {k: v for k, v in x.items() if k != "spec"})
    return dict(info, rows=rows)


def update_spec(key, revision):
    for row in updates(True)["rows"]:
        if row["key"] == key and row["revision"] == revision:
            return row["spec"]
    raise ValueError("Check updates again")


def settings():
    stored = inventory.small_json(catalog.state_dir() / "preferences.json", {})
    return dict(
        autoUpdates=stored.get("autoUpdates") is True,
        online=stored.get("online", True) is True,
        coolMode=stored.get("coolMode") is True,
    )


def preference(name, value):
    prefs = settings()
    if name not in prefs or value not in ("on", "off"):
        raise ValueError("Invalid setting")
    prefs[name] = value == "on"
    if not prefs["online"]:
        prefs["autoUpdates"] = False
    catalog.save(catalog.state_dir() / "preferences.json", prefs)
    return "Preferences saved"


def diagnostics(hw, models):
    # An allowlist. Never copy logs, model names, identifiers, paths, prompts or environment variables.
    sensors = hw["sensors"]
    jobs = transfers.snapshot()
    return dict(
        version=catalog.read(catalog.ROOT / "manifest.json")["version"],
        cpu=bool(hw["native"]["cpu"]),
        gpu=bool(hw["native"]["gpu"]),
        npu=bool(hw["local"]["device"]["ready"]),
        unified=bool(hw["unified"]),
        podman=bool(shutil.which("podman")),
        runtimes=sorted(set(hw["runtimes"]) & set(hardware.KINDS)),
        ramGiB=round(hw["total"] / catalog.GIB),
        availableGiB=round(sensors["available"] / catalog.GIB),
        diskGiB=round(hw["disk"] / catalog.GIB),
        hot=bool(sensors["hot"]),
        managed=sum(m.managed for m in models.values()),
        external=sum(not m.managed for m in models.values()),
        incomplete=sum(not m.complete for m in models.values()),
        downloads={k: sum(j["state"] == k for j in jobs) for k in ("paused", "error", "interrupted")},
    )


def export_report():
    dest = Path.home() / "Downloads"
    dest.mkdir(exist_ok=True)
    path = dest / time.strftime("model-scout-%Y%m%d-%H%M%S.json")
    report = diagnostics(telemetry.overview(), inventory.discover())
    with path.open("x") as f:
        json.dump(report, f, indent=2)
    return "Saved ~/Downloads/" + path.name


def runtime_fixes(hw):
    fixes = []
    for binary, package in [
        ("llama-server", "llama-cpp"),
        ("omarchy-models", "omarchy-local-ai"),
        ("podman", "podman"),
        ("ffmpeg", "ffmpeg"),
    ]:
        if not shutil.which(binary):
            fixes.append(
                dict(
                    id=package,
                    title="Install " + package,
                    detail="Open Omarchy package installation in a terminal",
                )
            )
    if not hw["local"]["device"]["ready"] and "Intel" in hw["local"]["device"]["name"]:
        if not Path("/usr/lib/libze_intel_npu.so.1").exists() and shutil.which("pacman"):
            if subprocess.run(
                ["pacman", "-Q", "intel-npu-driver"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=5,
            ).returncode:
                fixes.append(
                    dict(
                        id="intel-npu-driver",
                        title="Install Intel NPU driver",
                        detail="Open Omarchy package installation in a terminal",
                    )
                )
    if not hw["runtimes"] and not hw.get("vendor"):
        return fixes
    if shutil.which("podman"):
        try:
            gpus = json.loads(engines.output("omarchy-models", "profile") or "{}").get("gpus", [])
        except ValueError:
            return fixes
        found = set(hw["runtimes"])
        for stem, spec in engines.specs():
            kind = {"llama-server": "chat", "sd-server": "sdcpp", "ace-server": "acestep"}[
                spec["command"][0]
            ]
            image = spec["image"]
            if (
                kind in found
                or not re.fullmatch(
                    r"ghcr\.io/omacom/omarchy-local-ai/[\w.-]+@sha256:[0-9a-f]{64}", image
                )
                or not any(engines.compatible(spec, g) for g in gpus if isinstance(g, dict))
            ):
                continue
            if not engines.output("podman", "image", "inspect", "--format", "{{.Id}}", image):
                fixes.append(
                    dict(
                        id="image-" + stem,
                        title="Pull " + stem + " runtime",
                        detail="Pinned Omarchy container · may download several GiB",
                    )
                )
                found.add(kind)
    return fixes


def repair_runtime(key):
    fixes = runtime_fixes(telemetry.overview())
    if key not in [f["id"] for f in fixes]:
        raise ValueError("Runtime status changed · rescan Hardware")
    if key.startswith("image-"):
        image = dict(engines.specs())[key[6:]]["image"]
        subprocess.run(
            ["podman", "pull", image],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=True,
            timeout=1800,
        )
        return "Runtime downloaded · checking availability"
    subprocess.Popen(
        ["omarchy-launch-terminal", "-e", "omarchy", "pkg", "add", key],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    return "Finish installation in the terminal, then rescan Hardware"
