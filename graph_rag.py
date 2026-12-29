"""Entity, code-symbol & citation graph expansion over local SQLite Knowledge Collections."""

import re
import sqlite3
from pathlib import Path

import inventory
import knowledge

DEF_RE = re.compile(
    r"(?:^|\n)\s*(?:export\s+)?(?:async\s+)?(?:def|class|function|fn|struct|enum|interface|type)\s+([A-Za-z_][A-Za-z0-9_]{2,64})"
)
QML_PROP_RE = re.compile(r"(?:^|\n)\s*(?:readonly\s+)?property\s+\w+\s+([A-Za-z_][A-Za-z0-9_]{2,64})")
IMPORT_RE = re.compile(
    r"(?:^|\n)\s*(?:from\s+([A-Za-z0-9_.]+)\s+import\s+([A-Za-z0-9_,\s*]+)|import\s+([A-Za-z0-9_.,\s]+))"
)
HEADING_RE = re.compile(r"(?:^|\n)\s*#{1,4}\s+([^\n]{3,80})")
IDENT_RE = re.compile(r"\b([A-Z][a-zA-Z0-9]{2,48}|[a-z][a-z0-9]*_[a-z0-9_]{2,48})\b")
STOP_NORMS = {
    "none", "true", "false", "self", "return", "import", "from", "class", "function",
    "const", "string", "object", "number", "boolean", "error", "value", "index",
    "result", "data", "path", "name", "type", "text", "list", "dict", "int",
}


def ensure_schema(conn):
    conn.execute(
        "CREATE TABLE IF NOT EXISTS entities ("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, chunk_id INT NOT NULL, "
        "name TEXT NOT NULL, norm TEXT NOT NULL, kind TEXT NOT NULL, doc TEXT NOT NULL)"
    )
    conn.execute(
        "CREATE TABLE IF NOT EXISTS edges ("
        "src_norm TEXT NOT NULL, dst_norm TEXT NOT NULL, rel TEXT NOT NULL, "
        "chunk_id INT NOT NULL, weight REAL NOT NULL)"
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_ent_norm ON entities(norm)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_ent_chunk ON entities(chunk_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_edge_src ON edges(src_norm)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_edge_dst ON edges(dst_norm)")


def _norm(name):
    return re.sub(r"[^a-z0-9_]+", "", str(name or "").casefold())


def extract_entities(text, doc_name=""):
    """Extract code symbols, imports, headings & technical identifiers plus intra-chunk edges."""
    entities = []
    seen = set()

    def add(name, kind):
        clean = str(name or "").strip().strip(".,:;()[]{}")
        n = _norm(clean)
        if not n or len(n) < 3 or n in STOP_NORMS or (n, kind) in seen:
            return
        seen.add((n, kind))
        entities.append(dict(name=clean[:80], norm=n[:80], kind=kind, doc=str(doc_name)[:80]))

    for m in DEF_RE.finditer(text):
        add(m.group(1), "def")
    for m in QML_PROP_RE.finditer(text):
        add(m.group(1), "def")
    imported = []
    for m in IMPORT_RE.finditer(text):
        if m.group(1):
            add(m.group(1).split(".")[-1], "import")
            for sym in m.group(2).split(","):
                s = sym.strip().split(" as ")[0].strip()
                if s and s != "*":
                    add(s, "import")
                    imported.append(_norm(s))
        elif m.group(3):
            for mod in m.group(3).split(","):
                s = mod.strip().split(" as ")[0].strip().split(".")[-1]
                if s:
                    add(s, "import")
                    imported.append(_norm(s))
    for m in HEADING_RE.finditer(text):
        add(m.group(1), "heading")
    for m in IDENT_RE.finditer(text):
        add(m.group(1), "ref")

    entities = entities[:48]
    defs = [e["norm"] for e in entities if e["kind"] == "def"]
    refs = [e["norm"] for e in entities if e["kind"] in ("ref", "import")]
    edges = []
    for d in defs[:12]:
        for r in refs[:16]:
            if r != d:
                edges.append((d, r, "defines", 1.5))
    for imp in imported[:12]:
        for r in refs[:12]:
            if r != imp:
                edges.append((imp, r, "imports", 1.3))
    norms = list(dict.fromkeys(e["norm"] for e in entities))[:10]
    for i in range(len(norms)):
        for j in range(i + 1, min(len(norms), i + 4)):
            edges.append((norms[i], norms[j], "cooccurs", 1.0))
    return entities, edges


def build_graph(cid, notify=lambda _: None):
    """Rebuild entity and relationship graph tables for a Knowledge Collection."""
    db = knowledge._db_path(cid)
    if not db.is_file():
        raise ValueError("Collection not found")
    notify("Building local knowledge graph")
    conn = knowledge._connect(db)
    try:
        ensure_schema(conn)
        conn.execute("DELETE FROM entities")
        conn.execute("DELETE FROM edges")
        rows = conn.execute("SELECT id, name, text FROM chunks").fetchall()
        ent_count = 0
        edge_count = 0
        for chunk_id, doc_name, text in rows:
            ents, edges = extract_entities(text or "", doc_name or "")
            for e in ents:
                conn.execute(
                    "INSERT INTO entities(chunk_id, name, norm, kind, doc) VALUES (?, ?, ?, ?, ?)",
                    (chunk_id, e["name"], e["norm"], e["kind"], e["doc"]),
                )
                ent_count += 1
            for src, dst, rel, weight in edges:
                conn.execute(
                    "INSERT INTO edges(src_norm, dst_norm, rel, chunk_id, weight) VALUES (?, ?, ?, ?, ?)",
                    (src, dst, rel, chunk_id, weight),
                )
                edge_count += 1
        conn.commit()
    finally:
        conn.close()
    return dict(id=cid, entities=ent_count, edges=edge_count)


def graph_stats(cid):
    db = knowledge._db_path(cid)
    if not db.is_file():
        return dict(entities=0, edges=0)
    conn = knowledge._connect(db)
    try:
        ensure_schema(conn)
        ents = conn.execute("SELECT COUNT(*) FROM entities").fetchone()[0]
        edgs = conn.execute("SELECT COUNT(*) FROM edges").fetchone()[0]
    except sqlite3.Error:
        return dict(entities=0, edges=0)
    finally:
        conn.close()
    return dict(entities=ents, edges=edgs)


def graph_search(cid, query, limit=5, hops=1, use_gguf=False):
    """Run hybrid FTS5/vector search plus 1- or 2-hop symbol/entity graph expansion."""
    hops = 2 if hops == 2 else 1
    if type(limit) is not int or not 1 <= limit <= 10:
        limit = 5
    base = knowledge.search(cid, query, limit=max(limit, 5), use_gguf=use_gguf)
    db = knowledge._db_path(cid)
    if not db.is_file():
        return dict(sources=base[:limit], matchedEntities=[], graphExpanded=0)

    conn = knowledge._connect(db)
    try:
        ensure_schema(conn)
        if conn.execute("SELECT COUNT(*) FROM entities").fetchone()[0] == 0:
            conn.close()
            build_graph(cid)
            conn = knowledge._connect(db)
            ensure_schema(conn)

        # Map base result keys so we don't duplicate seed chunks
        seen_keys = {(s["path"], s["page"], s["offset"]) for s in base}
        seed_norms = set()
        q_ents, _ = extract_entities(query, "query")
        for qe in q_ents:
            seed_norms.add(qe["norm"])
        for tok in re.findall(r"[A-Za-z_][A-Za-z0-9_]{2,}", query):
            n = _norm(tok)
            if len(n) >= 3 and n not in STOP_NORMS:
                seed_norms.add(n)

        # Also collect entities defined/imported in top seed chunks
        for s in base[:3]:
            row = conn.execute(
                "SELECT id FROM chunks WHERE path=? AND page=? AND offset=? LIMIT 1",
                (str(Path(s["path"]).expanduser()), s["page"], s["offset"]),
            ).fetchone()
            if row:
                for (en,) in conn.execute("SELECT norm FROM entities WHERE chunk_id=? AND kind IN ('def','import','ref')", (row[0],)):
                    seed_norms.add(en)

        frontier = set(seed_norms)
        visited = set(seed_norms)
        for _ in range(hops):
            if not frontier:
                break
            nxt = set()
            items = sorted(frontier)[:40]
            placeholders = ",".join("?" for _ in items)
            for src, dst in conn.execute(
                f"SELECT src_norm, dst_norm FROM edges WHERE src_norm IN ({placeholders}) OR dst_norm IN ({placeholders})",
                items + items,
            ):
                if src not in visited:
                    nxt.add(src)
                if dst not in visited:
                    nxt.add(dst)
            visited.update(nxt)
            frontier = nxt

        expanded = []
        if visited:
            vlist = sorted(visited, key=lambda n: (n not in seed_norms, n))[:80]
            placeholders = ",".join("?" for _ in vlist)
            # Prioritize chunks that *define* symbols connected to our query/seed chunks
            rows = conn.execute(
                f"SELECT DISTINCT c.id, c.path, c.name, c.page, c.offset, c.text, e.kind, e.name "
                f"FROM entities e JOIN chunks c ON c.id = e.chunk_id "
                f"WHERE e.norm IN ({placeholders}) "
                f"ORDER BY CASE e.kind WHEN 'def' THEN 0 WHEN 'heading' THEN 1 WHEN 'import' THEN 2 ELSE 3 END, c.id, e.name "
                f"LIMIT 24",
                vlist,
            ).fetchall()
            for _rid, path_s, name, page, offset, text, kind, ename in rows:
                k = (inventory.display_path(Path(path_s)), page, offset)
                if k in seen_keys:
                    continue
                seen_keys.add(k)
                expanded.append(
                    dict(
                        name=name,
                        path=inventory.display_path(Path(path_s)),
                        page=page,
                        offset=offset,
                        text=text,
                        score=round(0.95 if kind == "def" else 0.72, 4),
                        matched=True,
                        viaEntity=ename,
                        viaKind=kind,
                    )
                )
    finally:
        conn.close()

    # Keep top seed results and inject connected definition chunks
    merged = list(base[: max(1, limit - min(len(expanded), max(1, limit // 2)))])
    merged.extend(expanded[: max(0, limit - len(merged))])
    return dict(
        sources=merged[:limit],
        matchedEntities=sorted(seed_norms)[:16],
        graphExpanded=sum(1 for s in merged[:limit] if s.get("viaEntity")),
    )


def dispatch(req, notify=lambda _: None):
    action = req.get("action", "search")
    cid = str(req.get("id", ""))
    if action == "build":
        return build_graph(cid, notify=notify)
    if action == "stats":
        return graph_stats(cid)
    if action == "search":
        res = graph_search(
            cid,
            str(req.get("query", "")),
            limit=int(req.get("limit", 5)),
            hops=int(req.get("hops", 1)),
            use_gguf=bool(req.get("semantic", False)),
        )
        res["id"] = cid
        return res
    raise ValueError("Unknown graph RAG action")
