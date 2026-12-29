"""Small bar snapshot. Uses sysfs and open locks, without querying inference runtimes."""
import fcntl
import json
import os
from pathlib import Path

root=Path(__file__).resolve().parent
cache=root/"data/__pycache__"
state=Path(os.environ.get("XDG_STATE_HOME") or Path.home()/".local/state")/"model-scout"
if root!=Path.home()/".config/omarchy/plugins/io.github.xxtj1xx.model-scout":state=cache

def read(file):
    try:
        with file.open("r") as f:return f.read(8192).strip()
    except (OSError,UnicodeError):return ""

def locked(file):
    try:
        with file.open("r") as f:
            fcntl.flock(f,fcntl.LOCK_SH|fcntl.LOCK_NB)
    except BlockingIOError:return True
    except OSError:pass
    return False

def main():
    try:show=json.loads(read(state/"tuning.json") or "{}").get("bar",True)
    except (ValueError,AttributeError):show=True
    values=[]
    devices=[]
    if show:
        for zone in Path("/sys/class/thermal").glob("thermal_zone*"):
            if read(zone/"type").lower() in ("x86_pkg_temp","tcpu","cpu-thermal","cpu_thermal","cpu"):
                n=read(zone/"temp")
                if n.isdigit() and 0<int(n)<130000:values.append(int(n))
        if not values:
            for chip in Path("/sys/class/hwmon").glob("hwmon*"):
                if read(chip/"name") in ("coretemp","k10temp","zenpower"):
                    n=read(chip/"temp1_input")
                    if n.isdigit() and int(n)<130000:values.append(int(n))
        for d in ("CPU","GPU","NPU"):
            if locked(cache/("inference-"+d+".lock")):devices.append(d)
        if locked(state/"api/service.lock"):devices.append("API")
        if locked(state/"transfers/worker"):devices.append("↓")
        if next(cache.glob("*.container"),None):
            try:
                import subprocess
                ids=subprocess.check_output(["podman","ps","--filter","label=io.github.xxtj1xx.model-scout","-q"],timeout=3,stderr=subprocess.DEVNULL)
                if ids.strip():devices.append(str(len(ids.splitlines()))+" live")
            except (OSError,subprocess.SubprocessError):pass
    pins=[]
    if show:
        try:
            pdata=json.loads(read(state/"pipelines.json") or "{}")
            builtin_pins=pdata.get("builtinPins",{}) if isinstance(pdata,dict) else {}
            if builtin_pins.get("builtin-polish",True):
                pins.append(dict(id="builtin-polish",title="Polish & Action Items"))
            for bid,btitle in (("builtin-review","Bug & Edge-Case Audit"),("builtin-notes","Structured Study Notes")):
                if builtin_pins.get(bid):pins.append(dict(id=bid,title=btitle))
            for p in (pdata.get("pipelines",[]) if isinstance(pdata,dict) else []):
                if isinstance(p,dict) and p.get("showInBar") and isinstance(p.get("id"),str) and isinstance(p.get("title"),str):
                    pins.append(dict(id=p["id"],title=p["title"][:32]))
        except (ValueError,AttributeError,TypeError):pass
    print(json.dumps(dict(devices=devices,temp=round(max(values)/1000) if values else 0,enabled=bool(show),pins=pins[:4])))
if __name__=="__main__":main()
