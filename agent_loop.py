"""Bounded, read-only, bwrap-sandboxed multi-turn ReAct agent loop for local models."""

import json
import shutil
import subprocess as sp
from pathlib import Path

import conversation
import jobs
import knowledge
import memory_vault

MAX_STEPS = 6


def _sandbox_read_file(workspace, rel_path):
    ws = jobs.validate_workspace(workspace)
    clean = str(rel_path or "").strip()
    if clean.startswith("/workspace/"):
        clean = clean[len("/workspace/"):]
    clean = clean.lstrip("/")
    if not clean or ".." in Path(clean).parts or "\0" in clean:
        raise ValueError("Invalid workspace file path")
    target = ws / clean
    if target.is_symlink() or not target.is_file():
        raise ValueError("File not found in workspace")
    rp = target.resolve(strict=True)
    if not rp.is_relative_to(ws):
        raise ValueError("Path escapes workspace")
    bwrap = shutil.which("bwrap")
    if bwrap:
        script = (
            "import sys; from pathlib import Path; "
            "p = Path('/workspace') / sys.argv[1]; "
            "print(p.read_text(encoding='utf-8', errors='replace')[:4000])"
        )
        cmd = [
            bwrap,
            "--ro-bind", "/usr", "/usr",
            "--symlink", "usr/bin", "/bin",
            "--symlink", "usr/lib", "/lib",
            "--symlink", "usr/lib64", "/lib64",
            "--ro-bind-try", "/etc/ld.so.cache", "/etc/ld.so.cache",
            "--dev", "/dev",
            "--proc", "/proc",
            "--tmpfs", "/tmp",
            "--ro-bind", str(ws), "/workspace",
            "--unshare-net", "--unshare-ipc", "--unshare-pid", "--die-with-parent",
            "/usr/bin/python3", "-I", "-B", "-c", script, clean,
        ]
        res = sp.run(cmd, stdin=sp.DEVNULL, stdout=sp.PIPE, stderr=sp.PIPE, timeout=15)
        if res.returncode == 0:
            return res.stdout.decode("utf-8", errors="replace")[:4000]
    return rp.read_text(encoding="utf-8", errors="replace")[:4000]


def _sandbox_git_status(workspace):
    ws = jobs.validate_workspace(workspace)
    git_exe = shutil.which("git")
    if not git_exe:
        return "git is not installed"
    bwrap = shutil.which("bwrap")
    if bwrap:
        cmd = [
            bwrap,
            "--ro-bind", "/usr", "/usr",
            "--symlink", "usr/bin", "/bin",
            "--symlink", "usr/lib", "/lib",
            "--symlink", "usr/lib64", "/lib64",
            "--ro-bind-try", "/etc/ld.so.cache", "/etc/ld.so.cache",
            "--dev", "/dev",
            "--proc", "/proc",
            "--tmpfs", "/tmp",
            "--ro-bind", str(ws), "/workspace",
            "--unshare-net", "--unshare-ipc", "--unshare-pid", "--die-with-parent",
            git_exe, "--no-optional-locks", "-c", "core.fsmonitor=false",
            "-C", "/workspace", "status", "--short", "--branch",
        ]
    else:
        cmd = [
            git_exe, "--no-optional-locks", "-c", "core.fsmonitor=false",
            "-C", str(ws), "status", "--short", "--branch",
        ]
    res = sp.run(cmd, stdin=sp.DEVNULL, stdout=sp.PIPE, stderr=sp.PIPE, timeout=15)
    out = (res.stdout or b"").decode("utf-8", errors="replace").strip()
    if res.returncode != 0:
        err = (res.stderr or b"").decode("utf-8", errors="replace").strip()[:200]
        return f"git status unavailable: {err}"
    return out[:2000] or "clean"


def build_tools(workspace="", collection=""):
    tools = [
        {
            "type": "function",
            "function": {
                "name": "recall_memory",
                "description": "Search the user's saved Memory Vault notes for background facts.",
                "parameters": {
                    "type": "object",
                    "properties": {"query": {"type": "string"}},
                    "required": ["query"],
                },
            },
        }
    ]
    if collection:
        tools.append(
            {
                "type": "function",
                "function": {
                    "name": "search_knowledge",
                    "description": "Search the attached local Knowledge Collection for relevant passages.",
                    "parameters": {
                        "type": "object",
                        "properties": {"query": {"type": "string"}},
                        "required": ["query"],
                    },
                },
            }
        )
    if workspace:
        jobs.validate_workspace(workspace)
        tools.extend(
            [
                {
                    "type": "function",
                    "function": {
                        "name": "list_workspace",
                        "description": "List files available in the read-only sandboxed /workspace directory.",
                        "parameters": {"type": "object", "properties": {}},
                    },
                },
                {
                    "type": "function",
                    "function": {
                        "name": "read_workspace_file",
                        "description": "Read up to 4000 characters from a file inside /workspace.",
                        "parameters": {
                            "type": "object",
                            "properties": {"path": {"type": "string"}},
                            "required": ["path"],
                        },
                    },
                },
                {
                    "type": "function",
                    "function": {
                        "name": "git_workspace_status",
                        "description": "Read-only git status for /workspace.",
                        "parameters": {"type": "object", "properties": {}},
                    },
                },
            ]
        )
    return tools


def execute_tool(name, args, workspace="", collection=""):
    try:
        if name == "recall_memory":
            hits = memory_vault.recall(str(args.get("query", "")), limit=3)
            return "\n".join(f"- {h['topic']}: {h['fact']}" for h in hits) or "No matching memories."
        if name == "search_knowledge" and collection:
            hits = knowledge.search(collection, str(args.get("query", "")), limit=3)
            return "\n".join(f"[{i+1}] {h['name']}: {h['text'][:500]}" for i, h in enumerate(hits)) or "No matching excerpts."
        if name == "list_workspace" and workspace:
            snap = jobs.sandbox_exec(workspace, max_files=32)
            return "\n".join(f"{it['path']} ({it['bytes']} B)" for it in snap["items"]) or "Empty workspace."
        if name == "read_workspace_file" and workspace:
            return _sandbox_read_file(workspace, args.get("path", ""))
        if name == "git_workspace_status" and workspace:
            return _sandbox_git_status(workspace)
        return f"Tool {name} is not enabled for this session."
    except (ValueError, OSError, sp.SubprocessError) as exc:
        return f"Tool error: {str(exc)[:180]}"


def run_agent(req, notify=lambda _: None, stream=None):
    prompt = conversation.clean(req.get("prompt", req.get("input", "")), 4000)
    workspace = str(req.get("workspace", "") or "").strip()
    collection = str(req.get("collection", "") or "").strip()
    key = str(req.get("key", "") or "").strip()
    device = str(req.get("device", "Auto") or "Auto")
    max_steps = req.get("max_steps", 4)
    if type(max_steps) is not int or not 1 <= max_steps <= MAX_STEPS:
        max_steps = 4
    tools = build_tools(workspace=workspace, collection=collection)
    if not req.get("_allow_memory", True):
        tools = [t for t in tools if t["function"]["name"] != "recall_memory"]
    allowed_names = {t["function"]["name"] for t in tools}
    tool_names = ", ".join(t["function"]["name"] for t in tools)
    system = (
        "You are a careful local assistant with read-only tools: "
        f"{tool_names}. Use tools when needed to inspect real files or notes, "
        "then provide a concise, grounded final answer. Never invent file contents."
    )
    messages = [dict(role="system", content=system), dict(role="user", content=prompt)]
    steps = []
    seen = set()
    final_answer = ""
    last_model = ""
    last_device = device
    force_final = False
    for step_num in range(1, max_steps + 1):
        notify(f"Agent step {step_num}/{max_steps}")
        active_tools = None if (force_final or step_num == max_steps) else tools
        reply = conversation.reply(
            dict(
                raw_messages=messages,
                tools=active_tools,
                tool_choice="auto" if active_tools else None,
                key=key,
                device=device,
                limit=int(req.get("limit", 768)),
                _warm=req.get("_warm"),
            ),
            notify,
            stream if not active_tools else None,
        )
        last_model = reply.get("title", last_model)
        last_device = reply.get("device", last_device)
        tcs = reply.get("tool_calls") or []
        if not tcs or not active_tools:
            final_answer = reply.get("text", "")
            if stream and active_tools and final_answer:
                stream(final_answer)
            break
        messages.append(dict(role="assistant", content=reply.get("text") or "", tool_calls=tcs))
        repeated = False
        for tc in tcs[:4]:
            fn = tc.get("function") or {}
            fname = str(fn.get("name", ""))
            raw_args = fn.get("arguments", "{}")
            try:
                parsed_args = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args or {})
            except (ValueError, TypeError):
                parsed_args = {}
            sig = (fname, json.dumps(parsed_args, sort_keys=True))
            if fname not in allowed_names or not isinstance(parsed_args, dict):
                obs = "Unavailable tool or invalid arguments."
            elif sig in seen:
                repeated = True
                obs = "Tool already called with these arguments; synthesize your final answer now."
            else:
                seen.add(sig)
                obs = execute_tool(fname, parsed_args, workspace=workspace, collection=collection)
            steps.append(dict(step=step_num, tool=fname, arguments=parsed_args, observation=obs[:800]))
            if stream:
                stream(f"[Step {step_num} · {fname}]\n{obs[:400]}\n\n")
            messages.append(
                dict(role="tool", tool_call_id=str(tc.get("id", f"call_{step_num}")), content=obs[:4000])
            )
        if repeated:
            force_final = True
    return dict(
        answer=final_answer,
        steps=steps,
        model=last_model,
        device=last_device,
        iterations=len(steps) + 1,
    )


def dispatch(req, notify=lambda _: None, stream=None):
    action = req.get("action", "run")
    if action == "tools":
        ws = str(req.get("workspace", "") or "").strip()
        col = str(req.get("collection", "") or "").strip()
        return dict(tools=[t["function"]["name"] for t in build_tools(ws, col)])
    if action == "run":
        return run_agent(req, notify=notify, stream=stream)
    raise ValueError("Unknown agent action")
