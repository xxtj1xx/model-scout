"""One detached, low-priority queue per Scout state directory, with atomic unit receipts."""
import fcntl
import os
from pathlib import Path
import shutil
import signal
import subprocess as sp
import sys
import time

import catalog
import inventory
import telemetry
import vitals
import work_store as store

VOLATILE = Path("/dev/shm")
KINDS = ("recording", "review-draft", "project-index", "batch", "benchmark", "calibration", "index", "transcribe", "training")
ACTIVE = ("running", "pausing", "cancelling")
TERMINAL = ("completed", "cancelled", "expired")
SCHEMA = """
CREATE TABLE IF NOT EXISTS queue(
 id TEXT PRIMARY KEY, kind TEXT NOT NULL, status TEXT NOT NULL, priority INTEGER NOT NULL,
 done INTEGER NOT NULL, total INTEGER NOT NULL, persistent INTEGER NOT NULL,
 created REAL NOT NULL, updated REAL NOT NULL, reason TEXT NOT NULL DEFAULT '',
 minBattery INTEGER NOT NULL, maxTemp INTEGER NOT NULL, attempts INTEGER DEFAULT 0,
 dedupe TEXT UNIQUE
);
"""
def database(write=False):
    return store.database("queue",SCHEMA,write)


def payload_dir(job, create=False):
    uid = store.ident(job["id"])
    if job["persistent"]:
        base = store.root() / "jobs"
    else:
        # Reboot discards sensitive data. Only progress and kind live in SQLite.
        base = VOLATILE / ("model-scout-"+str(os.getuid())+"-"+inventory.key_for(str(store.root().resolve())))
    if create:
        return store.private(store.private(base)/uid)
    if not base.exists() or not (base/uid).exists():
        return None
    return store.private(store.private(base)/uid)


def _remove(job):
    folder = payload_dir(job)
    if folder:
        shutil.rmtree(folder)


def _item(db, uid):
    row = db.execute("SELECT * FROM queue WHERE id=?", (store.ident(uid),)).fetchone()
    if row is None:
        raise ValueError("Queue item not found")
    return dict(row)


def _update(db, uid, state, message=""):
    db.execute("UPDATE queue SET status=?, reason=?, updated=? WHERE id=?",
               (state, message, time.time(), uid))


def _prepare(kind, req):
    # Keep submitted payloads separate from CLI arguments and the permanent job ledger.
    import routing
    if kind not in KINDS:
        raise ValueError("Choose a supported background operation")
    device = req.get("device","Auto")
    if device not in routing.DEVICES:
        raise ValueError("Choose a local device")
    model = store.text(req.get("model",""),200,True)
    if kind=="review-draft":
        import patch_lab
        task=patch_lab.load(req.get("project"),req.get("id"))
        if task["status"]!="planned" or task["planVersion"]!=req.get("planVersion"):
            raise ValueError("Choose a saved task")
        return dict(project=task["project"],id=task["id"],planVersion=task["planVersion"]),1
    if kind == "batch":
        prompts = req.get("prompts")
        if not isinstance(prompts,list) or not 1<=len(prompts)<=256:
            raise ValueError("Choose 1 to 256 prompts")
        return dict(model=model,device=device,prompts=[store.text(s,3000) for s in prompts],
                    limit=store.number(req.get("limit",256),1,2048)), len(prompts)
    if kind in ("benchmark","calibration"):
        if not model:
            raise ValueError("Choose a model")
        return dict(model=model,device=device,profile=req.get("profile","Fast")),1
    if kind=="recording":
        import recordings
        return recordings.prepare(req)
    if kind == "transcribe":
        import voice_assistant
        path = voice_assistant._validate_audio_path(req.get("path"))
        return dict(path=str(path), stamp=inventory.fingerprint(path)),1
    if kind=="project-index":
        import projects
        return dict(id=projects.get(req.get("target"))["id"]),1
    if kind in ("training","index"):
        key = store.text(req.get("target"),48)
        if kind == "training":
            import training_lab
            if training_lab._load_run(key).get("status") not in ("queued","paused","failed"):
                raise ValueError("Choose a queued, paused or failed training run")
        return dict(id=key),1
    raise ValueError("Unknown job type")


def launch():
    sp.Popen([sys.executable, "-B", str(Path(__file__).resolve()), "drain"],
             stdin=sp.DEVNULL,stdout=sp.DEVNULL,stderr=sp.DEVNULL,
             start_new_session=True, close_fds=True)


def enqueue(kind, req, *, start=True, dedupe=None):
    payload,total = _prepare(kind,req)
    persistent = req.get("persist") is True
    job = dict(id=store.token(), kind=kind, total=total, persistent=int(persistent))
    uid = job["id"]
    priority = store.number(req.get("priority",1),0,2)
    min_batt = store.number(req.get("minBattery",20),5,95)
    max_temp = store.number(req.get("maxTemp",82),65,88)
    now = time.time()
    if kind=="training" and dedupe is None:
        dedupe = inventory.key_for(("training",payload["id"]))
    with database(True) as db:
        if dedupe:
            prior = db.execute("SELECT id FROM queue WHERE dedupe=?", (dedupe,)).fetchone()
            if prior:
                return prior["id"]
        if db.execute("SELECT COUNT(*) FROM queue").fetchone()[0] >= 512:
            raise ValueError("Remove finished jobs before adding more")
        folder = payload_dir(job,True)
        store.save(folder/"request.json",payload)
        db.execute("INSERT INTO queue(id,kind,status,priority,done,total,persistent,created,updated,minBattery,maxTemp,dedupe) "
                   "VALUES(?,?,'queued',?,0,?,?,?,?,?,?,?)",
                   (uid,kind,priority,total,int(persistent),now,now,min_batt,max_temp,dedupe))
    if start:
        launch()
    return uid


def _recover(db):
    for row in db.execute("SELECT * FROM queue WHERE status IN ('running','pausing','cancelling')").fetchall():
        _sync_training(row,"cancelled" if row["status"]=="cancelling" else "paused","Queue worker stopped")
        if row["status"] == "cancelling":
            _remove(row)
            _update(db,row["id"],"cancelled")
        elif row["status"] == "pausing":
            _update(db,row["id"],"paused")
        else:
            _update(db,row["id"],"interrupted","Worker stopped · resume to continue")


def recover():
    with store.lock("dispatcher",False) as leader:
        if leader is not None:
            with database(True) as db:
                _recover(db)


def control(uid, action, priority=1):
    recover()
    with database(True) as db:
        job = _item(db,uid)
        old = job["status"]
        if action == "forget" and old not in (*ACTIVE,"queued"):
            _remove(job)
            db.execute("DELETE FROM queue WHERE id=?", (uid,))
        elif action == "cancel" and old not in TERMINAL:
            if old in ACTIVE:
                _update(db,uid,"cancelling")
            else:
                _remove(job)
                _update(db,uid,"cancelled")
        elif action == "pause" and old in ("running","queued"):
            _update(db,uid,"pausing" if old=="running" else "paused")
        elif action == "resume" and old in ("paused","interrupted","failed"):
            if not payload_dir(job):
                raise ValueError("Temporary inputs expired · submit a new job")
            _update(db,uid,"queued")
        elif action == "priority" and old not in TERMINAL:
            db.execute("UPDATE queue SET priority=? WHERE id=?", (store.number(priority,0,2),uid))
        else:
            raise ValueError("Queue state changed · refresh before continuing")
    if action == "resume":
        launch()


def listing():
    recover()
    with database(True) as db:
        rows = []
        for item in db.execute("SELECT * FROM queue ORDER BY priority DESC,created DESC").fetchall():
            job = dict(item)
            job.pop("dedupe")
            path = payload_dir(job)
            if job["status"] not in ("cancelled","expired") and not job["persistent"]:
                if not path or (job["status"] in ("completed","failed","interrupted","paused")
                                and time.time()-job["updated"]>86400):
                    _remove(job)
                    _update(db,job["id"],"expired","Temporary input expired")
                    job.update(status="expired",reason="Temporary input expired")
            job["resumeMode"] = "continue" if job["kind"] in ("batch","recording") else "restart"
            rows.append(job)
        return rows


def details(uid):
    with database() as db:
        job = _item(db,uid)
        folder = payload_dir(job)
        outputs = []
        if folder is not None:
            for i in range(job["done"]):
                outputs.append(store.load(folder/f"out-{i}.json"))
            if (folder/"error.json").is_file():
                job["error"] = store.load(folder/"error.json").get("error","")
            if (folder/"progress.json").is_file():
                job["progress"] = store.load(folder/"progress.json").get("text","")
        job["outputs"] = outputs
        job.pop("dedupe")
        return job


def _perform(kind, req, index, notify, folder):
    if kind=="review-draft":
        import patch_lab
        return patch_lab.run_job(req["project"],req["id"],req["planVersion"],folder.name,notify)
    if kind == "batch":
        import conversation
        result = conversation.reply(dict(messages=[dict(role="user",content=req["prompts"][index])],
                                         key=req["model"],device=req["device"],limit=req["limit"],
                                         useMemory=False,_local_only=True),notify,None)
        return dict(text=result["text"],device=result.get("device",""),model=result.get("title",""))
    if kind == "benchmark":
        import inference
        result = inference.execute(dict(benchmark=True,key=req["model"],device=req["device"]),notify)
        return result
    if kind == "calibration":
        import calibration
        return calibration.run(req,notify)
    if kind == "project-index":
        import projects
        return projects.sync(req["id"],notify)
    if kind == "index":
        import knowledge
        return knowledge.dispatch(dict(action="reindex",id=req["id"]),notify)["collection"]
    if kind=="recording":
        import recordings
        return recordings.transcribe(req,index,notify,folder)
    if kind == "transcribe":
        import voice_assistant
        if inventory.fingerprint(Path(req["path"])) != req["stamp"]:
            raise ValueError("Audio changed since it was queued")
        return voice_assistant.transcribe_segments(req["path"],notify=notify)
    if kind == "training":
        import training_lab
        rec = training_lab._load_run(req["id"])
        if rec["status"]!="complete":
            rec = training_lab.execute_run(req["id"],notify=notify)["run"]
        if rec["status"] != "complete":
            raise ValueError(rec.get("reason") or "Training incomplete")
        return dict(id=rec["id"],adapter=rec.get("importedAdapterId",""))
    raise ValueError("Unsupported operation")


def unit(uid):
    with database() as db:
        job = _item(db,uid)
    if job["status"] != "running":
        return
    folder = payload_dir(job)
    if not folder:
        raise ValueError("Temporary inputs unavailable")
    index = job["done"]
    output = folder/f"out-{index}.json"
    if output.exists():
        # Receipt committed before an interrupted ledger update.
        store.load(output)
        return
    def notify(text):
        store.save(folder/"progress.json", {"text":str(text)[:180]})
    try:
        req = store.load(folder/"request.json")
        (folder/"error.json").unlink(missing_ok=True)
        result = _perform(job["kind"],req,index,notify,folder)
        store.save(output,result)
    except Exception as exc:
        message=str(exc)[:200] if isinstance(exc,ValueError) else type(exc).__name__
        store.save(folder/"error.json",dict(error=message))
        raise


def _reason(job):
    info = telemetry.power()
    if info["unplugged"] and info["battery"] is not None and info["battery"] <= job["minBattery"]:
        return "Battery below threshold"
    if vitals.hottest(telemetry.temperatures()) >= job["maxTemp"]:
        return "Thermal ceiling reached"
    return ""


def _halt(child):
    # Only signal an unreaped leader we spawned in its own process group.
    if child.poll() is not None:
        return
    try:
        os.killpg(child.pid,signal.SIGTERM)
        try:
            child.wait(timeout=4)
        except sp.TimeoutExpired:
            os.killpg(child.pid,signal.SIGKILL)
            child.wait(timeout=4)
    except ProcessLookupError:
        pass


def _run(job, leader):
    uid = job["id"]
    pause = _reason(job)
    if pause:
        return "paused",pause
    if not payload_dir(job):
        return "expired","Temporary input unavailable"
    env = dict(os.environ, MODEL_SCOUT_QUEUE_JOB=uid)
    child = sp.Popen([sys.executable,"-B",str(Path(__file__).resolve()),"unit",uid],
                     stdin=sp.DEVNULL,stdout=sp.DEVNULL,stderr=sp.DEVNULL,env=env,
                     pass_fds=(leader.fileno(),), start_new_session=True)
    check_at = time.monotonic()+1
    try:
        while child.poll() is None:
            with database() as db:
                status = _item(db,uid)["status"]
            if status != "running":
                return status,""
            if (store.root() / ("yield-"+uid)).exists():
                return "queued","Yielded to interactive inference"
            if time.monotonic() >= check_at:
                pause = _reason(job)
                if pause:
                    return "paused",pause
                check_at = time.monotonic()+2
            time.sleep(.25)
    finally:
        _halt(child)
        (store.root() / ("yield-"+uid)).unlink(missing_ok=True)
    if child.returncode:
        return "failed","Open details for the error"
    return "finished",""


def _sync_training(job,state,reason):
    if job["kind"]!="training":
        return
    import training_lab
    folder=payload_dir(job)
    if not folder or not (folder/"request.json").is_file():
        return
    try:
        rec=training_lab._load_run(store.load(folder/"request.json")["id"])
        if rec["status"] not in ("complete","failed","cancelled"):
            rec.update(status=state,reason=reason,updatedAt=int(time.time()))
            training_lab._save_run(rec)
    except (ValueError,OSError,KeyError):
        pass


def _commit(uid,status,reason):
    with database(True) as db:
        job = _item(db,uid)
        folder = payload_dir(job)
        if job["status"] == "cancelling":
            _sync_training(job,"cancelled","Cancelled by user")
            _remove(job)
            _update(db,uid,"cancelled")
            return
        if not folder:
            _update(db,uid,"expired","Temporary inputs unavailable")
            return
        if (folder/f"out-{job['done']}.json").is_file():
            job["done"] += 1
            db.execute("UPDATE queue SET done=? WHERE id=?",(job["done"],uid))
            if job["done"] == job["total"]:
                _update(db,uid,"completed")
                (folder/"request.json").unlink(missing_ok=True)
                return
            status, reason = "queued",""
        if job["status"]=="pausing":
            status,reason = "paused","Paused by user"
        if status=="finished":
            status,reason="failed","Missing output"
        if status in ("paused","failed","queued"):
            _sync_training(job,status,reason)
        _update(db,uid,status,reason)


def drain():
    import workloads
    with store.lock("dispatcher",False) as leader:
        if leader is None:
            return
        first = True
        while True:
            with database(True) as db:
                if first:
                    _recover(db)
                    first = False
                row = db.execute("SELECT * FROM queue WHERE status='queued' ORDER BY priority DESC,updated,id LIMIT 1").fetchone()
                if not row:
                    fcntl.flock(leader,fcntl.LOCK_UN)
                    return
                job = dict(row)
                uid = job["id"]
                _update(db,uid,"running")
                db.execute("UPDATE queue SET attempts=attempts+1 WHERE id=?",(uid,))
            try:
                if job["kind"] not in ("index","project-index") and workloads.busy_devices():
                    workloads.request_api_yield()
                    status,reason="queued","Waiting for a free device"
                else:
                    status,reason=_run(job,leader)
            except (ValueError, OSError, sp.SubprocessError):
                status,reason="failed","Worker unavailable"
            _commit(uid,status,reason)
            if status=="queued":
                time.sleep(2 if "Yielded" in reason else 1)


def dispatch(req,notify=lambda _:None):
    action = req.get("action","list")
    result = {}
    if action=="enqueue":
        result["id"] = enqueue(req.get("kind"),req)
        result["message"] = "Queued"
    elif action=="play":
        import recordings
        with database() as db:
            job=_item(db,req.get("id"))
        if job["kind"]!="recording":
            raise ValueError("Select a recording")
        return recordings.play(payload_dir(job),store.number(req.get("index"),0,job["done"]-1))
    elif action=="detail":
        return dict(job=details(req.get("id")))
    elif action=="recover":
        recover()
        launch()
    elif action in ("pause","cancel","priority","resume","forget"):
        control(req.get("id"),action,req.get("priority",1))
    elif action!="list":
        raise ValueError("Unknown queue action")
    return dict(result,jobs=listing())


if __name__=="__main__":
    os.umask(0o077)
    if sys.argv[1:] == ["drain"]:
        os.nice(8)
        drain()
    elif sys.argv[1:2] == ["unit"] and len(sys.argv)==3:
        unit(store.ident(sys.argv[2]))
    else:
        raise SystemExit("Use desk.py work-queue")
