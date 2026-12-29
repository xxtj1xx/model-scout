"""Offline regression tests for Model Scout 8.0 features."""

import http.client
import json
import os
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import agent_loop
import bridge
import catalog
import conversation
import desktop_io
import mcp_bridge
import memory_vault
import test_v4
import vitals

UID = test_v4.UID


class MemoryVaultTests(test_v4.Isolated):
    def test_remember_recall_pin_forget_wipe_and_chat_injection(self):
        saved = memory_vault.dispatch(dict(action="remember", topic="Editor", fact="Prefers Neovim and dark themes.", tags="setup"))
        mid = saved["saved"]["id"]
        self.assertEqual(saved["count"], 1)

        hits = memory_vault.recall("What editor do I prefer?", limit=2)
        self.assertTrue(hits)
        self.assertIn("Neovim", hits[0]["fact"])

        pinned = memory_vault.dispatch(dict(action="pin", id=mid, pinned=True))
        self.assertTrue(pinned["items"][0]["pinned"])

        # Memory injects only when enabled or explicitly requested
        vitals.change("memoryEnabled", "on")
        msgs, _, _ = conversation.prepare(dict(messages=[dict(role="user", content="Recommend editor keybinds")]))
        self.assertIn("Neovim", msgs[0]["content"])

        forgotten = memory_vault.dispatch(dict(action="forget", id=mid))
        self.assertEqual(forgotten["count"], 0)
        memory_vault.remember("Lang", "Uses Python 3.14")
        self.assertEqual(memory_vault.wipe()["count"], 0)


class AgentLoopTests(test_v4.Isolated):
    def test_bwrap_agent_loop_reads_workspace_git_and_prevents_repeat(self):
        real_home = Path.home()
        with tempfile.TemporaryDirectory(dir=real_home, prefix=".scout-agent-") as ws_str:
            ws = Path(ws_str)
            (ws / "hello.py").write_text("print('scout-v8')\n")
            subprocess.run(["git", "-C", str(ws), "init", "-q"], check=True)
            replies = [
                dict(
                    text="",
                    title="MockCoder",
                    device="GPU",
                    tool_calls=[
                        {"id": "c1", "type": "function", "function": {"name": "list_workspace", "arguments": "{}"}},
                    ],
                ),
                dict(
                    text="",
                    title="MockCoder",
                    device="GPU",
                    tool_calls=[
                        {"id": "c2", "type": "function", "function": {"name": "read_workspace_file", "arguments": json.dumps({"path": "hello.py"})}},
                        {"id": "c3", "type": "function", "function": {"name": "git_workspace_status", "arguments": "{}"}},
                    ],
                ),
                dict(
                    text="The workspace contains hello.py which prints scout-v8.",
                    title="MockCoder",
                    device="GPU",
                ),
            ]
            with patch.object(catalog, "DATA", self.home / "data"), \
                 patch.object(catalog, "CACHE", self.cache), \
                 patch.object(conversation, "reply", side_effect=replies):
                res = agent_loop.run_agent(dict(prompt="Summarize workspace", workspace=str(ws), max_steps=4))
            self.assertIn("scout-v8", res["answer"])
            self.assertEqual([s["tool"] for s in res["steps"]], ["list_workspace", "read_workspace_file", "git_workspace_status"])
            self.assertIn("hello.py", res["steps"][0]["observation"])
            self.assertIn("scout-v8", res["steps"][1]["observation"])
            self.assertNotIn("index.lock", res["steps"][2]["observation"])


class McpAndResponsesTests(test_v4.Isolated):
    def test_mcp_rpc_and_http_endpoints(self):
        init = mcp_bridge.handle_rpc(dict(jsonrpc="2.0", id=1, method="initialize", params={}))
        self.assertEqual(init["result"]["serverInfo"]["name"], "model-scout")
        self.assertIsNone(mcp_bridge.handle_rpc(dict(jsonrpc="2.0", method="notifications/initialized")))
        listed = mcp_bridge.handle_rpc(dict(jsonrpc="2.0", id=2, method="tools/list"))
        self.assertTrue(any(t["name"] == "scout_status" for t in listed["result"]["tools"]))
        mem_blocked = mcp_bridge.handle_rpc(dict(jsonrpc="2.0", id=3, method="tools/call", params=dict(name="scout_memory_remember", arguments=dict(topic="T", fact="F"))))
        self.assertTrue(mem_blocked["result"]["isError"])
        res_list = mcp_bridge.handle_rpc(dict(jsonrpc="2.0", id=4, method="resources/list"))
        self.assertTrue(any(r["uri"] == "scout://models/library" for r in res_list["result"]["resources"]))

        umask = os.umask(0o077)
        self.addCleanup(os.umask, umask)
        worker = threading.Thread(target=bridge.serve, daemon=True)
        worker.start()
        self.addCleanup(lambda: ((bridge.files() / "stop").touch(), worker.join(6)))
        limit = time.monotonic() + 5
        while not (bridge.files() / "endpoint.json").exists():
            self.assertLess(time.monotonic(), limit)
            time.sleep(0.01)
        port = json.loads((bridge.files() / "endpoint.json").read_text())["port"]
        key = (bridge.files() / "key").read_text()

        def post(path, body):
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            try:
                c.request("POST", path, json.dumps(body), {"Authorization": "Bearer " + key, "Content-Type": "application/json"})
                r = c.getresponse()
                return r.status, r.read().decode()
            finally:
                c.close()

        code, raw = post("/v1/mcp", dict(jsonrpc="2.0", id=9, method="ping"))
        self.assertEqual((code, json.loads(raw)["result"]), (200, {}))
        with patch.object(agent_loop, "run_agent", return_value=dict(answer="done", steps=[], model="m", device="GPU")):
            code, raw = post("/v1/responses", dict(input="hello"))
        self.assertEqual((code, json.loads(raw)["output_text"]), (200, "done"))


class DesktopIoTests(test_v4.Isolated):
    def test_clipboard_png_validation_and_cleanup(self):
        fake_png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
        with patch.object(desktop_io.shutil, "which", return_value="/usr/bin/wl-paste"), \
             patch.object(desktop_io.sp, "run", return_value=type("R", (), {"returncode": 0, "stdout": fake_png})()), \
             patch.object(desktop_io.studio, "ocr", return_value=dict(text="OCR OK", model="V", device="GPU")):
            out = desktop_io.dispatch(dict(action="clipboard-ocr"))
        self.assertEqual(out["text"], "OCR OK")
        self.assertEqual(list(desktop_io.captures_dir().glob("capture-*.png")), [])

        with self.assertRaises(ValueError):
            desktop_io._write_png(b"NOTPNG")


if __name__ == "__main__":
    unittest.main()
