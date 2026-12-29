"""Local estimates anchored to matching benchmarks. No online scoring service."""
import math
import re
from statistics import median

import catalog
import inventory
import recommend
import routing
import telemetry
import vitals

def reference(hw,native):
    profile=dict(hw,native=native,sensors={"cpu":telemetry.cpu_name()})
    import maintenance
    profile["coolMode"]=maintenance.settings()["coolMode"]
    vitals.configure(profile)
    targets=[hw["target"]] if hw["target"]!="Auto" else ["GPU","CPU"]
    records=routing.history()
    references=[]
    for device in targets:
        if not native.get(device.lower()):continue
        machine=routing.hardware_key(profile,device)
        seen=set()
        for r in reversed(records):
            size=r.get("size")
            if (r["device"]==device and r["machine"]==machine and r["signature"] not in seen
                and isinstance(size,int) and 0<size<=inventory.MAX_BLOB and r["tps"]>0):
                references.append(r)
                seen.add(r["signature"])
    return references

def estimate(size,refs):
    if not size:return None
    # Decode speed for nearby dense GGUF sizes is often limited by weight bandwidth.
    candidates={}
    for r in refs:
        ratio=r["size"]/size
        if .5<=ratio<=2 and not re.search(r"\bmoe\b|\d+x\d+b",r["title"],re.I):
            candidates.setdefault(r["device"],[]).append((abs(math.log(ratio)),ratio*r["tps"]))
    if not candidates:return None
    def speed(rows):return median(v for _,v in sorted(rows)[:5])
    device=max(candidates,key=lambda d:speed(candidates[d]))
    return dict(device=device,tps=round(speed(candidates[device]),1),samples=min(len(candidates[device]),5))

def context(row,q,hw):
    ctx=min(row.get("ctx",4096) or 4096,32768)
    kv=row.get("kv",0) or 0
    free=max(0,hw["free"]-min(hw["total"]//5,4*catalog.GIB))
    if not hw["unified"] and hw.get("target")!="CPU":
        free+=int((hw.get("gpuFree") or 0)*.8)
    room=free-int((q["size"]-q.get("lazy",0))*1.12)-catalog.GIB
    if kv<=0:return min(ctx,4096) if room>0 else 0
    return next((n for n in (32768,16384,8192,4096,2048,1024,512)
        if n<=ctx and room>=kv*n/ctx),0)

def annotate(data,hw,refs):
    if not data.get("rows"):return data
    for row in data["rows"]:
        if row["group"] not in (0,1):continue
        qs=row["quants"]
        for q in qs:
            q["contextHint"]=context(row,q,hw)
            if not re.search(r"\bmoe\b|\d+x\d+b",row["repo"],re.I):
                q["speedHint"]=estimate(q["size"],refs)
        eligible=[(i,q) for i,q in enumerate(qs) if not q["blocked"] and recommend.quality(row,q)[0]>0]
        if not eligible:continue
        def score(entry):
            _,q=entry
            return (-q["rank"],q["host"]<=.85*hw["free"],q["contextHint"]>=4096,
                    int("Q4_K_M" in q["label"].upper()),recommend.quality(row,q)[0],-q["size"])
        index,best=max(eligible,key=score)
        row["recommended"]=index
        for q in qs:
            options=[(i,v) for i,v in eligible if v["size"]<=q["size"]*.9 and v["rank"]<=q["rank"]]
            if options:q["smaller"]=max(options,key=score)[0]
        row["advice"]=best["label"]+" · "+("fits with headroom" if best["host"]<=hw["free"]*.85 and not best["rank"] else "best available memory fit")
    return data

def alternatives(models,routes,picks):
    result={}
    for device,goals in picks.items():
        result[device]={}
        for goal,pick in goals.items():
            if not pick:continue
            first=models[pick["key"]]
            if first.kind not in routing.TEXT:continue
            choices=[]
            for key,m in models.items():
                if m.size>first.size*.8 or not routing.match_goal(m,goal) or m.kind not in routing.TEXT:continue
                for route in routes[key]:
                    if route["blocked"] or device not in ("Auto",route["device"]):continue
                    speed=(route["measured"] or {}).get("tps")
                    if goal=="fastest" and not speed:continue
                    choices.append((m.kind==first.kind,speed or 0,-m.size,key,route["device"]))
            if choices:
                *_,key,target=max(choices)
                result[device][goal]=dict(key=key,device=target,saved=first.size-models[key].size)
    return result

KV_SCALE={"f16":1.0,"q8_0":0.55,"q4_0":0.35}
FAMILIES=("qwen2.5","qwen3","llama","gemma","granite","mistral","deepseek","smol","phi","nemotron")

def effective_context(model,device,hw):
    desired=hw.get("context",4096)
    if desired not in (4096,8192,16384,32768):desired=4096
    kv_mode=hw.get("kvCache","f16")
    scale=KV_SCALE.get(kv_mode,1.0)
    free=max(0,hw.get("sensors",{}).get("available",0)-min(hw.get("total",0)//5,4*catalog.GIB))
    if not hw.get("unified") and device=="GPU" and hw.get("native",{}).get("free") is not None:
        free=min(free,int(hw["native"]["free"]*.9)) if hw["native"]["free"] else free
    size=model.resident(hw.get("native",{})) if hasattr(model,"resident") else getattr(model,"size",0)
    base_weights=int(size*1.12)+catalog.GIB
    per_4k=max(int(.5*catalog.GIB),int(size*.14))
    for tier in (32768,16384,8192,4096):
        if tier>desired:continue
        needed=base_weights+int(per_4k*(tier/4096)*scale)
        if needed<=free:return tier
    return 4096

def _family(title):
    low=str(title or "").lower()
    for name in FAMILIES:
        if name in low:return name
    return ""

def draft_candidate(model,models):
    fam=_family(model.title)
    if not fam or model.kind!="text" or model.fmt!="GGUF":return None
    matches=[m for m in models.values() if m.key!=model.key and m.complete and m.kind=="text"
             and m.fmt=="GGUF" and m.size<=model.size*.4 and _family(m.title)==fam]
    return min(matches,key=lambda m:m.size) if matches else None

def regressions(records,hw):
    stack=hw.get("stack","")
    if not stack:return []
    grouped={}
    for r in records:
        key=(r.get("signature"),r.get("device"),r.get("mode",""))
        grouped.setdefault(key,[]).append(r)
    alerts=[]
    for (sig,device,mode),rows in grouped.items():
        current=[r for r in rows if r.get("setup")==stack]
        previous=[r for r in rows if r.get("setup") and r.get("setup")!=stack]
        if not current or not previous:continue
        cur=current[-1]
        prev=previous[-1]
        prev_tps=prev.get("tps") or 0
        cur_tps=cur.get("tps") or 0
        drop=round((1-cur_tps/prev_tps)*100,1) if prev_tps>0 and cur_tps>0 else 0.0
        q_drop=(prev.get("correct") or 0)-(cur.get("correct") or 0)
        if (prev_tps>0 and cur_tps<prev_tps*.85) or q_drop>0:
            alerts.append(dict(key=cur.get("key",""),title=cur.get("title",""),device=device,
                previousTps=round(prev_tps,2),currentTps=round(cur_tps,2),dropPercent=max(0.0,drop),
                qualityDrop=max(0,q_drop),previousRuntime=prev.get("runtime",""),currentRuntime=cur.get("runtime","")))
    return alerts
