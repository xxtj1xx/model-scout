"""Read-only Linux sensors. Keep unsupported readings unknown rather than guessing."""

import os
import re
import shutil
import subprocess
import time
from pathlib import Path

import catalog
import hardware
import inventory

SYS = Path("/sys/class")
PROC = Path("/proc")


def read(path):
    try:
        return path.read_text().strip()
    except (ValueError, OSError):
        return ""


def number(path):
    try:
        return int(read(path))
    except ValueError:
        return None


def power():
    for directory in sorted((SYS / "power_supply").glob("*")):
        if read(directory / "type") != "Battery" or read(directory / "scope") == "Device":
            continue
        if number(directory / "present") == 0:
            continue
        status = read(directory / "status")
        capacity = number(directory / "capacity")
        watts = number(directory / "power_now")
        if watts is None:
            current = number(directory / "current_now")
            voltage = number(directory / "voltage_now")
            if current is not None and voltage:
                watts = current * voltage / 1e6
        return dict(
            status=status
            if status in ("Charging", "Discharging", "Full", "Not charging")
            else "Unknown",
            battery=capacity if capacity is not None and 0 <= capacity <= 100 else None,
            watts=round(abs(watts) / 1e6, 2) if watts is not None else None,
            unplugged=status == "Discharging",
        )
    return dict(status="No battery", battery=None, watts=None, unplugged=False)


def temperatures():
    cpu, gpu, npu = [], [], []
    for zone in (SYS / "thermal").glob("thermal_zone*"):
        name = read(zone / "type").lower()
        value = number(zone / "temp")
        if value is not None and 0 < value < 130000:
            if "x86_pkg_temp" in name or name in ("tcpu", "cpu-thermal", "cpu_thermal", "cpu"):
                cpu.append(value)
            elif "gpu" in name:
                gpu.append(value)
            elif "npu" in name:
                npu.append(value)
    for chip in (SYS / "hwmon").glob("hwmon*"):
        name = read(chip / "name")
        if name in ("coretemp", "k10temp", "zenpower", "cpu_thermal"):
            dest = cpu
        elif name in ("amdgpu", "nvidia", "xe", "i915"):
            dest = gpu
        else:
            continue
        value = number(chip / "temp1_input")
        if value is not None and 0 < value < 130000:
            dest.append(value)
    return dict(
        zip(
            ("cpuTemp", "gpuTemp", "npuTemp"),
            (round(max(lst) / 1000, 1) if lst else None for lst in (cpu, gpu, npu)),
        )
    )


def cpu_name():
    match = re.search(r"^(?:model name|Hardware)\s*:\s*(.+)", read(PROC / "cpuinfo"), re.M)
    return re.sub(r"\((?:R|TM)\)", "", match[1])[:90] if match else os.uname().machine


def counters():
    try:
        ticks = [int(n) for n in read(PROC / "stat").splitlines()[0].split()[1:9]]
        total = sum(ticks)
        idle = sum(ticks[3:5])
    except (ValueError, IndexError):
        total = idle = 0
    npu = SYS / "accel/accel0/device"
    gpu = next(
        (
            p / "device"
            for p in sorted((SYS / "drm").glob("card[0-9]*"))
            if p.name[4:].isdigit() and (p / "device").exists()
        ),
        SYS / "drm/card0/device",
    )
    gt = gpu / "tile0/gt0"
    return dict(
        at=time.monotonic(),
        total=total,
        idle=idle,
        npu=number(npu / "npu_busy_time_us"),
        npuMHz=number(npu / "npu_current_frequency_mhz"),
        npuMemory=number(npu / "npu_memory_utilization"),
        gpu=number(gpu / "gpu_busy_percent"),
        gpuIdle=number(gt / "gtidle/idle_residency_ms"),
        gpuMHz=number(gt / "freq0/act_freq"),
        throttle=number(gt / "freq0/throttle/reason_thermal") == 1,
    )


def percent(used, total):
    if not total or total < 0 or used < 0:
        return None
    return round(min(100, 100 * used / total), 1)


def utilization(start, end):
    dt = end["at"] - start["at"]
    ticks = end["total"] - start["total"]
    cpu = percent(ticks - (end["idle"] - start["idle"]), ticks)
    npu = gpu = None
    if dt > 0:
        if start["npu"] is not None and end["npu"] is not None:
            npu = percent(end["npu"] - start["npu"], dt * 1e6)
        if end["gpu"] is not None:
            gpu = percent(end["gpu"], 100)
        elif start["gpuIdle"] is not None and end["gpuIdle"] is not None:
            idle = percent(end["gpuIdle"] - start["gpuIdle"], dt * 1e3)
            if idle is not None:
                gpu = round(100 - idle, 1)
    return dict(
        cpuLoad=cpu,
        gpuLoad=gpu,
        npuLoad=npu,
        gpuMHz=end["gpuMHz"],
        gpuActivity="GT awake" if end["gpuIdle"] is not None and end["gpu"] is None else "GPU load",
        npuMHz=end["npuMHz"],
        npuMemory=end["npuMemory"],
        throttle=end["throttle"],
    )


def sample(delay=0.18):
    start = counters()
    data = dict(**power(), **temperatures(), cpu=cpu_name(), threads=os.cpu_count() or 1)
    mem = hardware.meminfo()
    # Graphics drivers keep freed buffers for reuse and return them under pressure.
    data["available"] = min(mem.get("MemTotal", 0), mem.get("MemAvailable", 0) + mem.get("GPUReclaim", 0))
    data["total"] = mem.get("MemTotal", 0)
    data["reclaim"] = mem.get("GPUReclaim", 0)
    time.sleep(max(0, delay - (time.monotonic() - start["at"])))
    data.update(utilization(start, counters()))
    data["hot"] = data["throttle"] or max(data[k] or 0 for k in ("cpuTemp", "gpuTemp", "npuTemp")) >= 85
    data["low"] = data["unplugged"] and data["battery"] is not None and data["battery"] <= 20
    return data


def native(runtime=None):
    import runtime_health
    runtime = runtime or inventory.small_json(catalog.state_dir() / "runtime.json", {}).get("active", "system")
    exe = runtime_health.executable(runtime)
    result = dict(cpu=False, gpu="", vision=False, version="")
    if not exe:
        return result
    try:

        def run(arg):
            p = subprocess.run(
                [exe, arg],
                text=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                timeout=8,
                check=True,
                errors="replace",
            )
            return p.stdout[:256000]

        # Device memory is dynamic. Only the binary's supported options and version are cached.
        path = catalog.CACHE / ("native-flags-" + runtime + ".json")
        stamp = inventory.fingerprint(Path(exe))
        cache = inventory.small_json(path, {})
        options = cache.get("options", {})
        flags = ("vision", "reasoning", "unix", "batchThreads", "poll", "pollBatch", "lazy", "mtp", "cpuRange")
        if (
            cache.get("stamp") != stamp
            or not isinstance(options, dict)
            or not all(isinstance(options.get(k), bool) for k in flags)
            or not isinstance(options.get("version"), str)
            or not isinstance(options.get("build"), str)
        ):
            help_text = run("--help")
            if not all(
                flag in help_text
                for flag in ("--device", "--offline", "--api-key-file", "--no-webui", "--host")
            ):
                return result
            options = dict(
                vision="--mmproj " in help_text,
                reasoning="--reasoning " in help_text,
                unix="UNIX socket" in help_text,
                batchThreads="--threads-batch " in help_text,
                poll="--poll " in help_text,
                pollBatch="--poll-batch " in help_text,
                lazy="--lazy-mode " in help_text,
                mtp="draft-mtp" in help_text,
                cpuRange="--cpu-range " in help_text and "--cpu-range-batch " in help_text,
            )
            version_text = run("--version")
            match = re.search(r"(?im)^version:\s*([a-z0-9._-]{1,40})", version_text)
            options["version"] = match[1] if match else ""
            build = re.search(r"(?i)\bbuild\s+(\d+)\b", version_text)
            options["build"] = build[1] if build else options["version"] if options["version"].isdigit() else ""
            try:
                catalog.save(path, dict(stamp=stamp, options=options))
            except OSError:
                pass
        result.update(runtime=runtime, stamp=stamp)
        result.update({k: options[k] for k in (*flags, "version", "build")})
        result["cpu"] = True
        listing = run("--list-devices")
        device = re.search(r"^\s*((?:Vulkan|CUDA|ROCm|HIP|SYCL)\d+):(.+)$", listing, re.M)
        if device:
            result["gpu"] = device[1]
            mem = re.search(r"\((\d+) MiB, (\d+) MiB free\)", device[2])
            if mem:
                result["capacity"] = int(mem[1]) * 1024**2
                result["free"] = min(result["capacity"], int(mem[2]) * 1024**2)
    except (OSError, subprocess.SubprocessError):
        pass
    return result


def display_device(refresh=False):
    """Reuse the OpenVINO probe briefly on display-only scans. Runs always probe directly."""
    import local_models

    path = catalog.CACHE / "npu-capability.json"
    data = inventory.small_json(path, {})
    when = data.get("at", 0)
    info = data.get("device", {})
    if (
        not refresh
        and isinstance(when, (float, int))
        and 0 <= time.time() - when < 60
        and isinstance(info, dict)
        and isinstance(info.get("name"), str)
        and isinstance(info.get("ready"), bool)
        and isinstance(info.get("whisper"), bool)
    ):
        return info
    device = local_models.probe()
    try:
        catalog.save(path, dict(at=time.time(), device=device))
    except OSError:
        pass
    return device


def overview(hw=None, *, display=False, refresh=False):
    import local_models
    import maintenance
    import vitals

    hw = hardware.profile() if hw is None else hw
    engine, sensors = native(), sample()
    if hw["unified"] and engine.get("free") is not None:
        engine["free"] = min(engine["capacity"], engine["free"] + sensors["reclaim"])
    return vitals.configure(dict(
        hardware.summary(hw),
        local=local_models.inventory(hw["free"], display_device(refresh) if display else None),
        coolMode=maintenance.settings()["coolMode"],
        sensors=sensors,
        native=engine,
    ))
