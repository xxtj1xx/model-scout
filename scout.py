"""Model Scout hardware, local library and explicit install/start actions."""
import fcntl
import os
import re
import secrets
import shutil
import socket
import subprocess as sp
import sys
import time
from pathlib import Path
from urllib.error import URLError
from urllib.request import urlopen, Request
from urllib.parse import quote
import hashlib
import http.client
import json

from catalog import CACHE, DATA, GIB, HF, emit, file_record, read, revision_info, save
import engines
import catalog
from hardware import KINDS, plan, present, profile, summary

LIB = DATA / "library.json"
MEDIA = DATA / "media.json"
STATUS = CACHE / "status.json"
PREFIX = "io.github.xxtj1xx.model-scout-"
output = engines.output

def status(message, busy=True):
    save(STATUS, dict(message=message, busy=busy, pid=os.getpid()))


def active(uid):
    return CACHE / (uid+".container")


def installed():
    return {**read(LIB, {}), **read(MEDIA,{})}


def container(uid):
    cid = read(active(uid), "")
    if not cid:
        cid = output("podman","ps","--no-trunc","--filter","label=io.github.xxtj1xx.model-scout="+PREFIX+uid,"--format","{{.ID}}")
    if re.fullmatch("[a-f0-9]{64}",cid) and output("podman","inspect","--format","{{.State.Running}}",cid)=="true":
        return cid


def library():
    state = read(STATUS, {})
    if state.get("busy") and not Path(f"/proc/{state['pid']}").exists():
        state = dict(message="Interrupted · click Install again to restart safely", busy=False)
    items = installed()
    for uid, item in items.items():
        item["running"] = bool(container(uid))
    return dict(items=items, **state)


def check_sources(row, q):
    files = q["files"]
    sources = q.get("sources", [[row["repo"],row["sha"]]] * len(files))
    names = {Path(f[0]).name for f in files}
    if (not files or len(sources)!=len(files) or len(names)!=len(files)
            or q["size"] != sum(f[1] for f in files)):
        raise ValueError("Incomplete or conflicting files")
    checked = {}
    for record, (repo, sha) in zip(files,sources):
        if (repo,sha) not in checked:
            info = revision_info(repo,sha)
            checked[repo,sha] = {f["rfilename"]:file_record(f) for f in info["siblings"][:2500]}
        if checked[repo,sha].get(record[0]) != record:
            raise ValueError("Missing or changed file metadata")
    return sources


def verify(path, size, digest):
    return (path.is_file() and not path.is_symlink() and path.stat().st_size==size
            and engines.digest(path)==digest)


def download(folder, q, sources):
    folder.mkdir(mode=0o700,exist_ok=True)
    tmp = folder/"download.part"
    tmp.unlink(missing_ok=True)
    remaining = q["size"]
    complete = set()
    for name, size, digest in q["files"]:
        dest = folder/Path(name).name
        if verify(dest,size,digest):
            complete.add(name)
            remaining -= size
        else:
            dest.unlink(missing_ok=True)
    if shutil.disk_usage(folder).free < remaining + GIB:
        raise ValueError(f"Not enough disk · need {remaining/GIB+1:.2f} GiB free")
    done = q["size"] - remaining
    for (name,size,digest), (repo,sha) in zip(q["files"], sources):
        if name in complete:
            continue
        dest = folder/Path(name).name
        url = HF+repo+"/resolve/"+sha+"/"+quote(name)
        checksum = hashlib.sha256()
        received = last = 0
        try:
            with urlopen(Request(url,headers={"User-Agent":"ModelScout/2.0"}),timeout=60) as src, tmp.open("xb") as out:
                while chunk := src.read(2**20):
                    received += len(chunk)
                    if received>size or (received==len(chunk) and name.lower().endswith(".gguf") and chunk[:4]!=b"GGUF"):
                        raise ValueError("Invalid model data")
                    checksum.update(chunk)
                    out.write(chunk)
                    if time.monotonic()-last>=1:
                        status(f"Downloading {q['label']} · {(done+received)/q['size']:.1%} of {q['size']/GIB:.2f} GiB")
                        last = time.monotonic()
                out.flush()
                os.fsync(out.fileno())
            if received!=size or checksum.hexdigest()!=digest:
                raise ValueError("Download interrupted or SHA-256 mismatch · retry Install")
            tmp.replace(dest)
            done += size
        finally:
            tmp.unlink(missing_ok=True)


def install(key, repo, revision, number, hw, items, recipe=""):
    if not re.fullmatch("popular|[0-9a-f]{16}",key):
        raise ValueError("Unknown catalog")
    rows = read(CACHE/(key+".json"),{}).get("rows",[])
    row = next((r for r in rows if r["repo"]==repo and r["sha"]==revision and r["recipe"]==recipe),None)
    if not row or not 0 <= int(number) < len(row["quants"]):
        raise ValueError("Refresh the catalog and select a quant")
    q = row["quants"][int(number)]
    kind = KINDS[row["group"]]
    specs = dict(engines.recipes())
    cost = plan(hw,row,q,specs)
    if not row["public"] or row["gated"] or not all(f[2] for f in q["files"]):
        raise ValueError("Requires public, ungated MIT/Apache files with SHA-256")
    if kind not in hw["runtimes"]:
        raise ValueError("No runtime for this GPU yet")
    if kind=="vision" and not q.get("projector"):
        raise ValueError("No matching projector")
    if kind in ("sdcpp","acestep"):
        spec = specs.get(recipe)
        if not spec or spec["runtime"]!=hw["runtimes"][kind]["stem"] or not q.get("sources"):
            raise ValueError("No matching pipeline")
    if cost["rank"]==2:
        raise ValueError("Model exceeds the memory budget")
    uid = hashlib.sha256(json.dumps([repo,revision,q["files"],kind]).encode()).hexdigest()[:16]
    status("Checking licenses, file sizes and hashes…")
    sources = check_sources(row,q)
    folder = DATA/uid
    if not folder.exists():
        staging = CACHE/uid
        download(staging,q,sources)
        staging.rename(folder)
    else:
        download(folder,q,sources)
    if uid not in items:
        with socket.socket() as sock:
            sock.bind(("127.0.0.1",0))
            port = sock.getsockname()[1]
        if any(x["port"]==port for x in items.values()):
            raise ValueError("Port conflict · retry")
        if not (DATA/"key").exists():
            with (DATA/"key").open("x") as stream:
                stream.write(secrets.token_hex(32))
        items[uid] = dict(id=PREFIX+uid,repo=repo,label=q["label"],port=port,weights=q["size"],kv=row["kv"],
                          file=Path(q["files"][0][0]).name,ctx=row["ctx"],revision=revision,
                          engine=kind,projector=q.get("projector"),files=q["files"],
                          roles=q.get("roles",{}),recipe=recipe)
        target = MEDIA if recipe else LIB
        save(target,{**read(target,{}),uid:items[uid]})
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
    if item["recipe"] and specs.get(item["recipe"],{}).get("runtime")!=engine["stem"]:
        raise ValueError("Installed pipeline needs its original runtime")
    cost = plan(hw,item,{"size":item["weights"]},specs)
    if cost["rank"] or (not hw["unified"] and hw["gpuFree"] is None):
        return "Installed · check free RAM and GPU memory, then Start from Library"
    item["variant"] = cost["variant"]
    folder = DATA/uid
    status("Verifying local files…")
    for name,size,digest in item["files"]:
        if not verify(folder/Path(name).name,size,digest):
            raise ValueError("Missing or damaged weights · repeat Install")
    status("Starting server · checking authentication and readiness")
    key = (DATA/"key").read_text().strip()
    if not re.fullmatch("[a-f0-9]{64}",key):
        raise ValueError("Invalid plugin API key")
    cmd = engines.command(engine,item,folder)
    result = sp.check_output(cmd,env={**os.environ,engine["key"]:key},text=True,timeout=45).strip()
    if not re.fullmatch("[0-9a-f]{64}",result):
        raise ValueError("Container failed to start")
    try:
        save(active(uid),result)
        for i in range(240):
            time.sleep(1)
            if i%4==0 and not container(uid):
                raise ValueError("Server exited · check architecture and available memory")
            try:
                if engines.ready(item,key):
                    if kind=="chat":
                        return "Ready · /reload in pi, then /model → Model Scout"
                    return f"Ready · {kind} on 127.0.0.1:{item['port']} · see README for API"
            except (OSError,http.client.HTTPException):
                continue
        raise ValueError("Startup timed out · stopped server")
    except BaseException:
        sp.run(["podman","stop",result],timeout=30)
        raise


def action(op,*args):
    CACHE.mkdir(parents=True,exist_ok=True)
    with (CACHE/"lock").open("w") as lock:
        try:
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:
            return
        try:
            status("Checking local runtime…")
            items = installed()
            if op=="stop":
                uid = args[0]
                if uid not in items:
                    raise ValueError("Unknown installation")
                cid = container(uid)
                if cid:
                    sp.run(["podman","stop",cid],check=True,timeout=30)
                message = "Stopped"
            else:
                hw = profile()
                uid = install(*args[:4],hw,items,*args[4:]) if op=="install" else args[0]
                message = start(uid,items,profile() if op=="install" else hw)
            status(message,False)
        except (URLError,TimeoutError,ConnectionError,http.client.HTTPException):
            status("HF unreachable or download interrupted · retry Install to restart",False)
        except Exception as exc:
            message = str(exc) if isinstance(exc,(ValueError,OSError)) else type(exc).__name__
            status("Failed · "+message[:120],False)


if __name__=="__main__":
    os.umask(0o077)
    op,*args = sys.argv[1:]
    if op in ("scan","browse"):
        hw = profile()
        if op=="scan":
            emit(summary(hw))
        else:
            emit(dict(hardware=summary(hw)))
            catalog.catalog(*args,publish=lambda obj: emit(present(obj,hw)))
    elif op=="library":
        emit(library())
    elif op in ("install","start","stop"):
        action(op,*args)

