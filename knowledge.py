"""Persistent local SQLite knowledge collections with hybrid FTS5/BM25 + vector search."""

import math
import os
import re
import secrets
import sqlite3
import struct
import time
from collections import Counter
from pathlib import Path

import catalog
import embeddings
import inventory
import personal

MAX_COLLECTIONS = 20
MAX_CHUNKS = 4096
MAX_FILE_BYTES = 32 * 1024**2
SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", ".cache", "target", "build", "dist"}
DOC_EXTS = {".pdf", ".txt", ".md", ".rst", ".log", ".csv", ".json", ".py", ".ts", ".js", ".html", ".yaml", ".toml", ".qml", ".sh", ".rs", ".go", ".c", ".cpp", ".h"}
CID = re.compile(r"^[a-f0-9]{12}$")


def root_dir():
    root = catalog.state_dir() / "knowledge"
    if root.is_symlink():
        raise ValueError("Unexpected knowledge directory")
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    return root


def _index_path():
    return root_dir() / "index.json"


def _db_path(cid):
    if not isinstance(cid, str) or not CID.fullmatch(cid):
        raise ValueError("Invalid collection ID")
    p = root_dir() / f"{cid}.sqlite"
    if p.is_symlink():
        raise ValueError("Unexpected collection database")
    return p


def _load_index():
    data = inventory.small_json(_index_path(), {})
    rows = data.get("collections", []) if isinstance(data, dict) else []
    return [r for r in rows if isinstance(r, dict) and CID.fullmatch(str(r.get("id", "")))]


def _save_index(rows):
    catalog.save(_index_path(), dict(collections=rows[:MAX_COLLECTIONS]))


def listing():
    return _load_index()


def _has_fts5(conn):
    try:
        conn.execute("CREATE VIRTUAL TABLE IF NOT EXISTS _fts_probe USING fts5(x)")
        conn.execute("DROP TABLE IF EXISTS _fts_probe")
        return True
    except sqlite3.OperationalError:
        return False


def _connect(path):
    conn = sqlite3.connect(str(path), timeout=10)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    conn.execute("PRAGMA journal_mode=DELETE")
    conn.execute(
        "CREATE TABLE IF NOT EXISTS files (path TEXT PRIMARY KEY, fingerprint TEXT NOT NULL, chunks INT NOT NULL)"
    )
    conn.execute(
        "CREATE TABLE IF NOT EXISTS chunks ("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, path TEXT NOT NULL, name TEXT NOT NULL, "
        "page INT NOT NULL, offset INT NOT NULL, text TEXT NOT NULL, vec BLOB NOT NULL)"
    )
    if _has_fts5(conn):
        conn.execute(
            "CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(text, content='chunks', content_rowid='id')"
        )
    return conn


def _pack(vec):
    return struct.pack(f"<{len(vec)}f", *vec)


def _unpack(blob):
    if not blob or len(blob) % 4 != 0:
        return []
    n = len(blob) // 4
    return list(struct.unpack(f"<{n}f", blob))


def _collect_files(paths):
    if not isinstance(paths, list) or not 1 <= len(paths) <= 8:
        raise ValueError("Provide 1–8 local files or directories")
    found = []
    seen = set()
    for raw in paths:
        if not isinstance(raw, str) or not raw.strip() or len(raw) > 4096 or "\0" in raw:
            raise ValueError("Invalid collection path")
        base = Path(raw).expanduser()
        if not base.is_absolute():
            raise ValueError("Use absolute local paths")
        try:
            base_resolved = base.resolve(strict=True)
        except OSError:
            raise ValueError("Collection path not found")
        if base_resolved.is_file():
            if base_resolved.suffix.lower() in DOC_EXTS and inventory.normal(base_resolved) and base_resolved.stat().st_size <= MAX_FILE_BYTES:
                if str(base_resolved) not in seen:
                    seen.add(str(base_resolved))
                    found.append(base_resolved)
            continue
        if not base_resolved.is_dir() or base_resolved == Path("/"):
            raise ValueError("Choose a folder or supported document file")
        for dirpath, dirnames, filenames in os.walk(base_resolved, followlinks=False):
            dp = Path(dirpath)
            dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS and not d.startswith("."))[:128]
            for fname in sorted(filenames):
                if fname.startswith("."):
                    continue
                fp = dp / fname
                if fp.is_symlink():
                    try:
                        target = fp.resolve(strict=True)
                    except OSError:
                        continue
                    if not target.is_relative_to(base_resolved):
                        continue
                    fp = target
                if fp.suffix.lower() not in DOC_EXTS:
                    continue
                if not inventory.normal(fp):
                    continue
                try:
                    if fp.stat().st_size > MAX_FILE_BYTES:
                        continue
                except OSError:
                    continue
                key = str(fp)
                if key not in seen:
                    seen.add(key)
                    found.append(fp)
                if len(found) >= 512:
                    return found
    return found


def _index_collection(cid, name, roots, *, use_gguf=False, notify=lambda _: None):
    import conversation

    files = _collect_files(roots)
    if not files:
        raise ValueError("No supported text or PDF files found")
    db = _db_path(cid)
    conn = _connect(db)
    fts = _has_fts5(conn)
    backend = "lexical"
    try:
        existing = {row[0]: (row[1], row[2]) for row in conn.execute("SELECT path, fingerprint, chunks FROM files")}
        current_paths = {str(p) for p in files}
        # Drop removed files
        for stale in set(existing) - current_paths:
            if fts:
                conn.execute("DELETE FROM chunks_fts WHERE rowid IN (SELECT id FROM chunks WHERE path=?)", (stale,))
            conn.execute("DELETE FROM chunks WHERE path=?", (stale,))
            conn.execute("DELETE FROM files WHERE path=?", (stale,))
        total_chunks = conn.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
        updated = 0
        for fp in files:
            key = str(fp)
            try:
                stamp = inventory.fingerprint(fp)
            except OSError:
                continue
            if key in existing and existing[key][0] == stamp:
                continue
            if total_chunks >= MAX_CHUNKS:
                break
            notify(f"Indexing {fp.name}")
            if key in existing:
                if fts:
                    conn.execute("DELETE FROM chunks_fts WHERE rowid IN (SELECT id FROM chunks WHERE path=?)", (key,))
                conn.execute("DELETE FROM chunks WHERE path=?", (key,))
                conn.execute("DELETE FROM files WHERE path=?", (key,))
                total_chunks = conn.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
            try:
                rows = list(conversation.passages(key))
            except (ValueError, OSError):
                continue
            allowance = MAX_CHUNKS - total_chunks
            rows = rows[:allowance]
            if not rows:
                continue
            vecs = []
            for start in range(0, len(rows), 64):
                batch = [r["text"] for r in rows[start : start + 64]]
                res = embeddings.embed(batch, use_gguf=use_gguf)
                backend = res["backend"]
                vecs.extend(res["vectors"])
            for r, v in zip(rows, vecs):
                cur = conn.execute(
                    "INSERT INTO chunks(path, name, page, offset, text, vec) VALUES (?, ?, ?, ?, ?, ?)",
                    (key, r["name"], r["page"], r["offset"], r["text"], _pack(v)),
                )
                if fts:
                    conn.execute("INSERT INTO chunks_fts(rowid, text) VALUES (?, ?)", (cur.lastrowid, r["text"]))
            conn.execute("INSERT INTO files(path, fingerprint, chunks) VALUES (?, ?, ?)", (key, stamp, len(rows)))
            total_chunks += len(rows)
            updated += 1
        conn.commit()
        file_count = conn.execute("SELECT COUNT(*) FROM files").fetchone()[0]
        chunk_count = conn.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
    finally:
        conn.close()
    try:
        import graph_rag

        graph_rag.build_graph(cid, notify=notify)
    except (ValueError, sqlite3.Error):
        pass
    entry = dict(
        id=cid,
        name=name,
        roots=[str(Path(r).expanduser()) for r in roots],
        files=file_count,
        chunks=chunk_count,
        updated=updated,
        updatedAt=int(time.time()),
        backend=backend,
        fts=fts,
    )
    rows = [r for r in _load_index() if r["id"] != cid]
    rows.insert(0, entry)
    _save_index(rows)
    return entry


def search(cid, query, limit=5, *, use_gguf=False):
    if not isinstance(query, str) or not query.strip() or len(query) > 3000 or "\0" in query:
        raise ValueError("Enter a search query up to 3,000 characters")
    if type(limit) is not int or not 1 <= limit <= 10:
        limit = 5
    db = _db_path(cid)
    if not db.is_file():
        raise ValueError("Collection not found")
    meta = next((r for r in _load_index() if r["id"] == cid), None)
    use_model = use_gguf and bool(meta and meta.get("backend") == "gguf")
    qv = embeddings.embed([query], use_gguf=use_model)["vectors"][0]
    conn = _connect(db)
    try:
        fts = _has_fts5(conn)
        bm_ranks = {}
        terms = embeddings._tokens(query)[:24]
        if fts and terms:
            match_expr = " OR ".join(f'"{t}"' for t in terms)
            try:
                for rank, (rowid,) in enumerate(
                    conn.execute(
                        "SELECT rowid FROM chunks_fts WHERE chunks_fts MATCH ? ORDER BY bm25(chunks_fts) LIMIT 64",
                        (match_expr,),
                    )
                ):
                    bm_ranks[rowid] = rank
            except sqlite3.OperationalError:
                bm_ranks = {}
        all_rows = conn.execute("SELECT id, path, name, page, offset, text, vec FROM chunks").fetchall()
    finally:
        conn.close()
    if not all_rows:
        return []
    if not bm_ranks and terms:
        bm_scores = embeddings._bm25_scores(query, [r[5] for r in all_rows])
        ordered = sorted(range(len(all_rows)), key=lambda i: -bm_scores[i])
        for rank, idx in enumerate(ordered[:64]):
            if bm_scores[idx] > 0:
                bm_ranks[all_rows[idx][0]] = rank
    vec_scored = []
    for r in all_rows:
        cos = embeddings.cosine(qv, _unpack(r[6]))
        vec_scored.append((r[0], cos))
    vec_scored.sort(key=lambda item: -item[1])
    vec_ranks = {rid: rank for rank, (rid, _) in enumerate(vec_scored[:64])}
    cos_map = dict(vec_scored)
    fused = []
    for r in all_rows:
        rid = r[0]
        if rid not in bm_ranks and rid not in vec_ranks:
            continue
        rrf = 0.0
        if rid in bm_ranks:
            rrf += 1.0 / (25 + bm_ranks[rid])
        if rid in vec_ranks:
            rrf += 1.0 / (25 + vec_ranks[rid])
        score = rrf * 15.0 + max(0.0, cos_map.get(rid, 0.0)) * 0.4
        fused.append((score, rid in bm_ranks, r))
    fused.sort(key=lambda item: -item[0])
    top = fused[: max(limit * 2, limit)]
    if use_model and len(top) > 1:
        rr = embeddings.rerank(query, [item[2][5] for item in top], top_n=limit, use_gguf=True)
        out = []
        for entry in rr["results"]:
            _, matched, row = top[entry["index"]]
            out.append(
                dict(
                    name=row[2],
                    path=inventory.display_path(Path(row[1])),
                    page=row[3],
                    offset=row[4],
                    text=row[5],
                    score=entry["relevance_score"],
                    matched=bool(matched),
                )
            )
        return out
    return [
        dict(
            name=row[2],
            path=inventory.display_path(Path(row[1])),
            page=row[3],
            offset=row[4],
            text=row[5],
            score=round(score, 4),
            matched=bool(matched),
        )
        for score, matched, row in top[:limit]
    ]


def dispatch(req, notify=lambda _: None):
    action = req.get("action")
    if action == "list":
        return dict(collections=listing())
    if action == "create":
        name = str(req.get("name", "")).strip()
        if not name or len(name) > 60 or "\0" in name:
            raise ValueError("Enter a collection name up to 60 characters")
        existing = _load_index()
        if len(existing) >= MAX_COLLECTIONS:
            raise ValueError("Delete a collection before creating another")
        cid = secrets.token_hex(6)
        entry = _index_collection(cid, name, req.get("paths"), use_gguf=bool(req.get("semantic", False)), notify=notify)
        return dict(collection=entry, collections=listing())
    if action == "reindex":
        cid = req.get("id", "")
        meta = next((r for r in _load_index() if r["id"] == cid), None)
        if not meta:
            raise ValueError("Collection not found")
        entry = _index_collection(
            cid,
            meta["name"],
            meta["roots"],
            use_gguf=bool(req.get("semantic", meta.get("backend") == "gguf")),
            notify=notify,
        )
        return dict(collection=entry, collections=listing())
    if action == "search":
        cid = req.get("id", "")
        if req.get("graph"):
            import graph_rag

            res = graph_rag.graph_search(
                cid,
                req.get("query", ""),
                req.get("limit", 5),
                hops=int(req.get("hops", 1)),
                use_gguf=bool(req.get("semantic", False)),
            )
            res["id"] = cid
            return res
        sources = search(cid, req.get("query", ""), req.get("limit", 5), use_gguf=bool(req.get("semantic", False)))
        return dict(sources=sources, id=cid)
    if action == "delete":
        cid = req.get("id", "")
        db = _db_path(cid)
        db.unlink(missing_ok=True)
        rows = [r for r in _load_index() if r["id"] != cid]
        _save_index(rows)
        return dict(collections=rows)
    raise ValueError("Unknown knowledge action")
