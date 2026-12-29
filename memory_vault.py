"""Opt-in local SQLite episodic memory vault with hybrid FTS5/BM25 + vector recall."""

import os
import re
import secrets
import sqlite3
import struct
import time

import catalog
import embeddings
import inventory
import vitals

MAX_MEMORIES = 500
MID = re.compile(r"^[a-f0-9]{12}$")


def db_path():
    p = catalog.state_dir() / "memory.sqlite"
    if p.is_symlink():
        raise ValueError("Unexpected memory database")
    return p


def _has_fts5(conn):
    try:
        conn.execute("CREATE VIRTUAL TABLE IF NOT EXISTS _mem_fts_probe USING fts5(x)")
        conn.execute("DROP TABLE IF EXISTS _mem_fts_probe")
        return True
    except sqlite3.OperationalError:
        return False


def _connect():
    p = db_path()
    p.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    conn = sqlite3.connect(str(p), timeout=10)
    try:
        os.chmod(p, 0o600)
    except OSError:
        pass
    conn.execute("PRAGMA journal_mode=DELETE")
    conn.execute(
        "CREATE TABLE IF NOT EXISTS memories ("
        "id TEXT PRIMARY KEY, topic TEXT NOT NULL, fact TEXT NOT NULL, "
        "tags TEXT NOT NULL, pinned INT NOT NULL, at INT NOT NULL, vec BLOB NOT NULL)"
    )
    if _has_fts5(conn):
        conn.execute(
            "CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts USING fts5(topic, fact, tags, content='memories')"
        )
    return conn


def _pack(vec):
    return struct.pack(f"<{len(vec)}f", *vec)


def _unpack(blob):
    if not blob or len(blob) % 4 != 0:
        return []
    return list(struct.unpack(f"<{len(blob) // 4}f", blob))


def _rebuild_fts(conn):
    if _has_fts5(conn):
        conn.execute("INSERT INTO memories_fts(memories_fts) VALUES('rebuild')")


def remember(topic, fact, tags="", pinned=False, *, use_gguf=False):
    t = str(topic or "").strip()
    f = str(fact or "").strip()
    tg = str(tags or "").strip()
    if not t or len(t) > 80 or "\0" in t:
        raise ValueError("Topic must be 1–80 characters")
    if not f or len(f) > 1200 or "\0" in f:
        raise ValueError("Memory note must be 1–1,200 characters")
    if len(tg) > 120 or "\0" in tg:
        raise ValueError("Tags must be up to 120 characters")
    vec = embeddings.embed([f"{t}: {f} {tg}"], use_gguf=use_gguf)["vectors"][0]
    conn = _connect()
    try:
        count = conn.execute("SELECT COUNT(*) FROM memories").fetchone()[0]
        if count >= MAX_MEMORIES:
            raise ValueError("Forget old notes before saving more than 500 memories")
        mid = secrets.token_hex(6)
        now = int(time.time())
        conn.execute(
            "INSERT INTO memories(id, topic, fact, tags, pinned, at, vec) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (mid, t, f, tg, 1 if pinned else 0, now, _pack(vec)),
        )
        _rebuild_fts(conn)
        conn.commit()
    finally:
        conn.close()
    return dict(id=mid, topic=t, fact=f, tags=tg, pinned=bool(pinned), at=now)


def recall(query, limit=3, include_pinned=True):
    q = str(query or "").strip()
    if not q or len(q) > 3000 or "\0" in q:
        return []
    if not db_path().is_file():
        return []
    limit = max(1, min(int(limit or 3), 10))
    conn = _connect()
    try:
        rows = conn.execute("SELECT id, topic, fact, tags, pinned, at, vec FROM memories").fetchall()
        if not rows:
            return []
        bm_ranks = {}
        terms = embeddings._tokens(q)[:20]
        if _has_fts5(conn) and terms:
            expr = " OR ".join(f'"{t}"' for t in terms)
            try:
                for rank, (rowid,) in enumerate(
                    conn.execute(
                        "SELECT rowid FROM memories_fts WHERE memories_fts MATCH ? ORDER BY bm25(memories_fts) LIMIT 32",
                        (expr,),
                    )
                ):
                    bm_ranks[rowid] = rank
            except sqlite3.OperationalError:
                bm_ranks = {}
        id_map = {
            rid: mid for rid, mid in conn.execute("SELECT rowid, id FROM memories").fetchall()
        }
    finally:
        conn.close()
    bm_ids = {id_map[rid]: rank for rid, rank in bm_ranks.items() if rid in id_map}
    if not bm_ids and terms:
        scores = embeddings._bm25_scores(q, [f"{r[1]} {r[2]} {r[3]}" for r in rows])
        order = sorted(range(len(rows)), key=lambda i: -scores[i])
        for rank, idx in enumerate(order[:32]):
            if scores[idx] > 0:
                bm_ids[rows[idx][0]] = rank
    qv = embeddings.lexical_vector(q)
    scored = []
    for mid, topic, fact, tags, pinned, at, blob in rows:
        vec = _unpack(blob)
        cos = embeddings.cosine(qv, vec) if len(vec) == len(qv) else 0.0
        score = max(0.0, cos) * 0.65
        if mid in bm_ids:
            score += 1.0 / (12.0 + bm_ids[mid]) * 8.0
        if pinned and include_pinned:
            score += 0.25
        if score >= 0.12 or (pinned and include_pinned):
            scored.append((score, dict(id=mid, topic=topic, fact=fact, tags=tags, pinned=bool(pinned), at=at, score=round(score, 4))))
    scored.sort(key=lambda item: (-item[0], -item[1]["at"]))
    return [item[1] for item in scored[:limit]]


def listing(limit=100):
    if not db_path().is_file():
        return dict(enabled=vitals.preferences()["memoryEnabled"], count=0, items=[])
    conn = _connect()
    try:
        count = conn.execute("SELECT COUNT(*) FROM memories").fetchone()[0]
        rows = conn.execute(
            "SELECT id, topic, fact, tags, pinned, at FROM memories ORDER BY pinned DESC, at DESC LIMIT ?",
            (max(1, min(limit, 500)),),
        ).fetchall()
    finally:
        conn.close()
    items = [
        dict(id=r[0], topic=r[1], fact=r[2], tags=r[3], pinned=bool(r[4]), at=r[5])
        for r in rows
    ]
    return dict(enabled=vitals.preferences()["memoryEnabled"], count=count, items=items)


def pin(mid, pinned):
    if not isinstance(mid, str) or not MID.fullmatch(mid):
        raise ValueError("Invalid memory ID")
    conn = _connect()
    try:
        conn.execute("UPDATE memories SET pinned=? WHERE id=?", (1 if pinned else 0, mid))
        conn.commit()
    finally:
        conn.close()
    return listing()


def forget(mid):
    if not isinstance(mid, str) or not MID.fullmatch(mid):
        raise ValueError("Invalid memory ID")
    conn = _connect()
    try:
        conn.execute("DELETE FROM memories WHERE id=?", (mid,))
        _rebuild_fts(conn)
        conn.commit()
    finally:
        conn.close()
    return listing()


def wipe():
    p = db_path()
    p.unlink(missing_ok=True)
    return listing()


def dispatch(req, notify=lambda _: None):
    action = req.get("action", "list")
    if action == "list":
        return listing()
    if action == "remember":
        entry = remember(
            req.get("topic", ""),
            req.get("fact", ""),
            req.get("tags", ""),
            bool(req.get("pinned", False)),
            use_gguf=bool(req.get("semantic", False)),
        )
        return dict(saved=entry, **listing())
    if action == "recall":
        return dict(results=recall(req.get("query", ""), int(req.get("limit", 5))))
    if action == "pin":
        return pin(req.get("id", ""), bool(req.get("pinned", True)))
    if action == "forget":
        return forget(req.get("id", ""))
    if action == "wipe":
        return wipe()
    if action == "toggle":
        val = "on" if req.get("enabled", not vitals.preferences()["memoryEnabled"]) else "off"
        vitals.change("memoryEnabled", val)
        return listing()
    raise ValueError("Unknown memory action")
