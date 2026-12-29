"""What is popular on Hugging Face right now, narrowed to what this machine can run."""
import concurrent.futures as futures
import math
import re
import struct
import time
from types import SimpleNamespace
from urllib.parse import quote
from urllib.request import Request, urlopen

import catalog
import hardware
import inventory
import maintenance
import model_files
import recommend
import routing
import telemetry

SCHEMA = 1
MAX_AGE = 6 * 3600
SHOWN = 6
FAMILIES = 24
# A header is read in growing steps. Large vocabularies need several MB.
STEPS = (2**18, 2**21, 2**23, 2**25)
MAX_PROBES = 6
# Above this many bytes read per token, shared-memory machines feel slow.
SLOW = 8 * catalog.GIB
SPLIT = re.compile(r"-(\d{5})-of-(\d{5})\.gguf$", re.I)


def slug(text):
    text = re.sub(r"[-_.]?gguf$", "", text.split("/")[-1], flags=re.I)
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def within(family, name):
    """Whole-word prefix, so qwen4-35b covers qwen4-35b-uncensored but not qwen4-350b."""
    return name == family or name.startswith(family + "-")


def families(rows):
    """Re-uploads of one model count as that model, most popular model first."""
    groups = {}
    for row in rows:
        repo = row.get("id", "")
        if not catalog.REPO.fullmatch(repo):
            continue
        task = row.get("pipeline_tag")
        if task and catalog.TASK.get(task) not in (0, 1):
            continue
        base = next((t.split(":")[-1] for t in row.get("tags", ())
                     if isinstance(t, str) and t.startswith("base_model:")), "")
        name = slug(base) or slug(repo)
        score = row.get("trendingScore")
        score = float(score) if isinstance(score, (int, float)) and math.isfinite(score) else 0.0
        groups.setdefault(name, []).append((score, repo))
    for name in sorted(groups, key=len, reverse=True):
        parent = next((n for n in sorted(groups, key=len) if n != name and within(n, name)), None)
        if parent:
            groups[parent] += groups.pop(name)
    result = []
    for name, members in groups.items():
        # A plain conversion of the original comes before edited versions of it.
        members.sort(key=lambda m: (slug(m[1]) != name, -m[0]))
        result.append(dict(family=name, score=sum(m[0] for m in members), repos=[m[1] for m in members]))
    return sorted(result, key=lambda f: -f["score"])


def store():
    return catalog.CACHE / "remote-gguf.json"


def remember(found):
    saved = inventory.small_json(store(), {}, 2**22)
    try:
        catalog.save(store(), dict(list({**saved, **found}.items())[-2048:]))
    except OSError:
        pass


def table(repo, sha, file):
    """Bytes of the lookup table in one remote file. Reads the header, never the weights."""
    name, size, _ = file
    request = Request(f"{catalog.HF}{repo}/resolve/{sha}/{quote(name)}",
                      headers={"User-Agent": catalog.USER_AGENT, "Range": f"bytes=0-{min(size, STEPS[-1]) - 1}"})
    data = b""
    with urlopen(request, timeout=9) as response:
        for step in STEPS:
            data += response.read(step - len(data))
            try:
                return model_files.parse(data, size)["lazy"]
            except (ValueError, struct.error):
                if len(data) < step:
                    raise ValueError("Unreadable header") from None
    raise ValueError("Header too large")


def streamed(row, q, known):
    """The table usually sits in the last shard, whose header is also the smallest."""
    files = [f for f in q["files"] if f[2] and not re.search("mmproj|projector", f[0], re.I)]
    total = 0
    for file in sorted(files, key=lambda f: f[0], reverse=True):
        if file[2] not in known:
            known[file[2]] = table(row["repo"], row["sha"], file)
        total += known[file[2]]
        if total:
            break
    return total


def measure(row, hw, known):
    """Only models that look too big need a header read to find out what stays on disk."""
    native = hw["runtimes"].get(hardware.KINDS[row["group"]], {})
    if not isinstance(native, dict) or not native.get("lazy") or not row["public"]:
        return
    options = [q for q in row["quants"] if recommend.quality(row, q)[0] and len(q["files"]) <= 4]
    if not options or not hw["total"] < options[-1]["size"] * 1.2:
        return
    if options[0]["size"] > 3 * hw["total"]:
        return
    lazy = streamed(row, options[0], known)
    if not lazy:
        return
    # Tables differ between quantizations, so confirm each size worth offering.
    likely = [q for q in options if hardware.plan(hw, row, dict(q, lazy=lazy), {})["rank"] < 2]
    for q in likely[-MAX_PROBES:]:
        streamed(row, q, known)


def apply(rows, known=None):
    """Fill in what is already known about each file. Makes no requests."""
    known = inventory.small_json(store(), {}, 2**22) if known is None else known
    if known:
        for row in rows:
            for q in row.get("quants", ()):
                lazy = sum(known.get(f[2], 0) for f in q["files"] if len(f) > 2)
                if lazy and lazy < q["size"]:
                    q["lazy"] = lazy
    return rows


def machine(target="CPU", native=None):
    """CPU here means the installed llama.cpp and its 4K budget, the same one Library uses."""
    native = native or telemetry.native()
    hw = hardware.for_catalog(hardware.profile(), native, target)
    hw["gap"] = lambda arch: routing.runtime_gap(SimpleNamespace(arch=arch), native)
    return hw


def fetch(hw):
    listing = catalog.get("api/models", filter="gguf", sort="trendingScore", limit=200)
    groups = families(listing)[:FAMILIES]
    known = inventory.small_json(store(), {}, 2**22)
    before = len(known)

    def one(entry):
        fallback = None
        for repo in entry["repos"][:3]:
            row = catalog.detail(repo)
            if not row or row["group"] not in (0, 1):
                continue
            row.update(family=entry["family"], trend=entry["score"])
            if row["public"]:
                try:
                    measure(row, hw, known)
                except (OSError, ValueError):
                    pass
                return row
            fallback = fallback or row
        return fallback

    rows, failed = [], 0
    with futures.ThreadPoolExecutor(6) as pool:
        for job in [pool.submit(one, entry) for entry in groups]:
            try:
                row = job.result()
                if row:
                    rows.append(row)
            except Exception:
                failed += 1
    if failed and not rows:
        raise OSError("Hugging Face unreachable")
    if len(known) > before:
        remember(known)
    return dict(schema=SCHEMA, time=int(time.time()), rows=rows)


def bits(q, params):
    """Average bits per weight, for files whose name does not say."""
    if not params or re.search(r"(?:^|[-_.])(?:[IT]?Q|MXFP)\d", q["label"], re.I):
        return 0
    return (q["files"][0][1] if len(q["files"]) == 1 or q.get("projector") else q["size"]) * 8 / params


def choose(row, hw):
    """The best size this machine can hold once other models are closed."""
    low = False
    reserve = min(hardware.RESERVE, hw["total"] // 5)
    room = (hw["total"] - reserve) * .85
    options, reasons = [], []
    if row.get("arch") and hw["gap"](row["arch"]):
        return None, "Your llama.cpp can't run it yet"
    for i, q in enumerate(row["quants"]):
        blocked = recommend.reason(row, q, hw, hardware.KINDS[row["group"]])
        if blocked:
            reasons.append(blocked)
            continue
        tier, label = recommend.quality(row, q)
        params = row.get("params", 0)
        # Two-bit files only hold up in large models.
        if not tier and not (params >= 20e9 and (re.search(r"Q2", label, re.I) or bits(q, params) >= 2.5)):
            low = True
            continue
        roomy = q["host"] <= room
        # Within a tier, bigger is better until 4 bits. Past that it mostly costs speed.
        options.append(((roomy, tier, q["size"] if roomy and tier != 2 else -q["size"]), i))
    if options:
        return max(options)[1], ""
    why = next((r for r in reasons if r != "Over budget"), "")
    if why:
        return None, {"Restricted": "License needs a check", "Gated": "Needs a Hugging Face login"}.get(why, why)
    return None, "Only very low-quality sizes fit" if low else "Too big for this machine"


def slow(row, q, hw):
    """Mixture-of-experts names carry their active size, such as 35B-A3B."""
    if not hw["unified"]:
        return False
    match = re.search(r"(\d+(?:\.\d+)?)b-a(\d+(?:\.\d+)?)b\b", row["repo"], re.I)
    share = float(match[2]) / float(match[1]) if match and float(match[1]) else 1
    return (q["size"] - q.get("lazy", 0)) * min(1, share) > SLOW


def present(data, hw, models):
    rows = hardware.present(dict(rows=apply(data["rows"])), hw)["rows"]
    have = {}
    for m in models:
        if m.complete:
            have.setdefault(slug(m.title), m.key)
    shown, skipped = [], []
    for row in rows:
        index, why = choose(row, hw)
        name = row["repo"].split("/")[-1]
        name = re.sub(r"[-_.]?gguf$", "", name, flags=re.I)
        local = next((key for title, key in have.items() if within(row["family"], title)), "")
        if index is None and why == "No matching mmproj":
            continue
        if index is None and not (local and why.startswith(("Too big", "Only very"))):
            skipped.append(dict(name=name, why=why))
            continue
        item = dict(repo=row["repo"], sha=row["sha"], recipe="", name=name, group=row["group"],
                    downloads=row["downloads"], local=local, weight=row["trend"])
        if index is not None:
            q = row["quants"][index]
            heavy = slow(row, q, hw)
            item.update(index=index, label=q["label"], size=q["size"], host=q["host"], rank=q["rank"],
                        fingerprint=q["fingerprint"], files=q["files"], remaining=q["remaining"],
                        slow=heavy)
            item["weight"] *= .5 if heavy else 1
        # Someone's edited version ranks below a plain release of similar interest.
        item["weight"] *= 1 if slug(row["repo"]) == row["family"] else .5
        shown.append(item)
    shown.sort(key=lambda r: -r["weight"])
    return dict(time=data["time"], rows=shown[:SHOWN], skipped=skipped[:4])


def listing(refresh=False):
    path = catalog.CACHE / "trending.json"
    old = catalog.read(path)
    if not isinstance(old, dict) or old.get("schema") != SCHEMA or not isinstance(old.get("rows"), list):
        old = None
    hw = machine()
    data, error = old, ""
    fresh = old and 0 <= time.time() - old["time"] < MAX_AGE
    if not maintenance.settings()["online"]:
        error = "" if old else "Offline · turn on network access to see trending models"
    elif refresh or not fresh:
        try:
            data = fetch(hw)
            catalog.save(path, data)
        except (OSError, ValueError):
            error = "Hugging Face unreachable · showing the last list" if old else "Hugging Face unreachable"
    result = present(data, hw, inventory.discover().values()) if data else dict(time=0, rows=[], skipped=[])
    return dict(result, error=error)
