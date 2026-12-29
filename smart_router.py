"""Deterministic sub-millisecond complexity classifier & Arena/vote-informed smart router."""

import re

import arena
import personal
import routing

CODE_RE = re.compile(
    r"```|\b(?:def |class |function |const |let |import |from |SELECT |INSERT |#include|fn |Traceback|SyntaxError|TypeError)\b"
)
REASON_RE = re.compile(
    r"\b(?:prove|proof|step by step|trade-?off|compare|analyze|why does|derive|architecture|debug|optimize|equation)\b",
    re.I,
)
FAST_RE = re.compile(
    r"\b(?:summarize|summary|tl;dr|tldr|rewrite|bullet|bullets|translate|fix grammar|shorten|one sentence)\b",
    re.I,
)


def classify(messages, tools=None, image=""):
    """Classify a prompt into (goal, tier, complexity, score, signals) in <1 ms."""
    if image:
        return dict(goal="vision", tier="vision", complexity="standard", score=0.7, signals=["image"])
    text = ""
    for m in reversed(messages or []):
        if isinstance(m, dict) and m.get("role") == "user":
            c = m.get("content", "")
            text = c if isinstance(c, str) else " ".join(
                p.get("text", "") for p in c if isinstance(p, dict) and p.get("type") == "text"
            )
            break
    length = len(text)
    signals = []
    if tools:
        signals.append("tools")
    code_hits = len(CODE_RE.findall(text))
    reason_hits = len(REASON_RE.findall(text))
    fast_hits = len(FAST_RE.findall(text))
    constraints = len(re.findall(r"(?m)^\s*(?:\d+[.)]|[-*])\s+", text))

    if tools or code_hits >= 1:
        signals.append("code")
        heavy = length > 900 or code_hits >= 3 or constraints >= 3 or bool(tools)
        return dict(
            goal="coding",
            tier="heavy" if heavy else "standard",
            complexity="high" if heavy else "medium",
            score=round(min(1.0, 0.65 + 0.1 * code_hits + (0.15 if tools else 0.0)), 2),
            signals=signals,
        )
    if reason_hits >= 1 or constraints >= 3 or length > 1400:
        signals.append("reasoning")
        return dict(
            goal="reasoning",
            tier="heavy",
            complexity="high",
            score=round(min(1.0, 0.6 + 0.1 * reason_hits + min(0.25, length / 5000)), 2),
            signals=signals,
        )
    if fast_hits >= 1 or length <= 240:
        signals.append("fast")
        return dict(
            goal="summarize",
            tier="fast",
            complexity="low",
            score=round(max(0.1, min(0.45, length / 800)), 2),
            signals=signals,
        )
    return dict(goal="balanced", tier="standard", complexity="medium", score=0.5, signals=["general"])


def select_smart(models, hw, messages, tools=None, image="", device="Auto"):
    """Select the best local (model, device, why, info) using prompt complexity + Arena history."""
    info = classify(messages, tools=tools, image=image)
    goal = info["goal"]
    routes = routing.options(models, hw)
    prefs = personal.profile(models)
    ranked = routing.ranked(models, routes, hw, goal=goal, device=device, preferences=prefs)
    if not ranked:
        ranked = routing.ranked(models, routes, hw, goal="balanced", device=device, preferences=prefs)
    if not ranked:
        raise ValueError("No compatible local model fits this selection")

    pinned = prefs.get("defaults",{}).get(goal)
    if pinned and any(r["key"]==pinned for r in ranked):
        ranked = [r for r in ranked if r["key"]==pinned]

    # Apply empirical Arena quality bonus when measurements exist for matching suite.
    suite = "vision" if goal == "vision" else ("coding" if goal == "coding" else "reasoning")
    quality_map = {}
    for row in arena.history():
        if row.get("suite") == suite:
            quality_map[(row["key"], row["device"])] = row.get("quality", 0)

    scored = []
    for idx, item in enumerate(ranked):
        base = float(len(ranked) - idx) * 10.0
        q_bonus = quality_map.get((item["key"], item["device"]), 0) * 0.25
        m = models[item["key"]]
        if info["tier"] == "fast" and (item["device"] == "NPU" or m.size <= 3 * 1024**3):
            base += 12.0
        elif info["tier"] == "heavy" and m.size >= 4 * 1024**3:
            base += 8.0
        scored.append((base + q_bonus, item))
    scored.sort(key=lambda pair: -pair[0])
    best = scored[0][1]
    why = f"Smart ({info['tier']} · {goal}) · {best['why']}"
    return models[best["key"]], best["device"], why, info
