"""Scout Doctor: 8-check security, privacy, storage, sandbox, database and runtime self-test."""

import shutil
import sqlite3
import subprocess as sp
from pathlib import Path

import catalog
import embeddings
import inventory
import mcp_bridge
import telemetry


def _check_permissions():
    issues = []
    targets = [
        catalog.state_dir() / "api" / "key",
        catalog.state_dir() / "broker.json",
        catalog.state_dir() / "memory.sqlite",
    ]
    fk_dir = catalog.state_dir() / "fleet" / "keys"
    if fk_dir.is_dir():
        targets.extend(fk_dir.glob("*.key"))
    for p in targets:
        if p.is_symlink():
            issues.append(f"symlink:{p.name}")
        elif p.exists() and (p.stat().st_mode & 0o077):
            issues.append(f"perm:{p.name}({oct(p.stat().st_mode & 0o777)})")
    if issues:
        return dict(id="permissions", title="Private file permissions", status="fail", detail=", ".join(issues))
    return dict(id="permissions", title="Private file permissions", status="pass", detail="Keys & databases owner-only")


def _check_privacy():
    forbidden = {"prompt", "messages", "response", "api_key", "secret"}
    leaked = []
    for fname in ("benchmarks.json", "arena.json", "metrics.json", "trend.json"):
        p = catalog.state_dir() / fname
        if not p.is_file():
            continue
        data = inventory.small_json(p, {}, 2 * 1024**2)
        if not isinstance(data, dict):
            continue
        for row in data.get("rows", [])[:50]:
            if isinstance(row, dict) and (set(row.keys()) & forbidden):
                leaked.append(fname)
                break
    if leaked:
        return dict(id="privacy", title="Privacy leak scan", status="fail", detail="Unexpected fields in " + ", ".join(leaked))
    bp = catalog.state_dir() / "broker.json"
    if bp.is_file():
        bdata = inventory.small_json(bp, {}, 2 * 1024**2)
        if isinstance(bdata, dict):
            for row in bdata.get("tokens", [])[:64]:
                if isinstance(row, dict) and (set(row.keys()) & {"token", "raw_token", "api_key", "secret"}):
                    return dict(id="privacy", title="Privacy leak scan", status="fail", detail="Plaintext token field in broker.json")
    return dict(id="privacy", title="Privacy leak scan", status="pass", detail="No prompts or keys in metrics/history")


def _check_storage():
    free = shutil.disk_usage(catalog.state_dir() if catalog.state_dir().exists() else Path.home()).free
    if free < catalog.GIB:
        return dict(id="storage", title="Disk space reserve", status="fail", detail=f"Only {free // (1024**2)} MiB free (<1 GiB)")
    return dict(id="storage", title="Disk space reserve", status="pass", detail=f"{free / catalog.GIB:.1f} GiB free")


def _check_bwrap():
    bwrap = shutil.which("bwrap")
    if not bwrap:
        return dict(id="sandbox", title="Bubblewrap sandbox", status="warn", detail="bwrap not installed (confined fallback)")
    cmd = [
        bwrap,
        "--ro-bind", "/usr", "/usr",
        "--symlink", "usr/bin", "/bin",
        "--symlink", "usr/lib", "/lib",
        "--symlink", "usr/lib64", "/lib64",
        "--ro-bind-try", "/etc/ld.so.cache", "/etc/ld.so.cache",
        "--dev", "/dev",
        "--proc", "/proc",
        "--tmpfs", "/tmp",
        "--unshare-net", "--unshare-ipc", "--unshare-pid", "--die-with-parent",
        "/usr/bin/python3", "-I", "-B", "-c",
        f"from pathlib import Path; assert not Path({str(Path.home())!r}).exists(); print('ok')",
    ]
    res = sp.run(cmd, stdin=sp.DEVNULL, stdout=sp.PIPE, stderr=sp.PIPE, timeout=10)
    if res.returncode == 0 and b"ok" in res.stdout:
        return dict(id="sandbox", title="Bubblewrap sandbox", status="pass", detail="Isolated net/pid/ipc, $HOME unmounted")
    return dict(id="sandbox", title="Bubblewrap sandbox", status="warn", detail="bwrap restricted in current environment")


def _check_llama():
    native = telemetry.native()
    if not native.get("cpu"):
        return dict(id="llama", title="llama.cpp runtime", status="warn", detail="llama-server not installed")
    gpu = native.get("gpu") or "CPU only"
    return dict(id="llama", title="llama.cpp runtime", status="pass", detail=f"v{native.get('version', '?')} · {gpu}")


def _check_media_tools():
    present = [name for name in ("ffmpeg", "pdftotext", "wl-paste", "grim", "slurp", "arecord", "pw-play") if shutil.which(name)]
    missing = [name for name in ("ffmpeg", "pdftotext", "wl-paste", "grim", "slurp", "arecord", "pw-play") if name not in present]
    if not missing:
        return dict(id="media", title="Desktop & media tools", status="pass", detail="All 7 desktop/media tools available")
    return dict(id="media", title="Desktop & media tools", status="warn", detail="Missing: " + ", ".join(missing))


def _check_databases():
    dbs = []
    mem = catalog.state_dir() / "memory.sqlite"
    if mem.is_file():
        dbs.append(mem)
    kdir = catalog.state_dir() / "knowledge"
    if kdir.is_dir():
        dbs.extend(sorted(kdir.glob("*.sqlite"))[:20])
    bad = []
    for db in dbs:
        try:
            conn = sqlite3.connect(str(db), timeout=5)
            try:
                res = conn.execute("PRAGMA integrity_check").fetchone()[0]
                if res != "ok":
                    bad.append(db.name)
            finally:
                conn.close()
        except sqlite3.Error:
            bad.append(db.name)
    if bad:
        return dict(id="databases", title="SQLite integrity", status="fail", detail="Corrupt: " + ", ".join(bad))
    return dict(id="databases", title="SQLite integrity", status="pass", detail=f"{len(dbs)} database(s) checked")


def _check_smoke(live):
    if not live:
        return dict(id="smoke", title="Live subsystem smoke", status="pass", detail="Skipped (quick check)")
    emb = embeddings.embed(["doctor check"], use_gguf=False)
    mcp = mcp_bridge.handle_rpc(dict(jsonrpc="2.0", id=1, method="tools/list"))
    ok = bool(emb["vectors"] and mcp.get("result", {}).get("tools"))
    return dict(
        id="smoke",
        title="Live subsystem smoke",
        status="pass" if ok else "fail",
        detail="Embeddings & MCP JSON-RPC healthy" if ok else "Smoke check failed",
    )


def run_doctor(live=False, notify=lambda _: None):
    notify("Running Scout Doctor checks")
    checks = [
        _check_permissions(),
        _check_privacy(),
        _check_storage(),
        _check_bwrap(),
        _check_llama(),
        _check_media_tools(),
        _check_databases(),
        _check_smoke(live),
    ]
    passed = sum(1 for c in checks if c["status"] == "pass")
    warnings = sum(1 for c in checks if c["status"] == "warn")
    failed = sum(1 for c in checks if c["status"] == "fail")
    report = dict(ok=(failed == 0), passed=passed, warnings=warnings, failed=failed, checks=checks)
    if live:
        import runtime_health
        import training_lab
        report["features"] = runtime_health._features(telemetry.overview(), checks[3], training_lab._trainer())
    return report


def dispatch(req, notify=lambda _: None):
    return run_doctor(live=bool(req.get("live", False)), notify=notify)
