"""Local paired trials. Model answers are parsed as data, never executed."""
import json
import time

import calibration
import direct_cpu
import inference
import inventory
import patch_lab
import task_replay
import telemetry
import vitals
import work_store as store
import workloads

CASES = (
    ("Boundary", "A loop must visit 0 through n inclusive. Return the missing expression in range(?) as key stop.", {"stop":"n+1"}),
    ("Migration", 'Migrate {"dark":false,"zoom":0} to keys darkMode and scale. Preserve both values.', {"darkMode":False,"scale":0}),
    ("References", "api.py defines old(). ui.py imports old from api. docs.txt quotes historical names. Return sorted Python filenames needing changes when renaming old as key files.", {"files":["api.py","ui.py"]}),
    ("Recall", "Return the value for k37 under key value. "+" ".join(f"k{i}={i*13%97}" for i in range(80)), {"value":37*13%97}),
    ("Tool arguments", "Encode a call to read_file as keys name and arguments. The arguments are path src/main.py and integer line 17.", {"name":"read_file","arguments":{"path":"src/main.py","line":17}}),
)
VERSION=inventory.key_for(CASES)


def correct(text,expected):
    try:
        answer=json.loads(text)
        if isinstance(answer,dict) and isinstance(answer.get("stop"),str):
            answer["stop"]=answer["stop"].replace(" ","")
        return json.dumps(answer,sort_keys=True)==json.dumps(expected,sort_keys=True)
    except (ValueError,TypeError,RecursionError):
        return False


def signature(model,device,hw,engine="standard"):
    if engine=="direct":
        return inventory.key_for([VERSION,model.signature,hw["sensors"]["cpu"],direct_cpu.profile(hw),hw.get("mode")])
    hw=calibration.apply(model,device,hw)
    return inventory.key_for([VERSION,calibration.identity(model,device,hw),
                              calibration.baseline(hw,device),hw.get("gpuLayers"),hw.get("mode"),hw.get("coolMode")])


def _check(index,answer,replay=None):
    if replay:
        matches, label=task_replay.grade(replay,answer["text"])
        return dict(name=label,passed=matches,seconds=answer.get("seconds"),load=answer.get("load"))
    name,_,expected=CASES[index]
    return dict(name=name,passed=correct(answer["text"],expected),seconds=answer.get("seconds"),
                load=answer.get("load"))


def measure(key,device,notify,engine="standard",partial=None,checkpoint=lambda _:None,replay=None):
    models=inventory.discover()
    model=models.get(key)
    if not model or not model.complete or model.kind not in ("text","vision","npu"):
        raise ValueError("Choose an available local chat model")
    hw=telemetry.overview()
    if engine=="direct":
        device="CPU"
    if workloads.busy_devices():
        raise ValueError("Wait for active Scout inference to finish")
    vitals.cooldown(hw,notify)
    with workloads.reserve(models,hw,"coding",device,key,preempt=False) as (chosen,actual,_):
        if chosen.key!=key:
            raise ValueError("Requested model unavailable")
        if not model.verified:
            inventory.verify(model)
        notify("Testing "+model.title+" · "+actual)
        if replay:
            prompts=[([dict(role="system",content=patch_lab.SYSTEM),
                       dict(role="user",content=replay["prompt"])],768)]
        else:
            prompts=[("Return only one JSON object. "+question,128) for _,question,_ in CASES]
        stamp=signature(model,actual,hw,engine)
        if partial and partial["signature"]!=stamp:
            raise ValueError("Profile changed · start a new comparison")
        row=dict(key=key,title=model.title,device=actual,signature=stamp,engine=engine,quant=model.quant,
                 checks=[],score=0,seconds=0,rss=0,load=None)
        if engine=="direct":
            if partial:
                row=partial
            row["config"]=direct_cpu.profile(hw)
            for i in range(len(row["checks"]),len(prompts)):
                if i:
                    vitals.cooldown(hw,notify)
                prompt,limit=prompts[i]
                label="Accepted fix" if replay else CASES[i][0]
                notify(f"{model.title} · {i+1}/{len(prompts)} · {label}")
                metrics={k:row[k] for k in ("rss","minAvailable","maxTemp") if k in row}
                if replay:
                    result=direct_cpu.generate(model,hw,replay["prompt"],limit,metrics=metrics,
                                               system=patch_lab.SYSTEM,schema=direct_cpu.edit_schema(),timeout=180)
                else:
                    result=direct_cpu.generate(model,hw,prompt,limit,metrics=metrics)
                row.update(metrics)
                case=_check(i,result,replay)
                row["checks"].append(case)
                row["score"]+=int(case["passed"])
                row["seconds"]=round(row["seconds"]+case["seconds"],2)
                if all(c["load"] is not None for c in row["checks"]):
                    row["load"]=round(sum(c["load"] for c in row["checks"]),2)
                checkpoint(row)
        else:
            row["config"]=calibration.baseline(calibration.apply(model,actual,hw),actual)
            start=time.monotonic()
            options={"response_format":dict(type="json_object")} if replay else {}
            answers,load,rss=(inference.npu(model,prompts) if actual=="NPU" else
                              inference.llama(model,dict(hw,speculative=False),actual,prompts,**options))
            if len(answers)!=len(prompts):
                raise ValueError("Incomplete model response")
            row.update(seconds=round(time.monotonic()-start,2),load=load,rss=rss)
            row["checks"]=[_check(i,ans,replay) for i,ans in enumerate(answers)]
            row["score"]=sum(c["passed"] for c in row["checks"])
        row["temperature"]=telemetry.temperatures().get("cpuTemp")
        return row


def verdict(rows,replay=None):
    if any(r.get("stale") for r in rows):
        return "Configuration changed or unavailable · run again"
    if len(rows)!=2 or any(len(r.get("checks",CASES))!=(1 if replay else len(CASES)) for r in rows):
        return "Incomplete · resume to finish both models"
    first,second=rows
    if replay:
        if first["score"]==second["score"]:
            return "Both reproduced the fix" if first["score"] else "Neither reproduced the exact fix"
        return max(rows,key=lambda row:row["score"])["title"]+" reproduced the accepted fix"
    if first["score"]==second["score"]:
        return "Tied on correctness · keep the current default"
    best=max(rows,key=lambda r:r["score"])
    return best["title"]+" passed more checks · verify on your own project"


def _saved():
    path=store.root()/"model-trials.json"
    return store.load(path)["runs"] if path.exists() else []


def _persist(runs):
    store.save(store.root()/"model-trials.json",dict(runs=runs[:20]))


def history():
    runs=_saved()
    if runs:
        models=inventory.discover()
        hw=telemetry.overview()
        for run in runs:
            for row in run["rows"]:
                model=models.get(row["key"])
                try:
                    row["stale"]=(not model or not model.complete or
                                  signature(model,row["device"],hw,row.get("engine","standard"))!=row["signature"])
                except (OSError,ValueError):
                    row["stale"]=True
            run["verdict"]=verdict(run["rows"],run.get("replay"))
    return runs


def dispatch(req,notify=lambda _:None):
    action=req.get("action","list")
    if action=="list":
        return dict(runs=history())
    if action=="preview":
        case=task_replay.preview(req.get("project"),req.get("id"))
        return dict(preview=patch_lab.SYSTEM+"\n\n"+case["prompt"],ref=case["ref"],check=case["check"])
    if action not in ("compare","resume","delete"):
        raise ValueError("Unknown comparison action")
    with store.lock("model-trials",blocking=False) as lock:
        if lock is None:
            raise ValueError("Comparison already running")
        runs=history()
        if action=="compare":
            keys=req.get("models")
            device=req.get("device","Auto")
            engine=req.get("engine","standard")
            if (not isinstance(keys,list) or len(keys)!=2 or
                    not all(isinstance(k,str) and 0<len(k)<=120 for k in keys)
                    or keys[0]==keys[1] or device not in ("Auto","CPU","GPU","NPU")):
                raise ValueError("Choose two different models and a local device")
            if engine not in ("direct","standard"):
                raise ValueError("Choose a supported comparison mode")
            run=dict(id=store.token(),created=time.time(),version=VERSION,models=keys,device=device,
                     engine=engine,rows=[],complete=False)
            if req.get("replay") is not None:
                run["replay"]=task_replay.resolve(req["replay"])["ref"]
            runs=[run]+runs[:19]
        else:
            key=store.ident(req.get("id"))
            run=next((r for r in runs if r.get("id")==key),None)
            if not run:
                raise ValueError("Choose a saved comparison")
            if action=="delete":
                runs.remove(run)
                _persist(runs)
                return dict(runs=runs)
            if run["complete"] or run["version"]!=VERSION or any(r.get("stale") for r in run["rows"]):
                raise ValueError("Start a new comparison for the current configuration")
            runs.remove(run)
            runs.insert(0,run)
        ref=run.get("replay")
        if ref and req.get("replay")!=ref:
            raise ValueError("Preview the same accepted fix before resuming")
        size=1 if ref else len(CASES)
        run.pop("reason",None)
        run["verdict"]=verdict(run["rows"],ref)
        _persist(runs)
        for i,key in enumerate(run["models"]):
            rows=run["rows"]
            partial=rows[i] if i<len(rows) else None
            if partial and len(partial["checks"])==size:
                continue
            def checkpoint(row):
                rows[i:i+1]=[row]
                _persist(runs)
            try:
                case=task_replay.resolve(ref) if ref else None
                row=measure(key,run["device"],notify,run["engine"],partial,checkpoint,case)
            except (ValueError,OSError) as exc:
                run["reason"]=str(exc)[:250] if isinstance(exc,ValueError) else "Local runtime unavailable"
                _persist(runs)
                return dict(runs=runs,message=run["reason"])
            previous=next((old for past in runs[1:] if past.get("complete",True) and past.get("replay")==ref
                           for old in past["rows"] if old["signature"]==row["signature"]),None)
            row["delta"]=row["score"]-previous["score"] if previous else None
            checkpoint(row)
        run["complete"]=True
        run["verdict"]=verdict(run["rows"],ref)
        _persist(runs)
        return dict(runs=runs)
