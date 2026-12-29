"""Facts read from the machine: model file headers, where models live, and what is running."""
import math
import mmap
import os
import struct
from pathlib import Path

import catalog
import inventory

SCALAR = {0: "B", 1: "b", 2: "H", 3: "h", 4: "I", 5: "i", 6: "f", 7: "?", 10: "Q", 11: "q", 12: "d"}
# llama.cpp reads these rows from disk on demand (TENSOR_READ_LAZY). Its default
# only does so above 4 GiB. Smaller tables are loaded into memory as usual.
LOOKUP = "per_layer_token_embd.weight"
LAZY_MIN = 4 * catalog.GIB
MIN_FILE = 50 * 1024**2
MAX_DIRS = 40000
PRUNE = {"node_modules", "__pycache__", "site-packages", "lost+found"}
HELPERS = {"clip", "dflash", "eagle3", "t5encoder"}
_supported = {}


class _Reader:
    def __init__(self, data):
        self.data, self.at = data, 0

    def take(self, fmt):
        value = struct.unpack_from("<" + fmt, self.data, self.at)[0]
        self.at += struct.calcsize(fmt)
        return value

    def skip(self, n):
        if n < 0 or self.at + n > len(self.data):
            raise ValueError("Truncated header")
        self.at += n

    def text(self, limit=65536):
        n = self.take("Q")
        start = self.at
        self.skip(n)
        return bytes(self.data[start:start + min(n, limit)]).decode("utf-8", "replace")

    def value(self, kind):
        if kind == 8:
            return self.text()
        if kind == 9:
            item, count = self.take("I"), self.take("Q")
            if item == 8:
                if count > 2**22:
                    raise ValueError("Oversized array")
                for _ in range(count):
                    self.skip(self.take("Q"))
            else:
                self.skip(struct.calcsize(SCALAR[item]) * count)
            return None
        return self.take(SCALAR[kind])


def parse(data, size):
    """Sizes come from tensor offsets, so an unfamiliar quantization still adds up.

    data may stop after the header. size is the length of the whole file."""
    if data[:4] != b"GGUF":
        raise ValueError("Not a GGUF file")
    r = _Reader(data)
    r.at = 4
    if r.take("I") not in (2, 3):
        raise ValueError("Unsupported GGUF version")
    tensors, keys = r.take("Q"), r.take("Q")
    if tensors > 200000 or keys > 20000:
        raise ValueError("Oversized header")
    meta = {}
    for _ in range(keys):
        name = r.text()
        meta[name] = r.value(r.take("I"))
    rows = []
    for _ in range(tensors):
        name = r.text()
        count = r.take("I")
        if count > 8:
            raise ValueError("Unexpected tensor shape")
        shape = [r.take("Q") for _ in range(count)]
        r.take("I")
        rows.append((r.take("Q"), name, math.prod(shape)))
    align = meta.get("general.alignment") or 32
    end = size - math.ceil(r.at / align) * align
    rows.sort()
    lazy = lookup = params = 0
    for i, (offset, name, count) in enumerate(rows):
        size = (rows[i + 1][0] if i + 1 < len(rows) else end) - offset
        if name == LOOKUP:
            lookup += 1
            lazy += size if size > LAZY_MIN else 0
        else:
            params += count
    arch = str(meta.get("general.architecture") or "")[:64]
    return dict(
        arch=arch, params=params, lazy=lazy, tensors=tensors,
        lookup=bool(tensors and lookup == tensors),
        total=int(meta.get("split.tensors.count") or tensors),
        mtp=bool(meta.get(arch + ".nextn_predict_layers")),
    )


def read_header(path):
    with Path(path).open("rb") as stream, mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as data:
        return parse(data, len(data))


def headers(paths):
    """Headers never change without the file changing, so each file is read once."""
    store = catalog.CACHE / "gguf.json"
    saved = inventory.small_json(store, {}, 2**22)
    result, fresh = {}, {}
    for path in paths:
        try:
            stamp = inventory.fingerprint(path)
            info = saved.get(stamp, fresh.get(stamp))
            if not isinstance(info, dict) or "lookup" not in info:
                try:
                    info = read_header(path)
                except (ValueError, KeyError, struct.error, OverflowError, TypeError, ZeroDivisionError):
                    info = dict(arch="", params=0, lazy=0, tensors=0, lookup=False, total=0, mtp=False)
                fresh[stamp] = info
            result[path] = info
        except (OSError, ValueError):
            continue
    if fresh:
        try:
            catalog.save(store, dict(list({**saved, **fresh}.items())[-2048:]))
        except OSError:
            pass
    return result


def describe(models):
    parts = {m.key: [p.path for p in m.parts if p.role == "model" and p.present()]
             for m in models if m.fmt == "GGUF"}
    known = headers({p for paths in parts.values() for p in paths})
    for m in models:
        info = [known[p] for p in parts.get(m.key, ()) if p in known]
        m.arch = next((x["arch"] for x in info if x["arch"]), "")
        m.params = sum(x["params"] for x in info)
        m.lazy = sum(x["lazy"] for x in info)
        m.mtp = any(x["mtp"] for x in info)


def join_shards(models):
    """Two quants of one model can share a lookup table stored next to only one of them."""
    broken = [m for m in models if m.issue == "Missing shards"]
    if not broken:
        return
    def position(part):
        split = inventory.SPLIT.search(part.path.name)
        return tuple(map(int, split.group(1, 2))) if split else (0, 0)
    pool = {p.path: (m.title, p) for m in models if m.fmt == "GGUF" for p in m.parts}
    known = headers(pool)
    for model in broken:
        have = {position(p)[0]: p for p in model.parts if p.role == "model"}
        extra = [p for p in model.parts if p.role != "model"]
        count = position(next(iter(have.values())))[1]
        for need in set(range(1, count + 1)) - set(have):
            for path, (title, part) in pool.items():
                if title == model.title and position(part) == (need, count) and known.get(path, {}).get("lookup"):
                    have[need] = part
                    break
        info = [known.get(p.path) for p in have.values()]
        if (len(have) == count and all(info) and all(x["tensors"] for x in info)
                and sum(x["tensors"] for x in info) == max(x["total"] for x in info)):
            model.parts = [have[i] for i in sorted(have)] + extra
            model.issue = ""


def drives():
    """Mounted drives in the places Linux desktops put them."""
    user = Path.home().name
    for parent in (Path("/run/media") / user, Path("/media") / user, Path("/mnt")):
        try:
            for path in sorted(parent.iterdir()):
                if path.is_dir() and not path.is_symlink() and os.path.ismount(path):
                    yield path
        except OSError:
            continue


def scan():
    """Every visible folder holding a model-sized GGUF, in the home folder and on mounted drives."""
    places = [("This computer", Path.home())] + [(p.name, p) for p in drives()]
    for source, root in places:
        try:
            device = root.stat().st_dev
        except OSError:
            continue
        remaining = MAX_DIRS
        for folder, folders, files in os.walk(root, followlinks=False):
            remaining -= 1
            if remaining <= 0:
                break
            path = Path(folder)
            keep = []
            for name in sorted(folders):
                if name.startswith(".") or name in PRUNE:
                    continue
                try:
                    # Network mounts and other volumes inside this one are left alone.
                    if (path / name).lstat().st_dev == device:
                        keep.append(name)
                except OSError:
                    continue
            folders[:] = keep
            for name in files:
                if name.lower().endswith(".gguf"):
                    try:
                        if (path / name).lstat().st_size >= MIN_FILE:
                            yield source, path
                            break
                    except OSError:
                        continue


def supports(arch, exe):
    """Whether a llama.cpp build lists this architecture. None when it cannot be determined."""
    if not arch or not exe:
        return None
    exe = Path(exe).resolve()
    for path in (exe.parent / "libllama.so", exe.parent.parent / "lib/libllama.so", exe):
        try:
            key = (inventory.fingerprint(path), arch)
            if key not in _supported:
                with path.open("rb") as stream, mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as data:
                    listed = all(data.find(name + b"\0") >= 0 for name in (b"qwen2", b"gemma", b"granite"))
                    _supported[key] = data.find(arch.encode() + b"\0") >= 0 if listed else None
            if _supported[key] is not None:
                return _supported[key]
        except (OSError, ValueError):
            continue
    return None


def running(models, proc=Path("/proc")):
    """Models that another program already has loaded in llama.cpp."""
    owners = {}
    for m in models:
        for part in m.parts + m.alias_parts:
            if part.role == "model":
                try:
                    st = part.path.stat()
                    owners.setdefault((st.st_dev, st.st_ino), []).append(m.key)
                except OSError:
                    continue
    found = {}
    for entry in proc.glob("[0-9]*"):
        try:
            if entry.stat().st_uid != os.getuid():
                continue
            args = (entry / "cmdline").read_bytes().decode("utf-8", "replace").split("\0")
        except OSError:
            continue
        if Path(args[0]).name not in ("llama-server", "llama-cli") or "scout-local" in args:
            continue
        def option(*names):
            return next((args[i + 1] for i, x in enumerate(args[:-1]) if x in names), "")
        try:
            st = Path(option("-m", "--model")).stat()
        except OSError:
            continue
        # Shard 1 identifies the model. A shared second shard alone does not.
        for key in owners.get((st.st_dev, st.st_ino), ())[:1]:
            context = option("-c", "--ctx-size")
            found[key] = dict(context=int(context) if context.isdigit() else 0)
    return found
