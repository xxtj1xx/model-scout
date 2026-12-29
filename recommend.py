"""Rank the same live, installable file sets shown by the catalog."""
import math
import re

from catalog import GIB


def reason(row,q,hw,kind):
    if kind not in hw["runtimes"]:
        return "No runtime for this GPU yet"
    if row.get("gated"):
        return "Gated"
    if not row.get("public"):
        return "Restricted"
    if kind=="vision" and not q.get("projector"):
        return "No matching mmproj"
    if row["group"]>=2 and not row.get("recipe"):
        return "No matching pipeline"
    if not q.get("files") or not all(re.fullmatch("[a-f0-9]{64}",f[2]) for f in q["files"]):
        return "No SHA-256"
    if hw.get("gap") and row.get("arch") and (gap := hw["gap"](row["arch"])):
        return gap
    if q["rank"] not in (0,1):
        return "Over budget"
    if (not hw["unified"] or q["device"]) and hw["gpuFree"] is None:
        return "GPU memory unknown"
    remaining = q.get("remaining",q["size"])
    if remaining and remaining+GIB>hw["disk"]:
        return "Not enough disk"
    return ""


def quality(row,q):
    if row.get("recipe"):
        tags = [re.search(r"(?:^|[_.-])([iItT]?[qQ]\d(?:_[A-Za-z0-9]+)*)\.gguf$",f[0]) for f in q["files"]]
        label = next((m[1] for m in tags if m),None)
        if q["files"][0][0].endswith(".safetensors"):
            label = "INT8" if "int8" in q["files"][0][0].lower() else "Full"
        return 3, (label or "Full")+" bundle"
    label = q["label"].upper()
    bits = re.search(r"(?:^|[-_.])(?:[IT]?Q|MXFP)(\d+)",label)
    if bits:
        n = int(bits[1])
        return (3 if n==4 else 2 if n>4 else 1 if n==3 else 0), q["label"]
    return (2 if re.search(r"(?:BF|FP?)(?:16|32)",label) else 0), q["label"]


def recommendation(rows,group,hw,kind):
    if kind not in hw["runtimes"]:
        return dict(empty="No runtime for this GPU yet · browse models below.")
    choices = []
    reasons = set()
    for row in rows:
        if row["group"]!=group:
            continue
        for i,q in enumerate(row["quants"]):
            blocked = reason(row,q,hw,kind)
            if blocked:
                reasons.add(blocked)
                continue
            tier,label = quality(row,q)
            if tier==0:
                reasons.add("low-bit")
                continue
            # Live fit always wins. Keep at least 15% slack on both pools
            # for the comfortable tier. Downloads and likes use log scales.
            room = (q["rank"]==0 and q["host"]<=hw["free"]*.85 and
                    (not q["device"] or q["device"]<=(hw["gpuFree"] or 0)*.85))
            popularity = .7*math.log1p(row["downloads"])+.3*math.log1p(row["likes"])
            score = (-q["rank"],tier>1,room,tier,popularity,row["date"],
                     "Q4_K_M" in label.upper(),-q["size"])
            choices.append((score,row,i,label,room))
    if not choices:
        if "GPU memory unknown" in reasons:
            message = "Free GPU memory is unknown. No verified fit."
        elif "Not enough disk" in reasons:
            message = "Insufficient free disk for a fitting recommendation."
        elif "low-bit" in reasons:
            message = "No eligible Q3 or higher quant fits this machine."
        elif "Over budget" in reasons:
            message = "No installable model fits the memory budget, even after freeing memory."
        else:
            message = "No eligible model with a verified file set and runtime."
        return dict(empty=message)
    _,row,i,label,room = max(choices,key=lambda entry:entry[0])
    q = row["quants"][i]
    if q["rank"]:
        why = "Free memory first"
    elif room:
        why = "At least 15% headroom"
    else:
        why = "Fits now with limited headroom"
    why += f" · {row['downloads']:,} downloads · {row['likes']:,} likes"
    return dict(repo=row["repo"],name=row.get("title",row["repo"]),sha=row["sha"],recipe=row["recipe"],
                index=i,label=label,size=q["size"],fingerprint=q.get("fingerprint",""),rank=q["rank"],why=why,files=q["files"],remaining=q.get("remaining",q["size"]))

