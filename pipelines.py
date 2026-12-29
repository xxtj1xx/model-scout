"""Declarative, code-execution-free local AI pipelines and bar quick-actions."""

import re
import json
import secrets

import catalog
import conversation
import inventory
import vitals

MAX_PIPELINES = 24
MAX_STEPS = 5
PIPE_ID = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")

BUILTINS = [
    dict(
        id="builtin-polish",
        title="Polish & Action Items",
        builtin=True,
        showInBar=True,
        steps=[
            dict(
                kind="prompt",
                persona="Editor",
                template="Rewrite the text clearly and concisely:\n\n{{input}}",
                device="Auto",
                collection="",
                maxTokens=512,
            ),
            dict(
                kind="prompt",
                persona="Assistant",
                template="Extract up to 3 concrete action items as bullets from:\n\n{{prev}}",
                device="Auto",
                collection="",
                maxTokens=256,
            ),
        ],
    ),
    dict(
        id="builtin-review",
        title="Bug & Edge-Case Audit",
        builtin=True,
        showInBar=False,
        steps=[
            dict(
                kind="prompt",
                persona="Developer",
                template="Identify likely bugs, security issues or edge cases in:\n\n{{input}}",
                device="Auto",
                collection="",
                maxTokens=768,
            ),
            dict(
                kind="prompt",
                persona="Developer",
                template="Provide the minimal fix and one focused test case for:\n\n{{prev}}",
                device="Auto",
                collection="",
                maxTokens=512,
            ),
        ],
    ),
    dict(
        id="builtin-notes",
        title="Structured Study Notes",
        builtin=True,
        showInBar=False,
        steps=[
            dict(
                kind="prompt",
                persona="Assistant",
                template="Summarize the key facts in 3 concise bullets:\n\n{{input}}",
                device="Auto",
                collection="",
                maxTokens=384,
            ),
            dict(
                kind="prompt",
                persona="Tutor",
                template="Give one concrete example and one short check question based on:\n\n{{prev}}",
                device="Auto",
                collection="",
                maxTokens=384,
            ),
        ],
    ),
]


def _path():
    p = catalog.state_dir() / "pipelines.json"
    if p.is_symlink():
        raise ValueError("Unexpected pipelines file")
    return p


def _load_custom():
    data = inventory.small_json(_path(), {})
    rows = data.get("pipelines", []) if isinstance(data, dict) else []
    pins = data.get("builtinPins", {}) if isinstance(data, dict) else {}
    clean = []
    for r in rows:
        if isinstance(r, dict) and PIPE_ID.fullmatch(str(r.get("id", ""))) and isinstance(r.get("steps"), list):
            clean.append(r)
    return clean[:MAX_PIPELINES], pins if isinstance(pins, dict) else {}


def _save_custom(rows, pins):
    catalog.save(_path(), dict(pipelines=rows[:MAX_PIPELINES], builtinPins=pins))


def listing():
    custom, pins = _load_custom()
    out = []
    for b in BUILTINS:
        item = dict(b)
        if b["id"] in pins:
            item["showInBar"] = bool(pins[b["id"]])
        out.append(item)
    out.extend(custom)
    return out


def bar_pins():
    return [dict(id=p["id"], title=p["title"][:32]) for p in listing() if p.get("showInBar")][:4]


def _validate_steps(steps):
    if not isinstance(steps, list) or not 1 <= len(steps) <= MAX_STEPS:
        raise ValueError("Provide 1–5 pipeline steps")
    clean = []
    for s in steps:
        if not isinstance(s, dict):
            raise ValueError("Invalid pipeline step")
        kind = s.get("kind", "prompt")
        if kind not in ("prompt", "knowledge", "transcribe", "vision"):
            raise ValueError("Invalid step kind")
        persona = s.get("persona", "Assistant")
        if persona not in conversation.PERSONAS:
            persona = "Assistant"
        template = str(s.get("template", "{{prev}}")).strip()
        if not template or len(template) > 2000:
            raise ValueError("Step template must be 1–2,000 characters")
        if kind == "transcribe" and (clean or template not in ("{{input}}", "{{prev}}")):
            raise ValueError("Only direct user input can name a recording in the first step")
        device = s.get("device", "Auto")
        if device not in ("Auto", "CPU", "GPU", "NPU"):
            device = "Auto"
        max_tokens = s.get("maxTokens", 512)
        if type(max_tokens) is not int or not 64 <= max_tokens <= 2048:
            max_tokens = 512
        condition = conversation.clean(s.get("contains", ""), 160, True)
        clean.append(
            dict(
                kind=kind,
                contains=condition,
                persona=persona,
                template=template,
                device=device,
                collection=str(s.get("collection", "")),
                maxTokens=max_tokens,
            )
        )
    return clean


def prepare_step(step, initial, prev):
    # One substitution pass keeps placeholder-like text inside the input inert.
    values = {"input": initial, "prev": prev}
    prompt = re.sub(r"\{\{(input|prev)\}\}", lambda m: values[m[1]], step["template"])
    prompt = conversation.clean(prompt, 12000)
    condition = step.get("contains", "")
    skip = bool(condition and condition.casefold() not in prev.casefold())
    signature = inventory.key_for(json.dumps([step, initial, prev], sort_keys=True))
    return dict(prompt=prompt, skip=skip, version=signature)


def execute_step(step, idx, prompt, image, notify, stream):
    if step["kind"] == "knowledge":
        if not step.get("collection"):
            raise ValueError("Select a knowledge collection")
        import knowledge
        sources = knowledge.search(step["collection"], prompt, limit=3)
        text = "\n\n".join(f"[{i+1}] {s['name']}: {s['text']}" for i,s in enumerate(sources))
        if stream:
            stream(f"\n[{idx}] Knowledge\n{text}\n")
        return dict(step=idx, kind="knowledge", device="SQLite", model=step["collection"],
                    output=text or "No matching excerpts.")
    if step["kind"] == "transcribe":
        import voice_assistant
        result=voice_assistant.transcribe_segments(prompt,summarize=False,notify=notify)
        if result["truncated"]:
            raise ValueError("Recording too long · use Work → Queue → Long recording")
        return dict(step=idx,kind="transcribe",device="Local",model="Whisper",output=result["transcript"])
    if stream:
        stream(f"\n[{idx}] {step['persona']}\n")
    req=dict(messages=[dict(role="user", content=prompt)], persona=step["persona"],
             device=step["device"],limit=step["maxTokens"],_local_only=True,
             _composed=True,_preserve_active=True,useMemory=False,image=image if step["kind"]=="vision" else "")
    reply=conversation.reply(req,notify,stream)
    return dict(step=idx,kind=step["kind"],device=reply["device"],model=reply["title"],output=reply["text"])


def walkthrough(req, notify):
    steps=_validate_steps(req.get("steps"))
    index=req.get("index")
    if type(index) is not int or not 0<=index<len(steps):
        raise ValueError("Select a step")
    initial=conversation.clean(req.get("input"),6000)
    previous=conversation.clean(req.get("previous"),12000) if index else initial
    step=steps[index]
    if step["kind"] not in ("prompt","knowledge"):
        raise ValueError("Step preview supports local text and knowledge searches")
    preview=prepare_step(step,initial,previous)
    if req["action"]=="preview":
        return preview
    if req.get("version")!=preview["version"]:
        raise ValueError("Inputs changed · preview this step again")
    if preview["skip"]:
        return dict(output=previous,skipped=True)
    return execute_step(step,index+1,preview["prompt"],"",notify,None)


def run_pipeline(pipeline_id, input_text, image="", notify=lambda _: None, stream=None):
    pipe=next((p for p in listing() if p["id"]==pipeline_id),None)
    if not pipe:
        raise ValueError("Pipeline not found")
    initial=conversation.clean(input_text,6000)
    prev=initial
    steps=_validate_steps(pipe["steps"])
    results=[]
    for idx,step in enumerate(steps,1):
        notify(f"Step {idx}/{len(steps)} · {pipe['title']}")
        preview=prepare_step(step,initial,prev)
        if preview["skip"]:
            results.append(dict(step=idx,kind=step["kind"],output=prev,skipped=True))
            continue
        if step["kind"]=="transcribe" and (idx!=1 or preview["prompt"]!=initial):
            raise ValueError("Only direct user input can name a recording")
        result=execute_step(step,idx,preview["prompt"],image,notify,stream)
        prev=result["output"]
        results.append(result)
    return dict(id=pipe["id"],title=pipe["title"],steps=results,final=prev)


def dispatch(req, notify=lambda _: None, stream=None):
    action = req.get("action")
    if action in ("preview","advance"):
        return walkthrough(req,notify)
    if action == "list":
        return dict(pipelines=listing(), pins=bar_pins())
    if action == "save":
        custom, pins = _load_custom()
        pid = str(req.get("id", "")).strip().lower() or ("pipe-" + secrets.token_hex(4))
        if not PIPE_ID.fullmatch(pid) or any(b["id"] == pid for b in BUILTINS):
            raise ValueError("Choose a valid custom pipeline ID")
        title = str(req.get("title", "")).strip()[:60]
        if not title:
            raise ValueError("Enter a pipeline title")
        steps = _validate_steps(req.get("steps"))
        entry = dict(id=pid, title=title, builtin=False, showInBar=bool(req.get("showInBar", False)), steps=steps)
        custom = [r for r in custom if r["id"] != pid]
        if len(custom) >= MAX_PIPELINES:
            raise ValueError("Delete a pipeline before saving another")
        custom.insert(0, entry)
        _save_custom(custom, pins)
        return dict(pipelines=listing(), pins=bar_pins(), saved=pid)
    if action == "pin":
        pid = str(req.get("id", ""))
        show = bool(req.get("showInBar", False))
        custom, pins = _load_custom()
        if any(b["id"] == pid for b in BUILTINS):
            pins[pid] = show
        else:
            found = False
            for r in custom:
                if r["id"] == pid:
                    r["showInBar"] = show
                    found = True
            if not found:
                raise ValueError("Pipeline not found")
        _save_custom(custom, pins)
        return dict(pipelines=listing(), pins=bar_pins())
    if action == "delete":
        pid = str(req.get("id", ""))
        custom, pins = _load_custom()
        if any(b["id"] == pid for b in BUILTINS):
            raise ValueError("Built-in pipelines cannot be deleted")
        custom = [r for r in custom if r["id"] != pid]
        _save_custom(custom, pins)
        return dict(pipelines=listing(), pins=bar_pins())
    if action == "run":
        return run_pipeline(
            str(req.get("id", "")),
            req.get("input", ""),
            image=str(req.get("image", "")),
            notify=notify,
            stream=stream,
        )
    raise ValueError("Unknown pipeline action")
