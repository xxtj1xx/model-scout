"""Small, repeatable answer checks. Model output is never executed or saved."""
from pathlib import Path
import json
import math
import re
import statistics
import struct
import subprocess
import tempfile
import time
import zlib

import catalog
import inference
import inventory
import personal
import routing
import telemetry
import vitals
import workloads

VERSION=2
FINAL=" You may explain briefly. End with one line in the form Answer: followed by only the answer."
TOKENS=256
SUITES={
"coding":[
    ("What list does this Python code print? print([1,2,3,4][::-2])", "[4,2]"),
    ("What is the result of 7 // 2 + 2 ** 3 in Python?", "11"),
    ("Name Python's built-in function that returns index and value pairs from an iterable.","enumerate"),
    ("Write one Python assignment setting squares to a list comprehension of the squares of the integers 0 through 4. No prose.", "squares")],
"reasoning":[
    ("A train travels 90 km in 1.5 hours. What is its average speed in km/h?","60"),
    ("Ada is older than Bea. Cy is younger than Bea. Who is the youngest?","Cy"),
    ("If every amber tile is round and no round tile is blue, can any amber tile be blue? Answer yes or no.","no"),
    ("There are 5 pairs of socks. How many individual socks remain after 3 socks are lost?","7")],
"writing":[
    ("Write one sentence of exactly six English words about rain. Include the word rain.","six"),
    ("Write a two-line poem about the sea. Start the first line with Tide and the second with Foam.","two"),
    ("Write a three-item packing list. Use one item per line with a hyphen at the start of each line.","list"),
    ("Rewrite 'The meeting was moved to Friday' in active voice. Begin with We and end with Friday.","active")],
"vision":[
    ("Name only the color of the left half of this picture.","red"),
    ("Name only the color of the right half of this picture.","blue"),
    ("Are the color regions separated by a horizontal or vertical line? Answer with one word.","vertical"),
    ("How many main colors are shown? Give one digit.","2")],
}

def test_image(path):
    """A deterministic two-color PNG test pattern without text or metadata."""
    def chunk(tag,data):
        return struct.pack(">I",len(data))+tag+data+struct.pack(">I",zlib.crc32(tag+data))
    line=b"\x00"+b"\xff\x00\x00"*128+b"\x00\x00\xff"*128
    path.write_bytes(b"\x89PNG\r\n\x1a\n"+chunk(b"IHDR",struct.pack(">IIBBBBB",256,256,8,2,0,0,0))+
                     chunk(b"IDAT",zlib.compress(line*256))+chunk(b"IEND",b""))

SUITE_SLUG = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")

def _suites_dir():
    d=catalog.state_dir()/"suites"
    if d.is_symlink():raise ValueError("Unexpected suites directory")
    return d

def custom_suites():
    out={}
    root=_suites_dir()
    if not root.is_dir():return out
    for p in sorted(root.glob("*.json"))[:20]:
        if not SUITE_SLUG.fullmatch(p.stem) or p.stem in SUITES or p.is_symlink():continue
        data=inventory.small_json(p,{},256*1024)
        qs=data.get("questions") if isinstance(data,dict) else None
        if not isinstance(qs,list) or not 2<=len(qs)<=12:continue
        valid=[]
        for q in qs:
            if (isinstance(q,dict) and isinstance(q.get("prompt"),str) and q["prompt"].strip()
                and isinstance(q.get("expected"),str) and q.get("check","exact") in ("exact","contains","regex","json")):
                valid.append(q)
        if len(valid)==len(qs):
            out[p.stem]=dict(name=str(data.get("name",p.stem))[:60],questions=valid)
    return out

def all_suites():
    merged={k:v for k,v in SUITES.items()}
    for slug,info in custom_suites().items():
        merged[slug]=[(q["prompt"],q) for q in info["questions"]]
    return merged

def question(suite,item):
    """Short answers may show their work. Format tasks are graded on the whole reply."""
    if isinstance(item[1],dict):
        return item[0]
    return item[0]+(FINAL if suite in ("reasoning","coding") and item[1]!="squares" else "")

def final(text):
    """The value after the last Answer: marker, or the whole reply when there is none."""
    found=re.split(r"answer\W*?:",text,flags=re.I)[1:]
    value=found[-1] if found else text
    lines=[s for s in value.splitlines() if s.strip(" *$\x60")]
    if found:value=lines[0] if lines else ""
    value="".join(re.sub(r"[*$\x60]","",value).split()).strip(".!").lower()
    return re.sub(r"(?<=\d)(km/h|kmh|socks?)$","",value.removesuffix("()"))

def check(text,expected):
    text=re.sub(r"^\s*\x60{3}\w*\n(.*?)\n?\x60{3}\s*$",r"\1",text,flags=re.S).strip()
    if isinstance(expected,dict):
        mode=expected.get("check","exact")
        want=str(expected.get("expected",""))
        if mode=="contains":return want.casefold() in text.casefold()
        if mode=="regex":
            try:return re.search(want,text,re.I) is not None
            except re.error:return False
        if mode=="json":
            try:
                parsed=json.loads(text)
                return isinstance(parsed,(dict,list)) and (not want or want in json.dumps(parsed))
            except ValueError:return False
        return final(text)==want.strip().lower()
    lines=[s.strip() for s in text.splitlines() if s.strip()]
    words=re.findall(r"[A-Za-z]+(?:'[A-Za-z]+)?",text.lower())
    if expected=="six":return len(words)==6 and "rain" in words and len(re.findall(r"[.!?]",text))<=1
    if expected=="two":return len(lines)==2 and lines[0].lower().startswith("tide ") and lines[1].lower().startswith("foam ")
    if expected=="list":return len(lines)==3 and all(s.startswith("- ") for s in lines)
    if expected=="active":return words[:1]==["we"] and "moved" in words and "meeting" in words and words[-1:]==["friday"]
    if expected=="squares":
        return re.fullmatch(r"squares\s*=\s*\[\s*(\w+)\s*\*\s*(?:\*\s*2|\1)\s+for\s+\1\s+in\s+range\(\s*(?:0\s*,\s*)?5\s*\)\s*\]",text) is not None
    return final(text)==expected.lower()

def run_one(model,device,hw,suite,notify):
    if not model.verified:inventory.verify(model)
    questions=all_suites()[suite]
    prompts=[(question(suite,item),TOKENS) for item in questions]
    with tempfile.TemporaryDirectory(prefix="scout-arena-") as folder:
        picture=""
        if suite=="vision":
            pattern=Path(folder)/"pattern.png"
            test_image(pattern)
            picture=inference.image_input(pattern)
        start=telemetry.power()
        answers,loading,rss=(inference.npu(model,prompts) if device=="NPU" else
            inference.llama(model,hw,device,prompts,picture))
        end=telemetry.power()
    if len(answers)!=len(questions):raise ValueError("Incomplete test responses")
    correct=[bool(check(a["text"],q[1])) for a,q in zip(answers,questions)]
    speeds=[a["tps"] for a in answers if a.get("tps") and math.isfinite(a["tps"]) and a["tps"]>0]
    speed=round(statistics.median(speeds),2) if speeds else None
    watts=None
    if start["unplugged"] and end["unplugged"] and start.get("watts") and end.get("watts"):
        watts=round((start["watts"]+end["watts"])/2,2)
    return dict(at=time.time(),version=VERSION,key=model.key,signature=model.signature,title=model.title,quant=model.quant,
        device=device,suite=suite,machine=routing.hardware_key(hw,device),setup=hw.get("stack",""),
        runtime=hw["native"].get("version","") if device!="NPU" else "OpenVINO",
        mode=hw.get("mode","Balanced"),system=hw.get("system",""),load=loading,rss=rss,
        gpuBuffers=answers[0].get("gpuBuffers"),quality=round(100*sum(correct)/len(correct)),checks=correct,
        tps=speed,watts=watts,efficiency=round(speed/watts,3) if watts and speed else None,
        temp=telemetry.temperatures()["cpuTemp"])

def history():
    data=inventory.small_json(catalog.state_dir()/"arena.json",{})
    rows=data.get("rows")
    if not isinstance(rows,list):return []
    return [row for row in rows[-240:] if isinstance(row,dict) and row.get("version")==VERSION and
            isinstance(row.get("suite"),str) and SUITE_SLUG.fullmatch(row["suite"]) and row.get("device") in routing.DEVICES[1:]
            and all(isinstance(row.get(k),str) for k in ("key","signature","title","machine","mode","system","runtime"))
            and all(isinstance(row.get(k),(int,float)) and 0<=row[k]<10**16 for k in ("quality","at","rss"))
            and all(row.get(k) is None or isinstance(row[k],(int,float)) and 0<=row[k]<10**16 for k in ("tps","efficiency","gpuBuffers","watts"))]

def leaderboard(rows,suite):
    latest={}
    for r in rows:
        if r["suite"]==suite:
            latest[(r["signature"],r["device"],r["machine"])]=r
    result=[dict(v) for v in latest.values()]
    for r in result:r["memory"]=max(r["rss"],r.get("gpuBuffers") or 0)
    for metric,descending in [("tps",True),("efficiency",True),("memory",False)]:
        known=[r[metric] for r in result if r.get(metric)]
        for r in result:
            v=r.get(metric)
            r[metric+"Score"]=round(100*(v/max(known) if descending else min(known)/v)) if v and known else None
    # A missing measure is excluded for everyone in this comparison.
    weights={"quality":50,"tpsScore":25,"memoryScore":15,"efficiencyScore":10}
    active=[k for k in weights if all(r[k] is not None for r in result)]
    for r in result:r["score"]=round(sum(r[k]*weights[k] for k in active)/sum(weights[k] for k in active),1)
    return sorted(result,key=lambda r:(r["score"],r["at"]),reverse=True)

def report(suite,errors=None):
    rows=history()
    suites=all_suites()
    custom=custom_suites()
    active_suite=suite if suite in suites else "reasoning"
    return dict(leaders=leaderboard(rows,active_suite),history=[r for r in reversed(rows) if r["suite"]==active_suite],
                errors=errors or [],questions=[question(active_suite,item) for item in suites[active_suite]],
                suites=list(suites),customSuites=[dict(id=k,name=v["name"],count=len(v["questions"])) for k,v in custom.items()])

def dispatch(req,notify):
    action=req.get("action")
    if action=="save-suite":
        slug=str(req.get("id","")).strip().lower()
        if not SUITE_SLUG.fullmatch(slug) or slug in SUITES:
            raise ValueError("Choose a lowercase suite ID (letters, digits, hyphens)")
        name=str(req.get("name",slug)).strip()[:60]
        qs=req.get("questions")
        if not isinstance(qs,list) or not 2<=len(qs)<=12:
            raise ValueError("Provide 2–12 suite questions")
        clean_qs=[]
        for q in qs:
            if not isinstance(q,dict) or not isinstance(q.get("prompt"),str) or not q["prompt"].strip() or len(q["prompt"])>1000:
                raise ValueError("Each question needs a prompt up to 1,000 characters")
            mode=q.get("check","exact")
            if mode not in ("exact","contains","regex","json"):
                raise ValueError("Invalid check mode")
            expected=str(q.get("expected",""))
            if len(expected)>300:raise ValueError("Expected value too long")
            if mode=="regex":
                try:re.compile(expected)
                except re.error:raise ValueError("Invalid regex check pattern")
            clean_qs.append(dict(prompt=q["prompt"].strip(),expected=expected,check=mode))
        root=_suites_dir()
        root.mkdir(mode=0o700,parents=True,exist_ok=True)
        existing=custom_suites()
        if slug not in existing and len(existing)>=20:
            raise ValueError("Delete a custom suite before adding another")
        catalog.save(root/(slug+".json"),dict(name=name,questions=clean_qs))
        return report(slug)
    if action=="delete-suite":
        slug=str(req.get("id","")).strip().lower()
        if not SUITE_SLUG.fullmatch(slug) or slug in SUITES:
            raise ValueError("Cannot delete a built-in suite")
        target=_suites_dir()/(slug+".json")
        if target.is_symlink():raise ValueError("Unexpected suite path")
        target.unlink(missing_ok=True)
        return report("reasoning")
    suite=req.get("suite","reasoning")
    suites=all_suites()
    if suite not in suites:raise ValueError("Choose an Arena task")
    if action=="report":return report(suite)
    if action=="reset":
        with personal.edit("arena") as data:data["rows"]=[r for r in history() if r["suite"]!=suite]
        return report(suite)
    picks=req.get("picks")
    if action!="run" or not isinstance(picks,list) or not 1<=len(picks)<=4:
        raise ValueError("Choose one to four contenders")
    if any(not isinstance(p,dict) or not isinstance(p.get("key"),str) or not p["key"] or p.get("device") not in routing.DEVICES[1:] for p in picks):
        raise ValueError("Choose a model and device for each slot")
    if len(set((p["key"],p["device"]) for p in picks))!=len(picks):raise ValueError("Choose distinct model and device pairs")
    errors=[]
    hw=None
    goal="vision" if suite=="vision" else "balanced" if suite=="writing" else (suite if suite in routing.GOALS else "balanced")
    for i,pick in enumerate(picks):
        try:
            if hw is not None:vitals.cooldown(hw,notify)
            models=inventory.discover()
            hw=telemetry.overview()
            with workloads.reserve(models,hw,goal,pick["device"],pick["key"]) as (model,device,_):
                if model.kind not in routing.TEXT:raise ValueError("Choose a text or vision model")
                notify(f"{i+1}/{len(picks)} · {model.title} · {device}")
                row=run_one(model,device,hw,suite,notify)
                with personal.edit("arena") as data:data["rows"]=(history()+[row])[-240:]
        except (ValueError,OSError,subprocess.SubprocessError) as exc:
            errors.append(f"Slot {i+1} · "+(str(exc)[:160] if isinstance(exc,ValueError) else "Runtime unavailable"))
            if "cool" in str(exc).lower() or "warm" in str(exc).lower():break
    return report(suite,errors)
