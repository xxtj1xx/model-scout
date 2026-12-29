"""Declarative workspace profiles & SHA-256/HMAC-verified portable backup bundles (zero secrets/weights)."""

import gzip
import hashlib
import hmac
import json
import os
import re
import tarfile
import tempfile
import time
from io import BytesIO
from pathlib import Path

import catalog
import inventory
import maintenance
import vitals

PID = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
MAX_PROFILES = 20
MAX_MEMBER_BYTES = 2 * 1024**2
BUNDLE_FILES = ("tuning.json", "choices.json", "prompts.json", "pipelines.json", "profiles.json")
BUNDLE_DIRS = ("suites", "packs")
FORBIDDEN_NAMES = ("key", "endpoint.json", "api", "fleet", "chats", "memory.sqlite")

PRESETS = [
    dict(
        id="coding-workstation",
        name="Coding Workstation",
        builtin=True,
        tuning=dict(mode="Performance", context=16384, kvCache="q8_0", speculative=True, smartRouting=True),
        online=True,
    ),
    dict(
        id="travel-battery",
        name="Travel Battery",
        builtin=True,
        tuning=dict(mode="Eco", context=4096, kvCache="q4_0", speculative=False, smartRouting=True),
        online=True,
    ),
    dict(
        id="airgapped-privacy",
        name="Airgapped Privacy",
        builtin=True,
        tuning=dict(mode="Balanced", context=4096, kvCache="f16", speculative=False, keepSensors=False, learn=False, observability=False),
        online=False,
    ),
    dict(
        id="research-rag",
        name="Research & RAG",
        builtin=True,
        tuning=dict(mode="Balanced", context=16384, kvCache="q8_0", speculative=False, smartRouting=True),
        online=True,
    ),
]


def _path():
    p = catalog.state_dir() / "profiles.json"
    if p.is_symlink():
        raise ValueError("Unexpected profiles file")
    return p


def _load():
    data = inventory.small_json(_path(), {})
    custom = data.get("custom", []) if isinstance(data, dict) else []
    active = str(data.get("active", "")) if isinstance(data, dict) else ""
    clean = [p for p in custom if isinstance(p, dict) and PID.fullmatch(str(p.get("id", "")))]
    return dict(active=active, custom=clean[:MAX_PROFILES])


def _save(state):
    catalog.save(_path(), state)


def listing():
    state = _load()
    return dict(active=state["active"], profiles=list(PRESETS) + state["custom"])


def apply_profile(pid):
    target = next((p for p in listing()["profiles"] if p["id"] == pid), None)
    if not target:
        raise ValueError("Profile not found")
    tuning = target.get("tuning") or {}
    if "mode" in tuning:
        vitals.change("mode", tuning["mode"])
    if "context" in tuning:
        vitals.change("context", str(tuning["context"]))
    if "kvCache" in tuning:
        vitals.change("kvCache", tuning["kvCache"])
    for flag in ("speculative", "smartRouting", "keepSensors", "learn", "observability"):
        if flag in tuning:
            vitals.change(flag, "on" if tuning[flag] else "off")
    if "online" in target:
        maintenance.preference("online", "on" if target["online"] else "off")
    if target["id"] == "airgapped-privacy":
        import fleet
        fleet.dispatch(dict(action="set-policy", servePeers=False, fleetAuto=False))
    state = _load()
    state["active"] = pid
    _save(state)
    return dict(applied=target["name"], **listing())


def capture_profile(name):
    raw_name = str(name or "").strip()[:48]
    slug = re.sub(r"[^a-z0-9_-]+", "-", raw_name.lower()).strip("-")[:32]
    if not raw_name or not PID.fullmatch(slug) or any(p["id"] == slug for p in PRESETS):
        raise ValueError("Enter a unique profile name")
    prefs = vitals.preferences()
    online = maintenance.settings()["online"]
    cool = maintenance.settings()["coolMode"]
    entry = dict(
        id=slug,
        name=raw_name,
        builtin=False,
        tuning=dict(
            mode=vitals.mode(cool),
            context=prefs["context"],
            kvCache=prefs["kvCache"],
            speculative=prefs["speculative"],
            smartRouting=prefs["smartRouting"],
            keepSensors=prefs["keepSensors"],
            learn=prefs["learn"],
            observability=prefs["observability"],
        ),
        online=online,
    )
    state = _load()
    state["custom"] = [p for p in state["custom"] if p["id"] != slug]
    if len(state["custom"]) >= MAX_PROFILES:
        raise ValueError("Delete a profile before saving another")
    state["custom"].insert(0, entry)
    state["active"] = slug
    _save(state)
    return dict(saved=entry, **listing())


def delete_profile(pid):
    if any(p["id"] == pid for p in PRESETS):
        raise ValueError("Built-in profiles cannot be deleted")
    state = _load()
    state["custom"] = [p for p in state["custom"] if p["id"] != pid]
    if state["active"] == pid:
        state["active"] = ""
    _save(state)
    return listing()


def export_bundle(dest_dir=None, passphrase=""):
    """Create a deterministic tar.gz backup of non-secret Scout customizations with SHA-256 manifest."""
    root = catalog.state_dir()
    out_dir = Path(dest_dir).expanduser() if dest_dir else (Path.home() / "Downloads")
    out_dir.mkdir(parents=True, exist_ok=True)
    files = {}
    for fname in BUNDLE_FILES:
        fp = root / fname
        if fp.is_file() and not fp.is_symlink() and fp.stat().st_size <= MAX_MEMBER_BYTES:
            files[fname] = fp.read_bytes()
    for dname in BUNDLE_DIRS:
        dp = root / dname
        if dp.is_dir() and not dp.is_symlink():
            for fp in sorted(dp.glob("*.json"))[:40]:
                if fp.is_file() and not fp.is_symlink() and fp.stat().st_size <= MAX_MEMBER_BYTES:
                    files[f"{dname}/{fp.name}"] = fp.read_bytes()
    digests = {k: hashlib.sha256(v).hexdigest() for k, v in sorted(files.items())}
    manifest = dict(format="model-scout-bundle-v1", at=int(time.time()), files=digests)
    if passphrase:
        sig_payload = json.dumps(digests, sort_keys=True).encode()
        manifest["hmac"] = hmac.new(str(passphrase).encode(), sig_payload, hashlib.sha256).hexdigest()
    manifest_bytes = json.dumps(manifest, sort_keys=True, indent=2).encode()
    buf = BytesIO()
    with gzip.GzipFile(fileobj=buf, filename="", mode="wb", mtime=0, compresslevel=9) as gz:
        with tarfile.open(fileobj=gz, mode="w", format=tarfile.USTAR_FORMAT) as tf:
            for name, content in sorted([("manifest.json", manifest_bytes)] + list(files.items())):
                info = tarfile.TarInfo(name)
                info.mode = 0o600
                info.size = len(content)
                tf.addfile(info, BytesIO(content))
    archive_path = out_dir / f"model-scout-backup-{int(time.time())}.tar.gz"
    with archive_path.open("xb") as f:
        os.fchmod(f.fileno(), 0o600)
        f.write(buf.getvalue())
    return dict(path=inventory.display_path(archive_path), fullPath=str(archive_path), count=len(files), signed=bool(passphrase))


def import_bundle(archive_path, passphrase=""):
    """Validate every member, reject traversal/symlinks, verify SHA-256/HMAC before writing state."""
    p = Path(str(archive_path or "")).expanduser()
    if not p.is_file() or p.is_symlink():
        raise ValueError("Backup bundle not found")
    with tarfile.open(p, "r:gz") as tf:
        members = tf.getmembers()
        if len(members) > 100:
            raise ValueError("Backup bundle has too many files")
        payloads = {}
        for m in members:
            name = m.name
            if not m.isreg() or name.startswith("/") or ".." in Path(name).parts or m.size > MAX_MEMBER_BYTES:
                raise ValueError("Unsafe entry in backup bundle")
            parts = Path(name).parts
            if any(part in FORBIDDEN_NAMES for part in parts):
                raise ValueError("Backup bundle contains forbidden secret path")
            if name != "manifest.json" and name not in BUNDLE_FILES and not (
                len(parts) == 2 and parts[0] in BUNDLE_DIRS and parts[1].endswith(".json")
            ):
                raise ValueError("Unexpected file in backup bundle")
            payloads[name] = tf.extractfile(m).read()
    if "manifest.json" not in payloads:
        raise ValueError("Backup bundle missing manifest.json")
    manifest = json.loads(payloads.pop("manifest.json").decode("utf-8"))
    if manifest.get("format") != "model-scout-bundle-v1" or not isinstance(manifest.get("files"), dict):
        raise ValueError("Unsupported backup bundle format")
    digests = manifest["files"]
    if manifest.get("hmac"):
        if not passphrase:
            raise ValueError("Passphrase required to verify signed backup bundle")
        expected_hmac = hmac.new(
            str(passphrase).encode(),
            json.dumps(digests, sort_keys=True).encode(),
            hashlib.sha256,
        ).hexdigest()
        if not hmac.compare_digest(expected_hmac, str(manifest["hmac"])):
            raise ValueError("Backup bundle signature mismatch")
    if set(payloads.keys()) != set(digests.keys()):
        raise ValueError("Backup bundle file list does not match manifest")
    for name, expected_sha in digests.items():
        if hashlib.sha256(payloads[name]).hexdigest() != expected_sha:
            raise ValueError(f"Checksum mismatch for {name}")
    root = catalog.state_dir()
    for name, content in payloads.items():
        dest = root / name
        dest.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        if dest.is_symlink():
            raise ValueError("Refusing to overwrite symlink in state directory")
        with dest.open("wb") as f:
            os.fchmod(f.fileno(), 0o600)
            f.write(content)
    return dict(restored=len(payloads), **listing())


def dispatch(req, notify=lambda _: None):
    action = req.get("action", "list")
    if action == "list":
        return listing()
    if action == "apply":
        return apply_profile(str(req.get("id", "")))
    if action == "save":
        return capture_profile(req.get("name", ""))
    if action == "delete":
        return delete_profile(str(req.get("id", "")))
    if action == "export":
        return export_bundle(req.get("dest"), req.get("passphrase", ""))
    if action == "import":
        return import_bundle(req.get("path", ""), req.get("passphrase", ""))
    raise ValueError("Unknown profile action")
