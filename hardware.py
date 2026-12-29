"""Live Omarchy device selection and memory plans shared by UI, install and start."""

import json
import math
import shutil
import sys
from pathlib import Path

import catalog
import engines
from catalog import DATA, GIB, RECIPES, download_bytes, recipes
from recommend import reason, recommendation

# Use the distribution's read-only device helpers for its aliases, CUDA
# capabilities and xe memory ioctl. Never run a recipe or edit its state.
sys.path.append(str(RECIPES.parent))
RESERVE = 4 * GIB
HOST_WORKSPACE = GIB // 2
KINDS = ("chat", "vision", "sdcpp", "acestep", "speech")


def meminfo():
    try:
        return {
            line.split(":")[0]: int(line.split()[1]) * 1024
            for line in Path("/proc/meminfo").read_text().splitlines()
            if line.endswith(" kB")
        }
    except (ValueError, OSError, IndexError):
        return {}


def free_gpu(gpu, capacity, mem):
    """None means no live reading. Total VRAM is never a substitute for free VRAM."""
    try:
        if gpu.get("sysfs"):
            root = Path(gpu["sysfs"])
            used = int((root / "mem_info_vram_used").read_text())
            if gpu["unified"]:
                used += int((root / "mem_info_gtt_used").read_text())
            return max(0, capacity - used)
        if gpu["unified"]:
            return max(0, capacity - mem["GPUActive"])
        if gpu.get("nvidia_uuid") or "nvidia_index" in gpu:
            target = gpu.get("nvidia_uuid") or str(gpu["nvidia_index"])
            value = engines.output(
                "nvidia-smi", "--query-gpu=memory.free", "--format=csv,noheader,nounits", "-i", target
            )
            return int(float(value) * 1024**2)
        if gpu.get("render_node"):
            import agent_local

            total, used = agent_local.xe_vram(gpu["render_node"])
            return max(0, total - used)
    except (OSError, ValueError, ImportError, AttributeError, KeyError, TypeError, OverflowError):
        return None


def profile():
    mem = meminfo()
    total, free = mem.get("MemTotal", 0), mem.get("MemAvailable", 0) + mem.get("GPUReclaim", 0)
    hw = dict(
        total=total,
        free=min(free, total),
        gpu="CPU only",
        vendor="",
        gpuRam=0,
        gpuFree=None,
        unified=True,
        runtimes={},
        disk=shutil.disk_usage(DATA.parent).free,
    )
    try:
        devices = json.loads(engines.output("omarchy-models", "profile") or "{}").get("gpus", [])
    except (ValueError, AttributeError):
        devices = []
    best = ()
    for gpu in devices if isinstance(devices, list) else []:
        try:
            if (
                not isinstance(gpu, dict)
                or gpu.get("nodes", 1) != 1
                or not isinstance(gpu.get("unified"), bool)
            ):
                continue
            capacity = int(float(gpu["memory_gib"]) * GIB)
            if capacity <= 0 or not gpu.get("vendor") or not gpu.get("family"):
                continue
            runtimes = engines.detect(gpu) if total and free else {}
            available = free_gpu(gpu, capacity, mem)
            if available is not None:
                available = min(capacity, max(0, available))
            score = (bool(runtimes), len(runtimes), available is not None, capacity)
            if score > best:
                best = score
                hw.update(
                    gpu=gpu["family"],
                    vendor=gpu["vendor"],
                    gpuRam=capacity,
                    gpuFree=available,
                    unified=gpu["unified"],
                    runtimes=runtimes,
                )
        except (KeyError, ValueError, TypeError, OverflowError, OSError):
            continue
    return hw


def summary(hw):
    backends = sorted({e["backend"] for e in hw["runtimes"].values()})
    return dict(hw, runtimes=list(hw["runtimes"]), backend=" / ".join(backends) or "Browse only")


def budget(hw, weights, kv, variants=None):
    """Return the best viable cost pair and the exact recipe variant to start."""
    full = weights + kv
    unified = hw["unified"]
    capacity, available = hw["gpuRam"], hw["gpuFree"]
    usable = max(0, hw["total"] - RESERVE)

    def candidate(host, device, index=0):
        # Shared device allocations are already in host, never sum them.
        now = host < hw["free"] and (not device or (available is not None and device <= available))
        later = host < usable and device <= capacity
        return dict(
            rank=0 if now and device <= capacity else 1 if later else 2,
            host=host,
            device=device,
            variant=index,
        )

    if variants:
        choices = []
        for index, v in enumerate(variants):
            ram = math.ceil(v["peak_ram_gib"] * GIB)
            gpu = math.ceil(v["peak_gpu_gib"] * GIB)
            if unified and ram < gpu:
                continue
            choices.append(candidate(max(full, ram) if unified else ram, gpu, index))
        if choices:
            return min(choices, key=lambda x: (x["rank"], x["variant"]))
        return dict(rank=2, host=full, device=0, variant=0)
    if unified or not capacity:
        # llama.cpp can offload only a subset of layers. The remainder
        # still resides in this same system memory pool.
        return candidate(full, 0)

    # Discrete llama.cpp auto-offload. Leave a margin for driver allocations.
    def split(pool):
        device = min(full, max(0, int(pool * 0.90)))
        return candidate(HOST_WORKSPACE + full - device, device)

    live = split(available or 0)
    if available is not None and live["rank"] == 0:
        return live
    future = split(capacity)
    if available is None and future["rank"] == 0:
        future["rank"] = 1
    return future


def for_catalog(hw, native, target="Auto"):
    """Add Playground routes without claiming a persistent server exists."""
    if target not in ("Auto", "CPU", "GPU"):
        raise ValueError("Choose Auto, CPU or GPU for the Hub")
    runtimes = {} if target == "CPU" else dict(hw["runtimes"])
    available = bool(native["gpu"]) if target == "GPU" else native["cpu"]
    if available:
        for kind in ("chat", "vision"):
            if kind == "vision" and not native["vision"]:
                continue
            runtimes.setdefault(kind, dict(native=True, backend="llama.cpp", lazy=bool(native.get("lazy"))))
    override = {}
    if target == "CPU" or (not hw["gpuRam"] and target == "Auto"):
        override.update(unified=True, gpuRam=0, gpuFree=None)
    elif target == "GPU" and native.get("capacity"):
        free = native.get("free")
        override.update(gpuRam=native["capacity"], gpuFree=free)
    return dict(hw, **override, runtimes=runtimes, target=target)


def native_bytes(size):
    return math.ceil(size * 1.12) + int(1.5 * GIB)


def plan(hw, row, q, specs):
    engine = hw.get("runtimes", {}).get(KINDS[row["group"]], {}) if "group" in row else {}
    if isinstance(engine, dict) and engine.get("native"):
        # The native runner fixes a single 4K context and reserves system RAM.
        # llama.cpp streams a large lookup table from disk instead of loading it.
        host = native_bytes(q["size"] - (q.get("lazy", 0) if engine.get("lazy") else 0))
        gpu = 0
        reserve = min(RESERVE, hw["total"] // 5)
        if hw.get("target") == "GPU":
            gpu = host if hw["unified"] else host - HOST_WORKSPACE
            if not hw["unified"]:
                host = 2 * GIB
        now = host <= hw["free"] - reserve and (not gpu or gpu <= (hw["gpuFree"] or 0))
        later = host <= hw["total"] - reserve and gpu <= hw["gpuRam"]
        return dict(rank=0 if now else 1 if later else 2, host=host, device=gpu, variant=0)
    recipe = specs.get(row.get("recipe"))
    return budget(hw, q["size"], row["kv"], recipe["variant"] if recipe else None)


def present(data, hw, external=None):
    if "rows" not in data:
        return data
    specs = dict(recipes())
    rows = []
    # Keep only the matching build of a bundle. On browse-only machines
    # show one reference bundle per title for the component breakdown.
    titles = set()
    local = catalog.local_files(
        {**catalog.read(DATA / "library.json", {}), **catalog.read(DATA / "media.json", {})}, DATA
    )
    if external:
        local.update(external)
    for row in data["rows"]:
        if row.get("recipe"):
            spec = specs.get(row["recipe"])
            if not spec:
                continue
            engine = hw["runtimes"].get(KINDS[row["group"]])
            if engine and engine["stem"] != spec["runtime"]:
                continue
            if row["title"] in titles:
                continue
            titles.add(row["title"])
        for q in row["quants"]:
            q.update(plan(hw, row, q, specs))
            q["remaining"] = download_bytes(row, q, KINDS[row["group"]], local)
            q["blocked"] = reason(row, q, hw, KINDS[row["group"]])
            q["fingerprint"] = catalog.install_id(
                row["repo"], row["sha"], q["files"], KINDS[row["group"]]
            )
        rows.append(row)
    return dict(
        data, rows=rows, picks=[recommendation(rows, i, hw, kind) for i, kind in enumerate(KINDS)]
    )
