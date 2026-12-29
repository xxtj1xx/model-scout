"""Local model discovery. External stores are always read-only."""
import volumes

import fcntl
import hashlib
import json
import os
import re
import stat
from dataclasses import dataclass, field
from pathlib import Path

import catalog
import local_models

UID = re.compile(r"[a-f0-9]{16}")
DIGEST = re.compile(r"[a-f0-9]{64}")
MAX_FILES = 8192
MAX_MODELS = 512
MAX_BLOB = 2**41
SPLIT = re.compile(r"-(\d{5})-of-(\d{5})\.(gguf|safetensors)$", re.I)
QUANT = re.compile(r"(?:^|[.-])((?:UD-)?(?:[IT]?Q\d|BF16|FP?16|FP?32|MXFP4)[\w_+-]*)$", re.I)
SKIP = re.compile(
    r"(?:^|[-._ ])(?:imatrix|adapter|lora|draft|dflash\w*|mtp|clip|t5|vae|ngram)(?:[-._ ]|$)", re.I
)


def key_for(value):
    return hashlib.sha256(str(value).encode()).hexdigest()[:16]


def label(value):
    return " ".join(str(value).split())[:190]


def small_json(path, default=None, limit=2**20):
    try:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > limit:
            return default
        with path.open("rb") as f:
            data = json.loads(f.read(limit + 1))
        return data if isinstance(data, dict) else default
    except (OSError, ValueError, RecursionError):
        return default


def normal(path, size=None):
    try:
        info = path.lstat()
        return (
            stat.S_ISREG(info.st_mode)
            and 0 < info.st_size <= MAX_BLOB
            and (size is None or info.st_size == size)
        )
    except OSError:
        return False


def fingerprint(path):
    st = path.stat()
    return f"{st.st_dev}:{st.st_ino}:{st.st_size}:{st.st_mtime_ns}:{st.st_ctime_ns}"


@dataclass(frozen=True)
class Part:
    path: Path
    size: int
    digest: str = ""
    role: str = "model"

    def present(self):
        return normal(self.path, self.size)


@dataclass
class Model:
    key: str
    title: str
    source: str
    kind: str
    fmt: str
    parts: list[Part]
    quant: str = ""
    uid: str = ""
    repo: str = ""
    revision: str = ""
    npu: str = ""
    aliases: list[str] = field(default_factory=list)
    issue: str = ""
    verified: bool = False
    alias_parts: list[Part] = field(default_factory=list, repr=False)
    arch: str = ""
    params: int = 0
    lazy: int = 0
    scanned: bool = False
    mtp: bool = False

    @property
    def size(self):
        return sum(p.size for p in self.parts)

    def resident(self, native):
        """Bytes that must stay in memory. Lookup tables are read from disk as needed."""
        return self.size - (self.lazy if native.get("lazy") else 0)

    @property
    def complete(self):
        return not self.issue and bool(self.parts) and all(p.present() for p in self.parts)

    @property
    def managed(self):
        return bool(self.uid) or bool(self.npu and self.source == "Scout")

    @property
    def signature(self):
        values = []
        for p in self.parts:
            try:
                values.append(p.digest or fingerprint(p.path))
            except OSError:
                return ""
        return key_for(values)

    def public(self):
        return dict(
            key=self.key,
            title=self.title,
            source=self.source,
            aliases=self.aliases,
            kind=self.kind,
            format=self.fmt,
            quant=self.quant,
            size=self.size,
            streamed=self.lazy,
            uid=self.uid,
            npu=self.npu,
            repo=self.repo,
            revision=self.revision,
            signature=self.signature,
            managed=self.managed,
            moved=volumes.moved(self.key) if self.managed else False,
            complete=self.complete,
            issue=self.issue,
            verified=self.verified,
            files=len(self.parts),
            reclaim=reclaimable(self) if self.managed else 0,
            location=display_path(self.parts[0].path.parent) if self.parts else "",
            hashes=[[p.size, p.digest] for p in self.parts if p.digest and p.present()],
        )


def display_path(path):
    try:
        return "~/" + str(path.relative_to(Path.home()))
    except ValueError:
        return str(path)


def reclaimable(model):
    """Other installs can share the same physical inode."""
    total = 0
    for p in model.parts:
        try:
            st = p.path.lstat()
            if stat.S_ISREG(st.st_mode) and st.st_nlink == 1:
                total += min(st.st_size, st.st_blocks * 512)
        except OSError:
            pass
    return total


def usage(models):
    seen = set()
    owned = shared = external = 0
    models = list(models)
    for parts, managed in [
        (m.parts, m.managed) for m in sorted(models, key=lambda m: not m.managed)
    ] + [(m.alias_parts, False) for m in models]:
        for part in parts:
            try:
                st = part.path.lstat()
            except OSError:
                continue
            inode = (st.st_dev, st.st_ino)
            if not stat.S_ISREG(st.st_mode) or inode in seen:
                continue
            seen.add(inode)
            if managed:
                owned += st.st_size
                if st.st_nlink > 1:
                    shared += st.st_size
            else:
                external += st.st_size
    return dict(managed=owned, external=external, shared=shared)


def model_entries(items, root):
    for uid, item in list(items.items())[:MAX_MODELS]:
        if not UID.fullmatch(uid) or not isinstance(item, dict):
            continue
        folder = volumes.location(uid,root/uid)
        if folder.is_symlink():
            continue
        try:
            files = item["files"]
            if not files or len(files) > 256:
                continue
            parts = []
            for name, size, digest in files:
                if (
                    not Path(name).name
                    or Path(name).name == ".."
                    or not DIGEST.fullmatch(digest)
                    or not isinstance(size, int)
                    or not 0 < size <= MAX_BLOB
                ):
                    raise ValueError
                role = "projector" if item.get("projector") == Path(name).name else "model"
                parts.append(Part(folder / Path(name).name, size, digest, role))
            kind = {"chat": "text", "vision": "vision", "sdcpp": "image", "acestep": "music"}.get(
                item["engine"], "weights"
            )
            model = Model(
                uid,
                label(item["repo"].split("/")[-1]),
                "Scout",
                kind,
                "GGUF" if kind in ("vision", "text") else "Bundle",
                parts,
                label(item["label"]),
                uid,
                label(item["repo"]),
                label(item["revision"]),
            )
            yield model
        except (KeyError, TypeError, ValueError, IndexError):
            continue


def local_entries():
    for key, spec in local_models.bundles().items():
        directory = local_models.location(spec)
        managed = directory == local_models.managed_location(spec)
        if managed and (catalog.DATA/"removed"/("npu-"+key+".json")).exists():
            continue
        if not directory.is_dir() and not volumes.moved("npu-"+key):
            continue
        if managed and (directory.is_symlink() or directory.parent.is_symlink()):
            continue
        source = (
            "Scout" if managed else "Pi" if directory == local_models.pi_location(spec["repo"].split("/")[1]) else "Hugging Face"
        )
        parts = []
        for name, size, digest in spec["files"]:
            path = directory / name
            if source == "Hugging Face":
                path = safe_target(path, directory.parent.parent)
                if not path:
                    break
            parts.append(Part(path, size, digest))
        if len(parts) == len(spec["files"]):
            info = local_models.bundle_info(key)
            yield Model(
                "npu-" + key,
                info["title"],
                source,
                info["kind"],
                "OpenVINO",
                parts,
                info["quant"],
                repo=spec["repo"],
                revision=spec["sha"],
                npu=key,
            )
    for key, title, kind, fmt, paths in (
        (
            "kokoro",
            "Kokoro 82M",
            "speech",
            "ONNX",
            [local_models.AUDIO / "kokoro-v1.0.onnx", local_models.AUDIO / "voices-v1.0.bin"],
        ),
        ("whisper", "Whisper Large v3 Turbo", "transcribe", "GGML", [local_models.ASR]),
    ):
        if all(normal(p) for p in paths):
            yield Model(key, title, "Pi", kind, fmt, [Part(p, p.stat().st_size) for p in paths])


def safe_target(path, root):
    """Allow a snapshot symlink only when it stays in that HF repository."""
    try:
        if path.is_symlink():
            target = path.resolve(strict=True)
            if not target.is_relative_to(root.resolve()):
                return None
            return target if normal(target) else None
        return path if normal(path) else None
    except (OSError, RuntimeError):
        return None


def walk(root, depth=5):
    """Bound work even if a user has pointed a cache variable at a large volume."""
    if not root.is_dir() or root == Path("/") or root == Path.home():
        return
    remaining = MAX_FILES
    for directory, folders, files in os.walk(root, followlinks=False):
        path = Path(directory)
        remaining -= len(files) + len(folders)
        if len(path.relative_to(root).parts) >= depth:
            folders[:] = []
        else:
            folders[:] = sorted(s for s in folders if not s.startswith(".") and s != "__pycache__")[
                :512
            ]
        yield path, sorted(files)[: max(0, min(2048, remaining + len(files)))]
        if remaining <= 0:
            return


def file_kind(title, fmt):
    name = title.lower()
    if "embed" in name:
        return "embedding"
    if "rerank" in name:
        return "reranker"
    if fmt != "GGUF" or any(
        word in name
        for word in (
            "stable-diffusion",
            "whisper",
            "transcribe",
            "wav2vec",
            "flux.",
            "diffusion",
            "stable_audio",
        )
    ):
        return "weights"
    return "text"


def loose_entries(source, root, *, hf=False, depth=7, minimum=0):
    checks = small_json(root / "checksums.json", {}) if source == "Pi" else {}
    for directory, names in walk(root, depth):
        rel = directory.relative_to(root).parts
        if hf:
            if len(rel) < 3 or not rel[0].startswith("models--") or rel[1] != "snapshots":
                continue
            repo = rel[0][8:].replace("--", "/")
            revision = rel[2]
            if not catalog.REPO.fullmatch(repo) or not re.fullmatch("[a-f0-9]{40}", revision):
                continue
            boundary = root / rel[0]
        else:
            repo = revision = ""
            boundary = root
        files = {}
        projectors = []
        for name in names:
            suffix = Path(name).suffix.lower()
            if (
                suffix not in (".gguf", ".safetensors", ".onnx", ".xml")
                or SKIP.search(name)
                or name.startswith(".")
                or len(name) > 255
            ):
                continue
            if source == "Pi" and name == "kokoro-v1.0.onnx":
                continue
            if suffix == ".xml" and name != "openvino_model.xml":
                continue
            path = directory / name
            target = safe_target(path, boundary)
            if not target or (path.is_symlink() and not hf):
                continue
            try:
                size = target.stat().st_size
            except OSError:
                continue
            if size < minimum:
                continue
            digest = target.name if hf and DIGEST.fullmatch(target.name) else ""
            check = checks.get(str(path.relative_to(root)))
            if (
                isinstance(check, dict)
                and check.get("size") == size
                and DIGEST.fullmatch(str(check.get("sha256")))
            ):
                digest = check["sha256"]
            if "mmproj" in name.lower() or "projector" in name.lower():
                projectors.append(Part(target, size, digest, "projector"))
                continue
            split = SPLIT.search(name)
            base = name[: split.start()] if split else Path(name).stem
            seq, count = map(int, split.group(1, 2)) if split else (1, 1)
            if not 1 <= seq <= count <= 256:
                continue
            files.setdefault((base, suffix, count), {})[seq] = Part(target, size, digest)
        for (base, suffix, count), group in sorted(files.items()):
            parts = [group[i] for i in sorted(group)]
            fmt = {".gguf": "GGUF", ".safetensors": "Safetensors", ".onnx": "ONNX", ".xml": "OpenVINO"}[
                suffix
            ]
            if suffix == ".xml":
                weights = safe_target(directory / "openvino_model.bin", boundary)
                if not weights or any(s["repo"] == repo for s in local_models.bundles().values()):
                    continue
                parts.append(Part(weights, weights.stat().st_size))
            if suffix == ".gguf":
                try:
                    with parts[0].path.open("rb") as stream:
                        if stream.read(4) != b"GGUF":
                            continue
                except OSError:
                    continue
            quant = QUANT.search(base)
            name = base[: quant.start()] if quant else base
            if name in ("model", "openvino_model", "pytorch_model"):
                name = repo or directory.name
            kind = file_kind(name, fmt)
            if len(projectors) == 1 and len(files) == 1 and kind == "text":
                parts.extend(projectors)
                kind = "vision"
            yield Model(
                "ext-" + key_for(directory / (base + suffix)),
                label(name),
                source,
                kind,
                fmt,
                parts,
                quant[1][:32] if quant else "",
                repo=repo,
                revision=revision,
                issue="Missing shards" if len(group) != count else "",
            )


def ollama_entries(root):
    manifests = root / "manifests"
    for directory, files in walk(manifests):
        for name in files:
            doc = small_json(directory / name, {})
            layers = doc.get("layers")
            if not isinstance(layers, list) or len(layers) > 128:
                continue
            parts = []
            for layer in layers:
                if not isinstance(layer, dict):
                    continue
                role = {
                    "application/vnd.ollama.image.model": "model",
                    "application/vnd.ollama.image.projector": "projector",
                }.get(layer.get("mediaType"))
                digest = str(layer.get("digest", "")).removeprefix("sha256:")
                size = layer.get("size", 0)
                if role and DIGEST.fullmatch(digest) and isinstance(size, int) and 0 < size <= MAX_BLOB:
                    parts.append(Part(root / "blobs" / ("sha256-" + digest), size, digest, role))
            parts.sort(key=lambda p: p.role)
            if not parts or parts[0].role != "model":
                continue
            title = label(directory.name + ":" + name)
            try:
                if not parts[0].present():
                    continue
                with parts[0].path.open("rb") as stream:
                    fmt = "GGUF" if stream.read(4) == b"GGUF" else "Ollama"
            except OSError:
                continue
            kind = file_kind(title, fmt)
            if kind == "text" and len(parts) == 2 and parts[1].role == "projector":
                kind = "vision"
            elif len(parts) > 1:
                kind = "weights"
            yield Model("ollama-" + key_for(directory / name), title, "Ollama", kind, fmt, parts)


def roots():
    home = Path.home()
    cache = Path(os.environ.get("XDG_CACHE_HOME") or home / ".cache")
    yield "Pi", local_models.STACK / "models"
    yield "Omarchy", home / ".local/share/omarchy/agent-local/models"
    yield "llama.cpp", Path(os.environ.get("LLAMA_CACHE") or cache / "llama.cpp")
    yield "Local", home / "Models"
    yield "Local", home / "models"
    yield "Hugging Face", local_models.hf_root()
    yield "LM Studio", home / ".lmstudio/models"
    yield "Ollama", Path(os.environ.get("OLLAMA_MODELS") or home / ".ollama/models")
    yield "Ollama", Path("/var/lib/ollama/.ollama/models")
    yield "Ollama", Path("/usr/share/ollama/.ollama/models")
    import model_files
    for source, folder in model_files.scan():
        yield ("Scan", source), folder


def external_entries(locations=None):
    for source, root in roots() if locations is None else locations:
        if not root.is_absolute() or not root.is_dir():
            continue
        try:
            if isinstance(source, tuple):
                import model_files
                for model in loose_entries(source[1], root, depth=0, minimum=model_files.MIN_FILE):
                    model.scanned = True
                    yield model
            elif source == "Ollama":
                yield from ollama_entries(root)
            else:
                yield from loose_entries(source, root, hf=source == "Hugging Face")
        except (OSError, RuntimeError, ValueError):
            continue


def discover(items=None, *, locations=None, include_local=True):
    import model_files
    if items is None:
        items = {
            **small_json(catalog.DATA / "library.json", {}),
            **small_json(catalog.DATA / "media.json", {}),
        }
    checked = small_json(catalog.CACHE / "hashes.json", {}, 2**22)

    def entries():
        yield from model_entries(items, catalog.DATA)
        if include_local:
            yield from local_entries()
        # Known folders come first, so a model keeps its familiar source and key.
        found = list(external_entries(locations))
        model_files.join_shards(found)
        yield from found

    results = {}
    identities = {}
    copies = {}
    for model in entries():
        if len(results) >= MAX_MODELS:
            break
        if model.key in results:
            continue
        verified = True
        if model.managed and volumes.moved(model.key) and model.parts[0].path.parent==catalog.CACHE/"unavailable"/model.key:
            model.issue="Reconnect the model drive and rescan Library"
        for i, part in enumerate(model.parts):
            try:
                actual = checked.get(fingerprint(part.path))
            except OSError:
                actual = None
            if not isinstance(actual, str) or not DIGEST.fullmatch(actual):
                verified = False
            elif part.digest and part.digest != actual:
                model.issue = "Checksum mismatch"
                verified = False
            elif not part.digest:
                model.parts[i] = Part(part.path, part.size, actual, part.role)
        model.verified = verified and model.complete
        identity = (model.signature, model.kind)
        if not model.managed and model.complete and identity in identities:
            previous = identities[identity]
            previous.aliases.append(model.source + " · " + model.title)
            previous.alias_parts.extend(model.parts)
            continue
        if model.complete and model.fmt == "GGUF":
            # Copies on another drive have the same file names and exact sizes.
            shape = (model.kind, tuple(sorted((p.path.name, p.size) for p in model.parts)))
            previous = copies.get(shape)
            if model.scanned and previous:
                previous.aliases.append(model.source + " · " + display_path(model.parts[0].path.parent))
                previous.alias_parts.extend(model.parts)
                continue
            copies.setdefault(shape, model)
        if model.complete:
            identities[identity] = model
        results[model.key] = model
    model_files.describe(list(results.values()))
    return {k: m for k, m in results.items() if m.managed or m.arch not in model_files.HELPERS}


def verify(model, progress=None):
    """Recompute actual hashes on request. Never promote a manifest hint into verification."""
    updates = {}
    total = 0
    for part in model.parts:
        if not part.present():
            raise ValueError("Missing or truncated file · repair this model")
        stamp = fingerprint(part.path)
        h = hashlib.sha256()
        with part.path.open("rb") as file:
            while chunk := file.read(4 * 1024**2):
                h.update(chunk)
                total += len(chunk)
                if progress:
                    progress(total, model.size)
        if stamp != fingerprint(part.path):
            raise ValueError("File changed during verification")
        updates[stamp] = h.hexdigest()
    path = catalog.CACHE / "hashes.json"
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with path.with_suffix(".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        cache = small_json(path, {}, 2**22)
        cache.update(updates)
        catalog.save(path, dict(list(cache.items())[-8192:]))
    hashes = [updates.get(fingerprint(p.path)) for p in model.parts]
    if not all(hashes):
        raise ValueError("File changed during verification")
    if any(p.digest and actual != p.digest for p, actual in zip(model.parts, hashes)):
        model.issue = "Checksum mismatch"
        model.verified = False
        raise ValueError("Checksum mismatch · repair or replace the model")
    pinned = all(p.digest for p in model.parts)
    model.parts = [Part(p.path, p.size, actual, p.role) for p, actual in zip(model.parts, hashes)]
    model.verified = True
    return "SHA-256 verified" if pinned else "Local fingerprints saved"


def by_hash(models, wanted=()):
    """Hash unknown external files only on an explicit install with a matching size."""
    sizes = {f[1] for f in wanted}
    checked = small_json(catalog.CACHE / "hashes.json", {}, 2**22)
    paths = {}
    for model in models:
        if model.issue:
            continue
        for part in model.parts:
            if not part.present():
                continue
            digest = part.digest
            try:
                actual = checked.get(fingerprint(part.path))
            except OSError:
                continue
            if isinstance(actual, str) and DIGEST.fullmatch(actual):
                if digest and actual != digest:
                    continue
                digest = actual
            if not digest and part.size in sizes:
                try:
                    with part.path.open("rb") as f:
                        digest = hashlib.file_digest(f, "sha256").hexdigest()
                except OSError:
                    continue
            if digest:
                paths.setdefault((part.size, digest), part.path)
    return paths


def external_match(files, kind, progress=None):
    """Resolve a whole-model match in place, including loose GGUFs with no manifest."""
    if kind not in ("chat", "vision"):
        return None
    expected = sorted((size, digest) for _, size, digest in files)
    sizes = sorted(size for size, _ in expected)
    wanted = {"chat": "text", "vision": "vision"}[kind]
    for model in external_entries():
        if model.kind != wanted or not model.complete or sorted(p.size for p in model.parts) != sizes:
            continue
        if any(p.digest and (p.size, p.digest) not in expected for p in model.parts):
            continue
        try:
            verify(model, progress)
        except (ValueError, OSError):
            continue
        if sorted((p.size, p.digest) for p in model.parts) == expected:
            return model
    return None
