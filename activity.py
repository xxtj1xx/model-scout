"""Small read-only summaries for the Home panel. No model or audio starts."""
from pathlib import Path
import sqlite3

import catalog
import volumes
import workloads


def drives():
    root=catalog.state_dir()/"volumes"
    present=missing=0
    if root.is_dir() and not root.is_symlink():
        for entry in root.glob("*.json"):
            try:
                if volumes.location(entry.stem,strict=True).is_dir():
                    present+=1
                else:
                    missing+=1
            except (ValueError,OSError):
                missing+=1
    # Report this integration only when the user's Glimmer SSD link exists.
    ssd=Path.home()/"Work/glimmer-laptop/ssd"
    glimmer=ssd.is_dir() if ssd.is_symlink() else None
    return dict(connected=present,missing=missing,glimmer=glimmer)


def _read(query, params=()):
    path=catalog.state_dir()/"work/queue.sqlite"
    if path.is_symlink() or not path.is_file():
        return []
    try:
        db=sqlite3.connect(path.as_uri()+"?mode=ro",uri=True,timeout=.05)
        try:
            return db.execute(query,params).fetchall()
        finally:
            db.close()
    except sqlite3.Error:
        return None


def queue():
    rows=_read("SELECT status,count(*),max(reason) FROM queue GROUP BY status")
    if rows is None:
        return None
    counts={status:count for status,count,_ in rows}
    # Only display the queue's own messages. A model error can contain private input.
    notices={"Battery below threshold","Thermal ceiling reached","Waiting for a free device",
             "Yielded to interactive inference","Worker stopped · resume to continue"}
    reason=next((message for state,_,message in rows
                 if state in ("paused","queued","interrupted") and message in notices),"")
    return dict(queued=counts.get("queued",0),running=sum(counts.get(s,0) for s in ("running","pausing","cancelling")),
                paused=sum(counts.get(s,0) for s in ("paused","failed","interrupted")),reason=reason)


def draft_jobs():
    return dict(_read("SELECT id,status FROM queue WHERE kind='review-draft'") or [])


def snapshot():
    try:
        active=[dict(device=device,key=rec.get("model",""),profile=rec.get("profile",""),
                     background=bool(rec.get("background"))) for device,rec in workloads.busy_devices().items()]
    except (ValueError,OSError):
        active=None
    return dict(active=active,queue=queue(),drives=drives())
