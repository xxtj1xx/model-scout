"""Sandboxed autonomous local jobs with bwrap isolation, battery/thermal governance & audit trails."""

import json
import os
import re
import secrets
import shutil
import subprocess as sp
import time
from pathlib import Path

import catalog
import conversation
import inventory
import telemetry
import vitals
import workloads

MAX_JOBS = 40
JID = re.compile(r"^[a-f0-9]{12}$")
SOURCE_EXTS = {".py", ".ts", ".js", ".qml", ".md", ".txt", ".json", ".toml", ".yaml", ".rs", ".go", ".c", ".cpp", ".h"}
SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", "target", "build", "dist"}
FORBIDDEN_SUFFIXES = (".ssh", ".gnupg", ".config/omarchy", ".local/state/model-scout")


def _jobs_dir():
    d = catalog.state_dir() / "jobs"
    if d.is_symlink():
        raise ValueError("Unexpected jobs directory")
    d.mkdir(mode=0o700, parents=True, exist_ok=True)
    return d


def _job_path(jid):
    if not isinstance(jid, str) or not JID.fullmatch(jid):
        raise ValueError("Invalid job ID")
    p = _jobs_dir() / f"{jid}.json"
    if p.is_symlink():
        raise ValueError("Unexpected job record")
    return p


def _cancel_flag(jid):
    if not isinstance(jid, str) or not JID.fullmatch(jid):
        raise ValueError("Invalid job ID")
    return _jobs_dir() / f"{jid}.cancel"


def validate_workspace(path_text):
    raw = Path(str(path_text or "")).expanduser()
    if not raw.is_absolute():
        raise ValueError("Use an absolute workspace path")
    try:
        resolved = raw.resolve(strict=True)
    except OSError:
        raise ValueError("Workspace directory not found")
    home = Path.home().resolve()
    if not resolved.is_dir() or resolved == Path("/") or resolved == home:
        raise ValueError("Choose a project subdirectory inside your home folder")
    if not resolved.is_relative_to(home):
        raise ValueError("Workspace must live inside your home folder")
    if resolved.is_relative_to(catalog.DATA.resolve()) or resolved.is_relative_to(catalog.state_dir().resolve()):
        raise ValueError("Scout data and state directories cannot be job workspaces")
    rel_str = str(resolved.relative_to(home))
    for bad in FORBIDDEN_SUFFIXES:
        if rel_str == bad or rel_str.startswith(bad + "/"):
            raise ValueError("Sensitive configuration directory cannot be used as a job workspace")
    return resolved


_SANDBOX_READER = r"""
import json, os, sys
from pathlib import Path

root = Path("/workspace")
exts = set(sys.argv[1].split(","))
max_files = int(sys.argv[2])
skip = {".git", "node_modules", "__pycache__", ".venv", "venv", "target", "build", "dist"}
items = []
for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
    dp = Path(dirpath)
    dirnames[:] = sorted(d for d in dirnames if d not in skip and not d.startswith("."))[:64]
    for fn in sorted(filenames):
        if fn.startswith("."):
            continue
        fp = dp / fn
        if fp.is_symlink() or fp.suffix.lower() not in exts:
            continue
        try:
            st = fp.stat()
            if st.st_size == 0 or st.st_size > 262144:
                continue
            text = fp.read_text(encoding="utf-8", errors="replace")[:4000]
            rel = "/workspace/" + str(fp.relative_to(root))
            items.append({"path": rel, "bytes": st.st_size, "text": text})
        except OSError:
            continue
        if len(items) >= max_files:
            break
    if len(items) >= max_files:
        break
print(json.dumps({"items": items, "home_visible": Path(sys.argv[3]).exists()}))
"""


def sandbox_exec(workspace_root, exts=SOURCE_EXTS, max_files=8):
    """Read project files inside a read-only, network-unshared bubblewrap sandbox."""
    ws = validate_workspace(workspace_root)
    bwrap = shutil.which("bwrap")
    ext_arg = ",".join(sorted(exts))
    host_home_probe = str(Path.home().resolve())
    if bwrap:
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
            "--ro-bind", str(ws), "/workspace",
            "--unshare-net",
            "--unshare-ipc",
            "--unshare-pid",
            "--die-with-parent",
            "/usr/bin/python3", "-I", "-B", "-c", _SANDBOX_READER,
            ext_arg, str(int(max_files)), host_home_probe,
        ]
        res = sp.run(cmd, stdin=sp.DEVNULL, stdout=sp.PIPE, stderr=sp.PIPE, timeout=20)
        if res.returncode == 0 and res.stdout:
            data = json.loads(res.stdout.decode("utf-8", errors="replace"))
            data["sandbox"] = "bwrap"
            return data
    # Strict realpath-confined read-only fallback when bwrap userns is unavailable
    items = []
    for dirpath, dirnames, filenames in os.walk(ws, followlinks=False):
        dp = Path(dirpath)
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS and not d.startswith("."))[:64]
        for fn in sorted(filenames):
            if fn.startswith("."):
                continue
            fp = dp / fn
            if fp.is_symlink() or fp.suffix.lower() not in exts:
                continue
            try:
                rp = fp.resolve(strict=True)
                if not rp.is_relative_to(ws):
                    continue
                st = rp.stat()
                if st.st_size == 0 or st.st_size > 262144:
                    continue
                text = rp.read_text(encoding="utf-8", errors="replace")[:4000]
                items.append(dict(path="/workspace/" + str(rp.relative_to(ws)), bytes=st.st_size, text=text))
            except OSError:
                continue
            if len(items) >= max_files:
                break
        if len(items) >= max_files:
            break
    return dict(items=items, sandbox="confined", home_visible=False)


def check_governance(jid, job_cfg, hw=None):
    """Return (status, reason) if job must pause/cancel, else ('ok', '')."""
    flag = _cancel_flag(jid)
    if flag.exists():
        flag.unlink(missing_ok=True)
        return "cancelled", "Cancelled by user"
    info = hw if hw is not None else telemetry.overview()
    sensors = info.get("sensors", {})
    min_batt = int(job_cfg.get("minBattery", 25))
    if sensors.get("unplugged") and sensors.get("battery") is not None and sensors["battery"] <= min_batt:
        return "paused", "Paused · battery below threshold"
    max_temp = int(job_cfg.get("maxTemp", 78))
    if vitals.hottest(sensors) >= max_temp:
        return "paused", "Paused · thermal ceiling reached"
    if workloads.busy_devices():
        return "paused", "Paused · yielded to active interactive run"
    return "ok", ""


def _save_job(job):
    catalog.save(_job_path(job["id"]), job)


def _load_job(jid):
    p = _job_path(jid)
    if not p.is_file():
        raise ValueError("Job not found")
    return inventory.small_json(p, {}, 2 * 1024**2)


def listing():
    rows = []
    for p in sorted(_jobs_dir().glob("*.json")):
        if not JID.fullmatch(p.stem) or p.is_symlink():
            continue
        j = inventory.small_json(p, {}, 2 * 1024**2)
        if j:
            rows.append(
                dict(
                    id=j["id"],
                    title=j.get("title", ""),
                    kind=j.get("kind", ""),
                    status=j.get("status", "queued"),
                    reason=j.get("reason", ""),
                    sandbox=j.get("sandbox", ""),
                    auditCount=len(j.get("audit", [])),
                    outputCount=len(j.get("outputs", [])),
                    minBattery=j.get("minBattery", 25),
                    updatedAt=j.get("updatedAt", 0),
                )
            )
    rows.sort(key=lambda r: -r["updatedAt"])
    return rows[:MAX_JOBS]


def create(req):
    kind = req.get("kind", "repo-audit")
    if kind not in ("repo-audit", "batch-prompts", "knowledge-refresh"):
        raise ValueError("Unknown job kind")
    title = str(req.get("title", "")).strip()[:60]
    if not title:
        raise ValueError("Enter a job title")
    existing = listing()
    if len(existing) >= MAX_JOBS:
        raise ValueError("Delete an old job before creating another")
    min_batt = int(req.get("minBattery", 25))
    max_temp = int(req.get("maxTemp", 78))
    if not 5 <= min_batt <= 95 or not 60 <= max_temp <= 90:
        raise ValueError("Set battery (5–95%) and thermal (60–90 °C) thresholds")
    cfg = dict(
        id=secrets.token_hex(6),
        title=title,
        kind=kind,
        status="queued",
        reason="",
        minBattery=min_batt,
        maxTemp=max_temp,
        device=req.get("device", "Auto") if req.get("device", "Auto") in ("Auto", "CPU", "GPU", "NPU") else "Auto",
        key=str(req.get("key", ""))[:100],
        workspace="",
        items=[],
        template="",
        collection="",
        sandbox="",
        audit=[],
        outputs=[],
        updatedAt=int(time.time()),
    )
    if kind == "repo-audit":
        cfg["workspace"] = str(validate_workspace(req.get("workspace", "")))
    elif kind == "batch-prompts":
        raw_items = req.get("items", [])
        if not isinstance(raw_items, list) or not 1 <= len(raw_items) <= 32:
            raise ValueError("Provide 1–32 batch input items")
        cfg["items"] = [str(x)[:1200] for x in raw_items]
        cfg["template"] = str(req.get("template", "{{item}}")).strip()[:1000]
    elif kind == "knowledge-refresh":
        cfg["collection"] = str(req.get("collection", ""))
        if not cfg["collection"]:
            raise ValueError("Select a knowledge collection")
    _save_job(cfg)
    return dict(job=cfg, jobs=listing())


def run_job(jid, notify=lambda _: None):
    job = _load_job(jid)
    _cancel_flag(jid).unlink(missing_ok=True)
    job["status"] = "running"
    job["reason"] = ""
    job["outputs"] = []
    job["audit"] = []
    _save_job(job)

    def log_audit(step, action, status, note="", device="", tokens=None):
        safe_note = str(note).replace(str(Path.home()), "~")[:160]
        job["audit"].append(
            dict(at=int(time.time()), step=step, action=action, device=device, tokens=tokens, status=status, note=safe_note)
        )
        job["updatedAt"] = int(time.time())

    if job["kind"] == "knowledge-refresh":
        state, reason = check_governance(jid, job)
        if state != "ok":
            job["status"], job["reason"] = state, reason
            log_audit(1, "governance", state, reason)
            _save_job(job)
            return dict(job=job, jobs=listing())
        import knowledge
        notify("Refreshing collection")
        res = knowledge.dispatch(dict(action="reindex", id=job["collection"]), notify)
        job["outputs"].append(dict(target=job["collection"], text=f"Indexed {res['collection']['files']} files"))
        log_audit(1, "knowledge-refresh", "ok", f"chunks={res['collection']['chunks']}")
        job["status"] = "complete"
        _save_job(job)
        return dict(job=job, jobs=listing())

    if job["kind"] == "repo-audit":
        notify("Scanning workspace in read-only sandbox")
        snap = sandbox_exec(job["workspace"], max_files=8)
        job["sandbox"] = snap["sandbox"]
        log_audit(0, "sandbox-scan", "ok", f"{snap['sandbox']} files={len(snap['items'])}")
        work_items = [(it["path"], f"Briefly summarize the purpose and any risks of {it['path']}:\n\n{it['text']}") for it in snap["items"]]
    else:
        job["sandbox"] = "template"
        work_items = [(f"item-{i}", job["template"].replace("{{item}}", txt)) for i, txt in enumerate(job["items"], 1)]

    for idx, (label, prompt) in enumerate(work_items, 1):
        state, reason = check_governance(jid, job)
        if state != "ok":
            job["status"], job["reason"] = state, reason
            log_audit(idx, "governance", state, reason)
            _save_job(job)
            return dict(job=job, jobs=listing())
        notify(f"Job {idx}/{len(work_items)} · {label}")
        try:
            ans = conversation.reply(
                dict(messages=[dict(role="user", content=prompt)], device=job["device"], key=job["key"], limit=384),
                notify,
                None,
            )
            job["outputs"].append(dict(target=label, text=ans["text"]))
            log_audit(idx, job["kind"], "ok", label, device=ans.get("device", ""), tokens=ans.get("tokens"))
        except ValueError as exc:
            job["status"] = "paused"
            job["reason"] = str(exc)[:160]
            log_audit(idx, job["kind"], "paused", job["reason"])
            _save_job(job)
            return dict(job=job, jobs=listing())
    job["status"] = "complete"
    job["reason"] = ""
    _save_job(job)
    return dict(job=job, jobs=listing())


def dispatch(req, notify=lambda _: None):
    action = req.get("action")
    if action == "list":
        return dict(jobs=listing())
    if action == "detail":
        return dict(job=_load_job(req.get("id", "")))
    if action == "create":
        return create(req)
    if action == "run":
        return run_job(req.get("id", ""), notify)
    if action == "cancel":
        flag = _cancel_flag(req.get("id", ""))
        flag.touch(mode=0o600)
        return dict(jobs=listing(), cancelled=True)
    if action == "delete":
        jid = req.get("id", "")
        _job_path(jid).unlink(missing_ok=True)
        _cancel_flag(jid).unlink(missing_ok=True)
        return dict(jobs=listing())
    raise ValueError("Unknown job action")
