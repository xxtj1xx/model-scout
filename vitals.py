"""Passive local hardware measurements and admission policy for Scout jobs."""
import os
import platform
import time
from pathlib import Path

import catalog
import inventory
import telemetry

MODES={"Eco":(78,2,8),"Balanced":(85,4,4),"Performance":(90,6,2)}
CONTEXTS=(4096,8192,16384,32768)
KV_CACHES=("f16","q8_0","q4_0")
def preferences():
    data=inventory.small_json(catalog.state_dir()/"tuning.json",{})
    ctx=data.get("context",4096)
    kv=data.get("kvCache","f16")
    port=data.get("apiPort",43114)
    return dict(performance=data.get("performance") is True,learn=data.get("learn") is True,
                keepSensors=data.get("keepSensors") is True,bar=data.get("bar",True) is True,
                context=ctx if type(ctx) is int and ctx in CONTEXTS else 4096,
                kvCache=kv if kv in KV_CACHES else "f16",
                speculative=data.get("speculative") is True,
                apiPort=port if type(port) is int and (port==0 or 1024<=port<=65535) else 43114,
                memoryEnabled=data.get("memoryEnabled") is True,
                smartRouting=data.get("smartRouting") is True,
                observability=data.get("observability") is True)

def change(name,value):
    import maintenance,personal
    if name=="mode":
        if value not in MODES:raise ValueError("Unknown performance mode")
        maintenance.preference("coolMode","on" if value=="Eco" else "off")
        name,value="performance","on" if value=="Performance" else "off"
    if name=="context":
        try:parsed=int(value)
        except (TypeError,ValueError):raise ValueError("Choose a valid context size")
        if parsed not in CONTEXTS:raise ValueError("Choose a valid context size")
        with personal.edit("tuning") as d:d["context"]=parsed
        return "Scout settings updated"
    if name=="kvCache":
        if value not in KV_CACHES:raise ValueError("Choose a valid KV cache format")
        with personal.edit("tuning") as d:d["kvCache"]=value
        return "Scout settings updated"
    if name=="apiPort":
        try:parsed=int(value)
        except (TypeError,ValueError):raise ValueError("Choose a valid local API port")
        if parsed!=0 and not 1024<=parsed<=65535:raise ValueError("Choose port 0 or 1024–65535")
        with personal.edit("tuning") as d:d["apiPort"]=parsed
        return "Scout settings updated"
    if name not in ("performance","learn","keepSensors","bar","speculative","memoryEnabled","smartRouting","observability") or value not in ("on","off"):
        raise ValueError("Unknown tuning option")
    with personal.edit("tuning") as d:
        d[name]=value=="on"
    if name=="observability" and value=="off":
        (catalog.state_dir()/"metrics.json").unlink(missing_ok=True)
    if name=="keepSensors" and value=="off":
        with personal.edit("trend") as d: d.clear()
    if name=="learn" and value=="off":
        with personal.edit("usage") as d: d.clear()
    return "Scout settings updated"

def mode(cool):
    return "Eco" if cool else "Performance" if preferences()["performance"] else "Balanced"

def hottest(info):
    return max(info.get(x) or 0 for x in ("cpuTemp","gpuTemp","npuTemp"))

def hardware_id(native):
    # Capture changing components in addition to the model and physical device.
    fields=[platform.release(), native.get("version",""),native.get("stamp","")]
    for name in ["libvulkan_intel.so","libze_intel_npu.so.1","libcuda.so.1","libvulkan_radeon.so","libamdhip64.so"]:
        path=Path("/usr/lib")/name
        try:fields.append((name,path.stat().st_mtime_ns))
        except OSError:pass
    return inventory.key_for(fields)

def configure(hw):
    import calibration
    prefs=preferences()
    try:
        hw["calibration"]=calibration.active()
    except (ValueError, KeyError, TypeError):
        hw["calibration"]={}
    selected=mode(hw.get("coolMode"))
    hw.update(mode=selected,limit=MODES[selected][0],threads=MODES[selected][1],system=platform.release(),
              stack=hardware_id(hw["native"]),context=prefs["context"],kvCache=prefs["kvCache"],
              speculative=prefs["speculative"])
    return hw

def cooldown(hw,notify,*,max_wait=90,margin=4):
    """Short pauses are interruptible. Never execute a new run after a timeout."""
    if "mode" not in hw:return
    pause=MODES[hw["mode"]][2]
    target=hw["limit"]-margin
    start=time.monotonic()
    while True:
        elapsed=time.monotonic()-start
        readings=telemetry.temperatures()
        temperature=hottest(readings)
        if elapsed>=pause and temperature<target:return
        if elapsed>=max_wait:raise ValueError("Still warm · try again after cooling")
        notify(f"Cooling · {temperature:.0f} °C · target below {target} °C" if temperature else "Pausing between runs")
        time.sleep(min(2,max_wait-elapsed))

def process_ticks():
    values={}
    for p in Path("/proc").glob("[0-9]*"):
        try:
            if p.stat().st_uid!=os.getuid():continue
            name,fields=(p/"stat").read_text(errors="replace").rsplit(")",1)
            fields=fields.split()
            values[(p.name,fields[19])]=(name.split("(",1)[1][:28],int(fields[11])+int(fields[12]))
        except (OSError,ValueError,IndexError):continue
    return values

def load_between(before,after,seconds):
    ticks=os.sysconf("SC_CLK_TCK")*max(.001,seconds)
    current={}
    for k,(name,n) in after.items():
        if k not in before:continue
        used=n-before[k][1]
        if used>0:current[name]=current.get(name,0)+used
    return [dict(name=inventory.label(k),percent=round(n*100/ticks,1))
            for k,n in sorted(current.items(),key=lambda t:-t[1])[:5]]

def trend():
    rows=inventory.small_json(catalog.state_dir()/"trend.json",{}).get("rows",[])
    if not isinstance(rows,list):return []
    return [r for r in rows[-720:] if isinstance(r,dict) and all(isinstance(r.get(k),(type(None),float,int))
           for k in ("cpuTemp","gpuTemp","npuTemp","watts","cpuLoad")) and isinstance(r.get("at"),(int,float))]

def point(info):
    return {k:info.get(k) for k in ("at","cpuTemp","gpuTemp","npuTemp","watts","cpuLoad")}

def live(processes=False):
    import personal
    if processes:
        start=time.monotonic()
        before=process_ticks()
    data=telemetry.sample(.45 if processes else .18)
    if processes:data["consumers"]=load_between(before,process_ticks(),time.monotonic()-start)
    data["at"]=int(time.time())
    if preferences()["keepSensors"]:
        with personal.edit("trend") as d:
            rows=trend()
            if preferences()["keepSensors"] and (not rows or data["at"]-rows[-1]["at"]>=10):
                d["rows"]=(rows+[point(data)])[-720:]
    return data

def note_use(model,goal):
    import personal
    if not preferences()["learn"] or goal not in personal.TASKS or not model.verified:return
    with personal.edit("usage") as d:
        if not preferences()["learn"]:return
        entries=d.get("entries",[])
        if not isinstance(entries,list):entries=[]
        d["entries"]=(entries+[[goal,model.key,model.signature]])[-250:]

def usage(models):
    if not preferences()["learn"]:return {}
    saved=inventory.small_json(catalog.state_dir()/"usage.json",{}).get("entries",[])
    if not isinstance(saved,list):return {}
    result={}
    signatures={k:m.signature for k,m in models.items() if m.complete and m.verified}
    for row in saved[-250:]:
        if not isinstance(row,list) or len(row)!=3 or not all(isinstance(x,str) for x in row):continue
        goal,key,signature=row
        if signatures.get(key)!=signature:continue
        counts=result.setdefault(goal,{})
        counts[key]=counts.get(key,0)+1
    return result
