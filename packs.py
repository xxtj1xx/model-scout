"""Safe declarative JSON Scout Packs (pipelines, Arena suites & starter prompts — zero executable code)."""

import json
import re
from pathlib import Path

import arena
import catalog
import inventory
import pipelines

SLUG = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")

BUILTINS = {
    "rust-systems-pack": dict(
        id="rust-systems-pack",
        title="Rust & Systems Audit Pack",
        version="1.0",
        author="Model Scout",
        description="Unsafe-code audit pipeline and systems edge-case Arena suite.",
        pipelines=[
            dict(
                id="pack-rust-audit",
                title="Rust Safety Audit",
                steps=[
                    dict(kind="prompt", persona="Developer", template="Inspect for memory safety, panic paths, and unwrap() risks:\n\n{{input}}", device="Auto", collection="", maxTokens=640),
                    dict(kind="prompt", persona="Developer", template="List concrete minimal fixes and one test case:\n\n{{prev}}", device="Auto", collection="", maxTokens=512),
                ],
            )
        ],
        suites=[
            dict(
                id="systems-edge",
                name="Systems Edge Cases",
                questions=[
                    dict(prompt="Name Rust's type used to represent recoverable errors. One word.", expected="Result", check="contains"),
                    dict(prompt="Return JSON with key safe set to true.", expected="safe", check="json"),
                ],
            )
        ],
    ),
    "paper-synthesis-pack": dict(
        id="paper-synthesis-pack",
        title="Research Paper Synthesis Pack",
        version="1.0",
        author="Model Scout",
        description="Claims-and-citations pipeline plus structured extraction Arena suite.",
        pipelines=[
            dict(
                id="pack-paper-claims",
                title="Paper Claims & Limits",
                steps=[
                    dict(kind="prompt", persona="Assistant", template="Extract 3 main claims and supporting evidence:\n\n{{input}}", device="Auto", collection="", maxTokens=512),
                    dict(kind="prompt", persona="Editor", template="List key limitations and one follow-up question:\n\n{{prev}}", device="Auto", collection="", maxTokens=384),
                ],
            )
        ],
        suites=[
            dict(
                id="paper-extract",
                name="Structured Extraction",
                questions=[
                    dict(prompt="Return JSON with a key named findings containing an array.", expected="findings", check="json"),
                    dict(prompt="Respond containing the word methodology.", expected="methodology", check="contains"),
                ],
            )
        ],
    ),
}


def _packs_dir():
    d = catalog.state_dir() / "packs"
    if d.is_symlink():
        raise ValueError("Unexpected packs directory")
    d.mkdir(mode=0o700, parents=True, exist_ok=True)
    return d


def _validate_pack(data):
    if not isinstance(data, dict):
        raise ValueError("Invalid pack JSON")
    pid = str(data.get("id", "")).strip().lower()
    if not SLUG.fullmatch(pid):
        raise ValueError("Invalid pack ID")
    title = str(data.get("title", "")).strip()[:60]
    if not title:
        raise ValueError("Pack title required")
    pipes = data.get("pipelines", [])
    suites = data.get("suites", [])
    if not isinstance(pipes, list) or not isinstance(suites, list):
        raise ValueError("Pack pipelines and suites must be lists")
    for p in pipes:
        if not isinstance(p, dict) or not SLUG.fullmatch(str(p.get("id", ""))):
            raise ValueError("Invalid pack pipeline definition")
        pipelines._validate_steps(p.get("steps"))
    for s in suites:
        if not isinstance(s, dict) or not SLUG.fullmatch(str(s.get("id", ""))):
            raise ValueError("Invalid pack suite definition")
        if not isinstance(s.get("questions"), list) or not 2 <= len(s["questions"]) <= 12:
            raise ValueError("Pack suite needs 2–12 questions")
    return dict(
        id=pid,
        title=title,
        version=str(data.get("version", "1.0"))[:16],
        author=str(data.get("author", "local"))[:40],
        description=str(data.get("description", ""))[:200],
        pipelines=pipes,
        suites=suites,
    )


def listing():
    installed = {}
    for fp in sorted(_packs_dir().glob("*.json")):
        if fp.is_symlink() or not SLUG.fullmatch(fp.stem):
            continue
        data = inventory.small_json(fp, {}, 256 * 1024)
        if data and data.get("id"):
            installed[data["id"]] = data
    rows = []
    for bid, b in BUILTINS.items():
        rows.append(dict(id=bid, title=b["title"], description=b["description"], builtin=True, installed=bid in installed))
    for iid, item in installed.items():
        if iid not in BUILTINS:
            rows.append(dict(id=iid, title=item["title"], description=item.get("description", ""), builtin=False, installed=True))
    return rows


def install_pack(target):
    raw = str(target or "").strip()
    if raw in BUILTINS:
        pack = _validate_pack(BUILTINS[raw])
    else:
        fp = Path(raw).expanduser()
        if not fp.is_file() or fp.is_symlink() or fp.stat().st_size > 256 * 1024:
            raise ValueError("Pack JSON file not found or too large")
        pack = _validate_pack(json.loads(fp.read_text(encoding="utf-8")))
    for p in pack["pipelines"]:
        pipelines.dispatch(dict(action="save", id=p["id"], title=p["title"], steps=p["steps"], showInBar=False))
    for s in pack["suites"]:
        arena.dispatch(dict(action="save-suite", id=s["id"], name=s["name"], questions=s["questions"]), lambda _: None)
    catalog.save(_packs_dir() / f"{pack['id']}.json", pack)
    return dict(installed=pack["id"], packs=listing())


def uninstall_pack(pack_id):
    pid = str(pack_id or "").strip().lower()
    if not SLUG.fullmatch(pid):
        raise ValueError("Invalid pack ID")
    fp = _packs_dir() / f"{pid}.json"
    if not fp.is_file():
        return dict(packs=listing())
    pack = inventory.small_json(fp, {}, 256 * 1024) or {}
    for p in pack.get("pipelines", []):
        if isinstance(p, dict) and p.get("id"):
            try:
                pipelines.dispatch(dict(action="delete", id=p["id"]))
            except ValueError:
                pass
    for s in pack.get("suites", []):
        if isinstance(s, dict) and s.get("id"):
            try:
                arena.dispatch(dict(action="delete-suite", id=s["id"]), lambda _: None)
            except ValueError:
                pass
    fp.unlink(missing_ok=True)
    return dict(removed=pid, packs=listing())


def dispatch(req, notify=lambda _: None):
    action = req.get("action", "list")
    if action == "list":
        return dict(packs=listing())
    if action == "install":
        return install_pack(req.get("target", ""))
    if action == "uninstall":
        return uninstall_pack(req.get("id", ""))
    raise ValueError("Unknown pack action")
