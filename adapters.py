"""LoRA GGUF adapter management, persona/model bindings, dataset curation & offline recipe export."""

import hashlib
import json
import os
import re
import secrets
import shlex
import shutil
import tempfile
import time
from pathlib import Path

import catalog
import inventory

MAX_ADAPTERS = 32
MAX_ADAPTER_BYTES = 4 * 1024**3
AID = re.compile(r"^[a-f0-9]{12}$")
SLUG = re.compile(r"^[a-z0-9][a-z0-9_-]{0,40}$")
PERSONAS = ("Assistant", "Developer", "Editor", "Tutor", "Custom")


def _dir():
    d = catalog.DATA / "adapters"
    if d.is_symlink():
        raise ValueError("Unexpected adapters directory")
    d.mkdir(mode=0o700, parents=True, exist_ok=True)
    return d


def _datasets_dir():
    d = catalog.state_dir() / "datasets"
    if d.is_symlink():
        raise ValueError("Unexpected datasets directory")
    d.mkdir(mode=0o700, parents=True, exist_ok=True)
    return d


def _registry_path():
    p = catalog.state_dir() / "adapters.json"
    if p.is_symlink():
        raise ValueError("Unexpected adapters registry")
    return p


def _load():
    data = inventory.small_json(_registry_path(), {})
    items = data.get("adapters", []) if isinstance(data, dict) else []
    bindings = data.get("bindings", {}) if isinstance(data, dict) else {}
    clean_items = [a for a in items if isinstance(a, dict) and AID.fullmatch(str(a.get("id", "")))]
    if not isinstance(bindings, dict):
        bindings = {}
    return dict(adapters=clean_items[:MAX_ADAPTERS], bindings=bindings)


def _save(state):
    catalog.save(_registry_path(), state)


def listing():
    state = _load()
    items = []
    for a in state["adapters"]:
        p = _dir() / a["id"] / a.get("file", "")
        items.append(dict(a, present=inventory.normal(p, a.get("size"))))
    datasets = []
    dd = _datasets_dir()
    if dd.is_dir():
        for f in sorted(dd.glob("*.jsonl"))[:30]:
            if not f.is_symlink() and f.is_file():
                datasets.append(dict(name=f.stem, size=f.stat().st_size, path=inventory.display_path(f)))
    return dict(adapters=items, bindings=state["bindings"], datasets=datasets)


def _check_gguf(path):
    p = Path(str(path or "")).expanduser()
    if (
        not p.is_absolute()
        or p.suffix.lower() != ".gguf"
        or not inventory.normal(p)
        or p.stat().st_size > MAX_ADAPTER_BYTES
        or p.resolve().is_relative_to(catalog.DATA.resolve())
        or p.name.startswith(".")
    ):
        raise ValueError("Choose a local LoRA .gguf file up to 4 GiB outside Scout data")
    with p.open("rb") as f:
        header = f.read(24)
    if len(header) != 24 or header[:4] != b"GGUF" or int.from_bytes(header[4:8], "little") not in (2, 3):
        raise ValueError("Invalid or unsupported GGUF adapter header")
    return p


def import_adapter(path, title="", base_family="", notify=lambda _: None):
    src = _check_gguf(path)
    state = _load()
    if len(state["adapters"]) >= MAX_ADAPTERS:
        raise ValueError("Remove an adapter before importing another")
    size = src.stat().st_size
    if shutil.disk_usage(_dir()).free < size + catalog.GIB:
        raise ValueError("Free space needed for verified adapter copy plus 1 GiB")
    aid = secrets.token_hex(6)
    dest_dir = _dir() / aid
    h = hashlib.sha256()
    with tempfile.TemporaryDirectory(dir=_dir(), prefix=".imp-") as tmp:
        dst = Path(tmp) / src.name
        notify(f"Verifying {src.name}")
        with src.open("rb") as fin, dst.open("xb") as fout:
            os.fchmod(fout.fileno(), 0o600)
            while chunk := fin.read(4 * 1024**2):
                h.update(chunk)
                fout.write(chunk)
            fout.flush()
            os.fsync(fout.fileno())
        if dst.stat().st_size != size:
            raise ValueError("Adapter changed during import")
        Path(tmp).rename(dest_dir)
    entry = dict(
        id=aid,
        title=(str(title).strip() or src.stem)[:60],
        file=src.name,
        size=size,
        sha256=h.hexdigest(),
        baseFamily=str(base_family).strip().lower()[:32],
        at=int(time.time()),
    )
    state["adapters"].append(entry)
    _save(state)
    return dict(adapter=entry, **listing())


def remove_adapter(aid):
    if not isinstance(aid, str) or not AID.fullmatch(aid):
        raise ValueError("Invalid adapter ID")
    state = _load()
    state["adapters"] = [a for a in state["adapters"] if a["id"] != aid]
    cleaned = {}
    for target, specs in state["bindings"].items():
        if isinstance(specs, list):
            kept = [s for s in specs if isinstance(s, dict) and s.get("id") != aid]
            if kept:
                cleaned[target] = kept
    state["bindings"] = cleaned
    _save(state)
    folder = _dir() / aid
    if folder.is_dir() and not folder.is_symlink():
        shutil.rmtree(folder)
    return listing()


def _validate_specs(specs, known_ids):
    if not isinstance(specs, list) or len(specs) > 4:
        raise ValueError("Attach up to 4 adapters")
    out = []
    for s in specs:
        if not isinstance(s, dict):
            raise ValueError("Invalid adapter binding")
        aid = str(s.get("id", ""))
        if aid not in known_ids:
            raise ValueError("Unknown adapter ID")
        try:
            scale = float(s.get("scale", 1.0))
        except (TypeError, ValueError):
            raise ValueError("Invalid adapter scale")
        if not 0.1 <= scale <= 2.0:
            raise ValueError("Adapter scale must be between 0.1 and 2.0")
        out.append(dict(id=aid, scale=round(scale, 2)))
    return out


def bind(target_kind, target_id, specs):
    if target_kind not in ("model", "persona"):
        raise ValueError("Bind adapters to a model or persona")
    tid = str(target_id or "").strip()
    if not tid or len(tid) > 100:
        raise ValueError("Select a binding target")
    if target_kind == "persona" and tid not in PERSONAS:
        raise ValueError("Select a known persona")
    state = _load()
    known = {a["id"] for a in state["adapters"]}
    key = f"{target_kind}:{tid}"
    if not specs:
        state["bindings"].pop(key, None)
    else:
        state["bindings"][key] = _validate_specs(specs, known)
    _save(state)
    return listing()


def resolve(model, persona="", requested=None):
    """Return validated [(Path, scale), ...] for active LoRA adapters compatible with model."""
    if not model or model.fmt != "GGUF":
        return []
    state = _load()
    by_id = {a["id"]: a for a in state["adapters"]}
    if requested is not None:
        specs = _validate_specs(requested, set(by_id))
    else:
        specs = []
        for key in (f"model:{model.key}", f"persona:{persona}" if persona else ""):
            if key and isinstance(state["bindings"].get(key), list):
                for s in state["bindings"][key]:
                    if isinstance(s, dict) and s.get("id") in by_id and len(specs) < 4:
                        if all(x["id"] != s["id"] for x in specs):
                            specs.append(s)
    resolved = []
    for s in specs:
        meta = by_id.get(s["id"])
        if not meta:
            continue
        fam = meta.get("baseFamily", "")
        if fam and fam not in model.title.lower():
            continue
        p = _dir() / meta["id"] / meta["file"]
        if inventory.normal(p, meta.get("size")):
            resolved.append((p, float(s.get("scale", 1.0))))
    return resolved


def curate_dataset(name, chat_ids=None):
    slug = re.sub(r"[^a-z0-9_-]+", "-", str(name or "").strip().lower()).strip("-")[:40]
    if not SLUG.fullmatch(slug):
        raise ValueError("Enter a dataset name (letters, digits, hyphens)")
    chats_dir = catalog.state_dir() / "chats"
    if not chat_ids:
        chat_ids = [
            f.stem
            for f in sorted(chats_dir.glob("*.json"))[:40]
            if inventory.UID.fullmatch(f.stem) and not f.is_symlink()
        ] if chats_dir.is_dir() else []
    if not isinstance(chat_ids, list) or not 1 <= len(chat_ids) <= 40:
        raise ValueError("Save at least one chat before curating a dataset")
    rows = []
    for cid in chat_ids:
        if not isinstance(cid, str) or not inventory.UID.fullmatch(cid):
            continue
        path = chats_dir / f"{cid}.json"
        if path.is_symlink() or not path.is_file():
            continue
        data = inventory.small_json(path, {}, 3 * 1024**2)
        msgs = data.get("messages")
        if not isinstance(msgs, list) or len(msgs) < 2:
            continue
        sys_txt = str(data.get("system", "")).strip()
        example = ([dict(role="system", content=sys_txt)] if sys_txt else []) + [
            dict(role=m["role"], content=m["content"])
            for m in msgs
            if isinstance(m, dict) and m.get("role") in ("user", "assistant") and isinstance(m.get("content"), str)
        ]
        if len(example) >= 2:
            rows.append(dict(messages=example))
    if not rows:
        raise ValueError("No valid saved conversations found")
    out = _datasets_dir() / f"{slug}.jsonl"
    if out.is_symlink():
        raise ValueError("Unexpected dataset path")
    with out.open("w") as f:
        os.fchmod(f.fileno(), 0o600)
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    return dict(dataset=slug, examples=len(rows), path=inventory.display_path(out), **listing())


def export_finetune_recipe(dataset_slug, base_model_key, *, rank=8, epochs=1):
    slug = str(dataset_slug or "").strip().lower()
    if not SLUG.fullmatch(slug):
        raise ValueError("Invalid dataset name")
    ds = _datasets_dir() / f"{slug}.jsonl"
    if not ds.is_file() or ds.is_symlink():
        raise ValueError("Dataset not found")
    model = inventory.discover().get(str(base_model_key or ""))
    if not model or not model.complete or model.fmt != "GGUF":
        raise ValueError("Select a complete local GGUF base model")
    base_file = model.parts[0].path
    out_script = _datasets_dir() / f"{slug}-recipe.sh"
    out_dir = _datasets_dir() / f"{slug}-out"
    content = (
        "#!/usr/bin/env bash\n"
        f"# Generated by Model Scout {catalog.VERSION} — offline rootless Podman LoRA fine-tune recipe.\n"
        "# Review carefully before executing manually; Scout never runs training automatically.\n"
        "set -euo pipefail\n"
        'image="${SCOUT_TRAINER_IMAGE:-ghcr.io/ggml-org/llama.cpp:full}"\n'
        'trainer=(podman run --rm --pull=never --network=none --security-opt=no-new-privileges --entrypoint llama-finetune)\n'
        'help=$("${trainer[@]}" "$image" --help 2>&1) || { echo "$help" >&2; exit 1; }\n'
        'for flag in --lora-out --lora-r --epochs; do\n'
        '  grep -qw -- "$flag" <<< "$help" || { echo "Choose a local SCOUT_TRAINER_IMAGE supporting $flag" >&2; exit 1; }\n'
        'done\n'
        f"mkdir -p {shlex.quote(str(out_dir))}\n"
        "\"${trainer[@]}\" \\\n"
        f"  -v {shlex.quote(str(base_file))}:/work/base.gguf:ro \\\n"
        f"  -v {shlex.quote(str(ds))}:/work/train.jsonl:ro \\\n"
        f"  -v {shlex.quote(str(out_dir))}:/work/out:rw \\\n"
        "  \"$image\" \\\n"
        f"  --lora-r {int(rank)} --epochs {int(epochs)} -m /work/base.gguf -f /work/train.jsonl --lora-out /work/out/adapter.gguf\n"
    )
    if out_script.is_symlink():
        raise ValueError("Unexpected recipe path")
    with out_script.open("w") as f:
        os.fchmod(f.fileno(), 0o700)
        f.write(content)
    return dict(recipe=inventory.display_path(out_script), dataset=slug, base=model.title)


def dispatch(req, notify=lambda _: None):
    action = req.get("action")
    if action == "list":
        return listing()
    if action == "import":
        return import_adapter(req.get("path", ""), req.get("title", ""), req.get("baseFamily", ""), notify)
    if action == "remove":
        return remove_adapter(req.get("id", ""))
    if action == "bind":
        return bind(req.get("targetKind", ""), req.get("targetId", ""), req.get("adapters", []))
    if action == "curate":
        return curate_dataset(req.get("name", ""), req.get("chatIds", []))
    if action == "recipe":
        return export_finetune_recipe(req.get("dataset", ""), req.get("model", ""))
    raise ValueError("Unknown adapter action")
