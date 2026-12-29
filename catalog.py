"""Public metadata only. No weights are read by the catalog. trending.py reads some file headers."""
import volumes

import concurrent.futures as futures
import hashlib
import json
import os
import re
import sys
import tempfile
import time
import tomllib
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parent
VERSION = json.loads((ROOT / "manifest.json").read_text())["version"]
USER_AGENT = "ModelScout/" + VERSION
DATA = ROOT / "data"
HF = "https://huggingface.co/"
GIB = 1 << 30
GROUPS = {
    "Text / Coding": "text-generation text2text-generation conversational code-generation fill-mask",
    "Vision / Multimodal": "image-text-to-text image-to-text visual-question-answering any-to-any video-text-to-text document-question-answering",
    "Image": "text-to-image image-to-image image-classification unconditional-image-generation",
    "Music / Audio": "text-to-audio audio-to-audio audio-classification music-generation",
    "Speech": "automatic-speech-recognition text-to-speech voice-activity-detection",
}
TASK = {task: i for i, tags in enumerate(GROUPS.values()) for task in tags.split()}
REPO = re.compile(r"[\w-][\w.-]{0,95}/[\w-][\w.-]{0,95}", re.ASCII)


def save(path, obj):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    payload = json.dumps(obj, separators=(",", ":"), allow_nan=False)
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".scout-", delete=False) as stream:
        tmp = Path(stream.name)
        try:
            stream.write(payload.encode())
            stream.flush()
            os.fsync(stream.fileno())
            tmp.replace(path)
        finally:
            tmp.unlink(missing_ok=True)


def read(path, default=None):
    try:
        return json.loads(path.read_bytes())
    except (OSError, ValueError):
        return default


def get(route, **params):
    url = HF + route + ("?" + urlencode(params) if params else "")
    req = Request(url, headers={"User-Agent": USER_AGENT})
    with urlopen(req, timeout=9) as response:
        body = response.read(4_000_001)
        if len(body) > 4_000_000:
            raise ValueError("Metadata too large")
        return json.loads(body)


def discover(args):
    limit, filters = args
    rows = get("api/models", filter="gguf", sort="downloads", limit=limit, **filters)
    return [row["id"] for row in rows[:limit] if REPO.fullmatch(row["id"])]


def kv_estimate(info, group, weight):
    if group >= 2:
        return 0, "Weights only"
    gguf = info.get("gguf") or {}
    tags = info.get("tags", [])
    bases = [t.split(":")[-1] for t in tags if t.startswith("base_model:")]
    for base in dict.fromkeys(bases[:4]):
        if not REPO.fullmatch(base):
            continue
        try:
            config = get(base + "/resolve/main/config.json")
            c = config.get("text_config") or config
            layers = c.get("layer_types")
            n = (
                layers.count("full_attention")
                if layers and "linear_attention" in layers
                else c["num_hidden_layers"]
            )
            heads = c["num_attention_heads"]
            kv = c.get("num_key_value_heads", heads)
            dim = c.get("head_dim") or c["hidden_size"] // heads
            if all(isinstance(x, int) and 0 < x <= 4096 for x in (n, kv, dim)):
                return 32768 * 2 * 2 * n * kv * dim, f"F16 · {n}×{kv}×{dim}"
        except (OSError, ValueError, TypeError, KeyError, ZeroDivisionError):
            pass
    # Approximate transformer depth from parameter count and assume GQA 8x128.
    params = gguf.get("total") or weight * 1.6
    n = round(32 * (max(1, params) / 7e9) ** (1 / 3))
    n = min(128, max(12, n))
    return 32768 * 4 * n * 8 * 128, f"rough · {n}×8×128"


def variants(files):
    sets = {}
    for f in files[:2500]:
        path = f["rfilename"]
        size = f.get("size", 0)
        if not re.fullmatch(r"[\w./+ @()-]{1,350}\.gguf", path, re.I | re.ASCII):
            continue
        if path.startswith("/") or ".." in path or not 0 < size <= 2**41:
            continue
        if re.search(
            r"imatrix|dspark|denseonly|mmproj|projector|dflash|draft|(^|[/_.-])(ngram|patch|mtp|clip|vae|t5|lora|adapter)([/_.-]|$)",
            path,
            re.I,
        ):
            continue
        split = re.search(r"-(\d{5})-of-(\d{5})\.gguf$", path, re.I)
        i, count = map(int, split.groups()) if split else (1, 1)
        name = path[: split.start()] if split else path[:-5]
        digest = (f.get("lfs") or {}).get("sha256", "")
        if not re.fullmatch("[a-f0-9]{64}", digest):
            digest = ""
        sets.setdefault((name, count), {})[i] = [path, size, digest]
    result = []
    for (name, count), parts in sets.items():
        if count != len(parts) or sorted(parts) != list(range(1, count + 1)):
            continue
        match = re.search(
            r"(?:^|[./_-])((?:UD-|D-)?(?:[IT]?Q\d|BF16|FP?16|FP?32|MXFP4)[\w.+-]*)$", name, re.I
        )
        label = match[1] if match else name.split("/")[-1]
        ordered = [parts[i] for i in sorted(parts)]
        result.append(dict(label=label[-48:], size=sum(f[1] for f in ordered), files=ordered))
    return sorted(result, key=lambda q: q["size"])[:160]


def detail(repo):
    info = get("api/models/" + repo, blobs="true")
    tags = [t for t in info.get("tags", [])[:400] if isinstance(t, str) and len(t) <= 250]
    task = info.get("pipeline_tag") or next((t for t in tags if t in TASK), "")
    files = info.get("siblings", [])
    if not task or TASK.get(task) == 0:
        # Many multimodal GGUF repositories carry only the conversational tag.
        if any(re.search(r"(mmproj|projector).*\.gguf$", f["rfilename"], re.I) for f in files[:2500]):
            task = "image-text-to-text"
    gguf = info.get("gguf") or {}
    if not task and gguf.get("chat_template"):
        task = "text-generation"
    if task not in TASK or not re.fullmatch("[a-f0-9]{40}", info.get("sha", "")):
        return
    quants = variants(files)
    if not quants:
        return
    group = TASK[task]
    kv, basis = kv_estimate(info, group, quants[len(quants) // 2]["size"])
    if group == 1:
        for q in quants:
            proj = projector(files, q["files"][0][0])
            if proj:
                q["files"].append(proj)
                q["size"] += proj[1]
                q["projector"] = Path(proj[0]).name
    return metadata(info, repo, group, task, quants, kv, basis)


# Only local, packaged recipes define compatible multi-repository pipelines.

# The shell watches every file in the plugin, except Python's cache tree.
# Keep reconstructible metadata and same-filesystem install staging here.
CACHE = DATA / "__pycache__"


def state_dir():
    """Persistent queue, settings and measurements stay outside the shell watcher."""
    installed = Path.home() / ".config/omarchy/plugins/io.github.xxtj1xx.model-scout"
    if DATA != installed / "data":
        # Isolate development copies and tests from the installed plugin.
        return CACHE
    base = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state")
    if not base.is_absolute():
        base = Path.home() / ".local/state"
    return base / "model-scout"


RECIPES = Path("/usr/share/omarchy-local-ai/recipes")
OPEN = {"mit", "apache-2.0", "apache-1.1", "apache"}
MEDIA = {2: "sdcpp", 3: "acestep"}


def policy(info):
    licenses = {t[8:].lower() for t in info.get("tags", []) if t.startswith("license:")}
    return (
        info.get("private") is False
        and info.get("gated") is False
        and bool(licenses)
        and licenses <= OPEN
    )


def file_record(f):
    name = f.get("rfilename", "")
    size = f.get("size", 0)
    digest = (f.get("lfs") or {}).get("sha256", "")
    if (
        not re.fullmatch(r"[\w./+ @()-]{1,350}\.(gguf|safetensors)", name, re.I | re.ASCII)
        or name.startswith("/")
        or ".." in name
        or not 0 < size <= 2**41
        or not re.fullmatch("[a-f0-9]{64}", digest)
    ):
        return None
    return [name, size, digest]


def projector(files, name):
    """Prefer a projector scoped to the model directory or exact model stem."""

    def stem(path):
        s = Path(path).stem.lower()
        s = re.sub(r"-(\d{5})-of-(\d{5})$", "", s)
        s = re.sub(r"(?:^|[._-])(?:mmproj|projector)(?=$|[._-])", "-", s)
        s = re.sub(r"(?:^|[._-])(?:ud-)?(?:bf16|fp?16|fp?32|[it]?q\d[\w_]*)(?=$|[.-])", "", s)
        return re.sub("[^a-z0-9]+", "-", s).strip("-")

    model = stem(name)
    candidates = []
    for f in files[:2500]:
        path = f["rfilename"]
        if not re.search("mmproj|projector", path, re.I) or not path.lower().endswith(".gguf"):
            continue
        rec = file_record(f)
        if not rec:
            continue
        same = Path(path).parent == Path(name).parent
        project = stem(path)
        match = project == model
        if (
            not same
            and not match
            and str(Path(path).parent).lower() not in (".", "mmproj", "projector")
        ):
            continue
        if not match and project and not model.startswith(project + "-"):
            continue
        score = (int(match), int(same), int(bool(project)))
        candidates.append((score, project, rec))
    if not candidates:
        return None
    best = max(x[0] for x in candidates)
    pool = [(s, r) for score, s, r in candidates if score == best]
    if len({s for s, r in pool}) > 1:
        return None
    return max((r for s, r in pool), key=lambda r: (r[1], r[0]))


def recipes():
    for path in sorted(RECIPES.glob("*.toml")):
        try:
            spec = tomllib.loads(path.read_text())
            if spec.get("kind") not in ("image", "music") or not spec.get("variant"):
                continue
            runtime = spec["runtime"]
            engine = tomllib.loads((RECIPES.parent / "runtimes" / (runtime + ".toml")).read_text())
            if engine.get("api") == {"image": "sdcpp", "music": "acestep"}[spec["kind"]]:
                yield path.stem, spec
        except (OSError, KeyError, TypeError, ValueError):
            continue


def revision_info(repo, sha):
    if not REPO.fullmatch(repo) or not re.fullmatch("[a-f0-9]{40}", sha):
        raise ValueError("Invalid source")
    # The pinned FLUX recipe predates the publisher's repository rename.
    repo = {"Comfy-Org/flux2-klein-4B": "Comfy-Org/Flux-2-Klein-4B"}.get(repo, repo)
    info = get(f"api/models/{repo}/revision/{sha}", blobs="true")
    if info.get("sha") != sha or info.get("id", "").lower() != repo.lower() or not policy(info):
        raise ValueError("Source must be public, ungated and MIT or Apache")
    return info


def bundle(pair):
    stem, recipe = pair
    group = 2 if recipe["kind"] == "image" else 3
    files, sources, roles = [], [], {}
    for artifact in recipe["artifacts"]:
        repo, sha = artifact["repo"], artifact["revision"]
        info = revision_info(repo, sha)
        if not files:
            primary = info
        records = {f["rfilename"]: file_record(f) for f in info["siblings"][:2500]}
        for name in artifact["files"]:
            if not records.get(name):
                raise ValueError("Incomplete model bundle")
            files.append(records[name])
            sources.append([info["id"], sha])
            for role in ("model", "text_encoder", "vae"):
                if artifact.get(role) == name:
                    roles[role] = Path(name).name
    if group == 2 and set(roles) != {"model", "text_encoder", "vae"}:
        raise ValueError("Missing image components")
    if group == 3 and len(files) < 4:
        raise ValueError("Missing music components")
    size = sum(f[1] for f in files)
    q = dict(label="Pipeline", size=size, files=files, sources=sources, roles=roles)
    row = metadata(
        primary,
        sources[0][0],
        group,
        "text-to-image" if group == 2 else "text-to-audio",
        [q],
        0,
        "Recipe peak",
    )
    row.update(recipe=stem, runtime=recipe["runtime"], title=recipe["name"])
    return row


def metadata(info, repo, group, task, quants, kv, basis):
    tags = info.get("tags", [])
    gguf = info.get("gguf") or {}
    license_id = next((t[8:] for t in tags if t.startswith("license:")), "unknown")
    if not re.fullmatch(r"[\w.-]{1,48}", license_id):
        license_id = "unknown"
    date = str(info.get("lastModified"))[:10]
    ctx = gguf.get("context_length") or 32768
    return dict(
        repo=repo,
        group=group,
        task=task,
        sha=info["sha"],
        kv=kv,
        basis=basis,
        arch=str(gguf.get("architecture") or "")[:64],
        params=min(10**14, max(0, int(gguf.get("total") or 0))),
        ctx=max(1, min(int(ctx), 32768)),
        gated=bool(info.get("gated")),
        license=license_id,
        public=policy(info),
        recipe="",
        date=date if re.fullmatch(r"\d{4}-\d\d-\d\d", date) else "—",
        downloads=min(10**13, abs(int(info.get("downloads", 0)))),
        likes=min(10**10, abs(int(info.get("likes", 0)))),
        quants=quants,
    )


def emit(obj):
    print(json.dumps(obj, separators=(",", ":")), flush=True)


def install_id(repo, revision, files, kind):
    return hashlib.sha256(json.dumps([repo, revision, files, kind]).encode()).hexdigest()[:16]


def local_files(items, root):
    index = {}
    for uid, item in items.items():
        if (
            not re.fullmatch("[a-f0-9]{16}", uid)
            or volumes.location(uid,root/uid).is_symlink()
            or not isinstance(item, dict)
        ):
            continue
        for name, size, digest in item.get("files", []):
            path = volumes.location(uid,root/uid) / Path(name).name
            try:
                if digest and not path.is_symlink() and path.is_file() and path.stat().st_size == size:
                    index[size, digest] = path
            except OSError:
                continue
    return index


def download_bytes(row, q, kind, available=None):
    # Estimate by size while browsing. The worker hashes files before reuse
    # and rechecks actual free space before opening any download.
    uid = install_id(row["repo"], row["sha"], q["files"], kind)
    folder = volumes.location(uid,DATA/uid)
    if not folder.exists():
        folder = CACHE / uid
    if folder.is_symlink() or (not folder.is_dir() and not available):
        return q["size"]
    remaining = q["size"]
    partial = folder / "download.part"
    credited = set()
    for name, size, digest in q["files"]:
        if available and (size, digest) in available:
            remaining -= size
            continue
        if re.fullmatch("[0-9a-f]{64}", digest):
            chunk = folder / (".scout-" + digest + ".part")
            try:
                if (
                    chunk not in credited
                    and chunk.is_file()
                    and not chunk.is_symlink()
                    and not (folder / Path(name).name).exists()
                ):
                    size_on_disk = chunk.stat().st_size
                    if 0 < size_on_disk <= size:
                        remaining -= size_on_disk
                        credited.add(chunk)
                        continue
            except OSError:
                pass
        for path in (folder / Path(name).name, partial):
            try:
                if path and not path.is_symlink() and path.is_file() and path.stat().st_size == size:
                    remaining -= size
                    if path == partial:
                        partial = None
                    break
            except OSError:
                continue
    return max(0, remaining)


def catalog(query="", force=False, publish=None, *, offline=False):
    send = publish or emit
    query = query.strip()[:100]
    key = hashlib.sha256(query.encode()).hexdigest()[:16] if query else "popular"
    path = CACHE / (key + ".json")
    old = read(path)
    if (
        not isinstance(old, dict)
        or old.get("schema") != 2
        or not isinstance(old.get("time"), int)
        or not isinstance(old.get("rows"), list)
    ):
        old = None
    if old:
        stale = not 0 <= time.time() - old["time"] < 86400
        send(dict(old, stale=stale or bool(old.get("retained")), key=key))
        if offline or (not stale and not force):
            return
    if offline:
        send(dict(rows=[], key=key))
        send(dict(progress="Offline · no cached results"))
        return
    jobs = (
        [(25, dict(search=query))]
        if query
        else (
            [(24, {})]
            + [
                (4, dict(author=a))
                for a in (
                    "Qwen",
                    "deepseek-ai",
                    "mistralai",
                    "google",
                    "meta-llama",
                    "femtosense",
                    "unsloth",
                    "bartowski",
                )
            ]
            + [(5, dict(search=s)) for s in ("gemma", "deepseek", "mistral", "llama", "femtosense")]
            + [
                (5, dict(pipeline_tag=t))
                for t in (
                    "text-to-image",
                    "text-to-audio",
                    "text-to-speech",
                    "automatic-speech-recognition",
                    "audio-to-audio",
                    "image-text-to-text",
                )
            ]
        )
    )
    repos = {query} if REPO.fullmatch(query) else set()
    rows = []
    failed = 0
    with futures.ThreadPoolExecutor(6) as pool:
        for job in futures.as_completed([pool.submit(discover, j) for j in jobs]):
            try:
                repos.update(job.result())
            except Exception:
                failed += 1
        work = [pool.submit(detail, repo) for repo in sorted(repos)]
        work.extend(
            pool.submit(bundle, pair)
            for pair in recipes()
            if not query
            or query.lower() in (pair[1]["name"] + " " + pair[1]["artifacts"][0]["repo"]).lower()
        )
        for i, job in enumerate(futures.as_completed(work), 1):
            try:
                row = job.result()
                if row:
                    rows.append(row)
            except Exception:
                failed += 1
            if i % 8 == 0:
                send(dict(progress=f"Reading GGUF metadata · {i}/{len(work)}"))
    if not rows:
        if not failed and old:
            path.unlink(missing_ok=True)
            send(dict(rows=[], key=key))
        send(
            dict(
                progress=(
                    "HF unreachable · showing cached data"
                    if old
                    else "HF unreachable · check network and retry"
                )
                if failed
                else "No matching GGUF repositories"
            )
        )
        return
    retained = False
    if old and failed:
        seen = {(r["repo"], r["recipe"]) for r in rows}
        missing = [r for r in old["rows"] if (r["repo"], r["recipe"]) not in seen]
        retained = bool(missing)
        rows.extend(missing)
    rows.sort(key=lambda r: (r["group"], not r["recipe"], -r["downloads"]))
    obj = dict(schema=2, time=int(time.time()), rows=rows[:150], partial=failed, retained=retained)
    save(path, obj)
    if query:
        for entry in sorted(CACHE.glob("????????????????.json"), key=os.path.getmtime)[:-24]:
            entry.unlink(missing_ok=True)
    send(dict(obj, key=key, stale=retained))


if __name__ == "__main__":
    catalog(*sys.argv[1:])
