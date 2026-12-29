"""Local embeddings and reranking via GGUF llama-server with deterministic offline fallback."""

import hashlib
import http.client
import json
import math
import os
import re
import secrets
import shutil
import subprocess as sp
import tempfile
import time
from collections import Counter
from pathlib import Path

import catalog
import inventory
import telemetry
import workloads

DIM = 256
STOP = set(
    "a an the and of is it what how who when which where why my in to on about some are do does did this give please me for with from that as be by at or".split()
)


def _tokens(text):
    return [s for s in re.findall(r"\w+", text.casefold()) if s not in STOP and len(s) > 1]


def lexical_vector(text, dim=DIM):
    """Deterministic L2-normalized hashed word + character trigram vector (pure stdlib)."""
    vec = [0.0] * dim
    raw = str(text or "").casefold()
    words = _tokens(raw)
    if not words:
        words = re.findall(r"\w+", raw)
    features = []
    for w in words[:512]:
        features.append(("w:" + w, 2.0))
        if len(w) >= 3:
            for i in range(min(len(w) - 2, 16)):
                features.append(("c:" + w[i : i + 3], 0.5))
    for feat, weight in features:
        digest = hashlib.blake2b(feat.encode("utf-8", errors="ignore"), digest_size=8).digest()
        idx = int.from_bytes(digest[:4], "little") % dim
        sign = 1.0 if digest[4] & 1 else -1.0
        vec[idx] += sign * weight
    norm = math.sqrt(sum(v * v for v in vec))
    if norm > 0:
        vec = [v / norm for v in vec]
    return vec


def cosine(a, b):
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na > 0 and nb > 0 else 0.0


def _pick_model(kind, key=""):
    models = inventory.discover()
    if key:
        m = models.get(key)
        if m and m.complete and m.fmt == "GGUF" and m.kind == kind:
            return m
        return None
    candidates = [m for m in models.values() if m.complete and m.fmt == "GGUF" and m.kind == kind]
    return min(candidates, key=lambda m: m.size) if candidates else None


def _run_aux_server(model, flag, endpoint, payload, timeout=90):
    """Run a temporary loopback llama-server for embeddings or reranking."""
    import inference

    if not shutil.which("llama-server"):
        raise OSError("llama-server unavailable")
    with tempfile.TemporaryDirectory(prefix="ms-aux-", dir="/tmp") as scratch:
        folder = Path(scratch)
        addr, binding = inference.endpoint(folder)
        secret = secrets.token_hex(32)
        auth = folder / "session"
        auth.write_text(secret + "\n")
        workers = min(4, max(1, (os.cpu_count() or 2) // 2))
        cmd = [
            "llama-server",
            *binding,
            "--api-key-file",
            str(auth),
            "--offline",
            "--no-webui",
            "--model",
            str(model.parts[0].path),
            "--alias",
            "scout-aux",
            "--ctx-size",
            "2048",
            "--parallel",
            "1",
            "--threads",
            str(workers),
            "--device",
            "none",
            "--gpu-layers",
            "0",
            flag,
        ]
        env = {k: v for k, v in os.environ.items() if not k.startswith(("LLAMA_", "HF_"))}
        env.update(HF_HUB_OFFLINE="1", OMP_NUM_THREADS="2")
        with (
            tempfile.TemporaryFile(dir=scratch) as log,
            inference.owned_process(cmd, env, stderr=log, stdout=log) as worker,
        ):
            end = time.monotonic() + 60
            ready = False
            while time.monotonic() < end:
                if worker.poll() is not None:
                    raise OSError("Auxiliary llama-server exited")
                try:
                    with inference.LocalConnection(addr, 2) as c:
                        c.request("GET", "/health", headers={"Authorization": "Bearer " + secret})
                        res = c.getresponse()
                        res.read(4096)
                        if res.status == 200:
                            ready = True
                            break
                except (OSError, http.client.HTTPException):
                    pass
                time.sleep(0.15)
            if not ready:
                raise TimeoutError("Auxiliary llama-server load timed out")
            with inference.LocalConnection(addr, timeout) as c:
                c.request(
                    "POST",
                    endpoint,
                    json.dumps(payload),
                    {"Authorization": "Bearer " + secret, "Content-Type": "application/json"},
                )
                res = c.getresponse()
                raw = res.read(8 * 1024 * 1024)
                if res.status != 200:
                    raise ValueError("Auxiliary endpoint rejected request")
                return json.loads(raw)


def embed(texts, key="", use_gguf=True):
    """Return L2-normalized vectors for 1..128 text strings."""
    if isinstance(texts, str):
        texts = [texts]
    if not isinstance(texts, list) or not 1 <= len(texts) <= 128:
        raise ValueError("Provide 1–128 text inputs")
    cleaned = []
    for item in texts:
        if not isinstance(item, str) or len(item) > 8000 or "\0" in item:
            raise ValueError("Each embedding input must be up to 8,000 characters")
        cleaned.append(item)
    if use_gguf:
        model = _pick_model("embedding", key)
        if model and shutil.which("llama-server"):
            try:
                with workloads.lock("inference-embed.lock", blocking=True) as guard:
                    if guard is not None:
                        data = _run_aux_server(
                            model,
                            "--embeddings",
                            "/v1/embeddings",
                            dict(model="scout-aux", input=cleaned),
                        )
                        rows = sorted(data.get("data", []), key=lambda r: r.get("index", 0))
                        vecs = [r.get("embedding") for r in rows]
                        if len(vecs) == len(cleaned) and all(isinstance(v, list) and v for v in vecs):
                            return dict(model=model.key, backend="gguf", vectors=vecs)
            except (OSError, ValueError, TimeoutError, sp.SubprocessError, http.client.HTTPException):
                pass
    return dict(model="scout-lexical-256", backend="lexical", vectors=[lexical_vector(t) for t in cleaned])


def _bm25_scores(query, docs):
    q_terms = set(_tokens(query)[:40])
    if not q_terms or not docs:
        return [0.0] * len(docs)
    tokenized = [_tokens(d) for d in docs]
    freq = Counter()
    for toks in tokenized:
        freq.update(set(toks) & q_terms)
    avg_len = sum(len(t) for t in tokenized) / max(1, len(tokenized))
    scores = []
    n_docs = len(docs)
    for toks in tokenized:
        counts = Counter(toks)
        s = 0.0
        for term in q_terms:
            tf = counts.get(term, 0)
            if tf <= 0 or not freq.get(term):
                continue
            idf = math.log(1.0 + (n_docs - freq[term] + 0.5) / (freq[term] + 0.5))
            denom = tf + 1.2 * (1.0 - 0.75 + 0.75 * len(toks) / max(1.0, avg_len))
            s += idf * (tf * 2.2) / max(1e-9, denom)
        scores.append(s)
    return scores


def rerank(query, documents, top_n=5, key="", use_gguf=True):
    """Score 1..64 documents against query using a local reranker GGUF or hybrid fallback."""
    if not isinstance(query, str) or not query.strip() or len(query) > 4000 or "\0" in query:
        raise ValueError("Provide a query up to 4,000 characters")
    if not isinstance(documents, list) or not 1 <= len(documents) <= 64:
        raise ValueError("Provide 1–64 documents to rerank")
    docs = []
    for d in documents:
        if not isinstance(d, str) or len(d) > 8000 or "\0" in d:
            raise ValueError("Each document must be up to 8,000 characters")
        docs.append(d)
    if type(top_n) is not int or top_n < 1:
        top_n = min(5, len(docs))
    top_n = min(top_n, len(docs))
    if use_gguf:
        model = _pick_model("reranker", key)
        if model and shutil.which("llama-server"):
            try:
                with workloads.lock("inference-embed.lock", blocking=True) as guard:
                    if guard is not None:
                        data = _run_aux_server(
                            model,
                            "--reranking",
                            "/v1/rerank",
                            dict(model="scout-aux", query=query, documents=docs, top_n=top_n),
                        )
                        rows = data.get("results", [])
                        if rows and all(
                            isinstance(r.get("index"), int)
                            and 0 <= r["index"] < len(docs)
                            and isinstance(r.get("relevance_score"), (int, float))
                            for r in rows
                        ):
                            return dict(
                                model=model.key,
                                backend="gguf",
                                results=[
                                    dict(index=r["index"], relevance_score=round(float(r["relevance_score"]), 5))
                                    for r in rows[:top_n]
                                ],
                            )
            except (OSError, ValueError, TimeoutError, sp.SubprocessError, http.client.HTTPException):
                pass
    qv = lexical_vector(query)
    bm = _bm25_scores(query, docs)
    bm_max = max(bm) or 1.0
    scored = []
    for i, doc in enumerate(docs):
        cos = max(0.0, cosine(qv, lexical_vector(doc)))
        score = 0.55 * (bm[i] / bm_max) + 0.45 * cos
        scored.append(dict(index=i, relevance_score=round(score, 5)))
    scored.sort(key=lambda r: -r["relevance_score"])
    return dict(model="scout-hybrid-bm25", backend="lexical", results=scored[:top_n])
