"""Offline regression tests for Model Scout 7.0 features."""

import json
import os
import struct
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import adapters
import advisor
import catalog
import inference
import inventory
import jobs
import test_v4
import workloads

GIB = 1024**3
UID = test_v4.UID


def write_fake_gguf(path, version=3, extra=b""):
    path.write_bytes(b"GGUF" + struct.pack("<I", version) + b"\x00" * 64 + extra)


class AdapterTests(test_v4.Isolated):
    def test_import_bind_resolve_lora_scaled_and_recipe(self):
        self.managed()
        lora = self.home / "style-lora.gguf"
        write_fake_gguf(lora, version=3, extra=b"lora")
        bad = self.home / "bad.gguf"
        bad.write_bytes(b"NOTG" + b"\x00" * 64)
        with self.assertRaises(ValueError):
            adapters.import_adapter(str(bad), "Bad")

        imp = adapters.import_adapter(str(lora), "Style LoRA", base_family="")
        aid = imp["adapter"]["id"]
        self.assertTrue(imp["adapters"][0]["present"])

        bound = adapters.bind("persona", "Developer", [{"id": aid, "scale": 0.75}])
        self.assertEqual(bound["bindings"]["persona:Developer"][0]["scale"], 0.75)

        model = inventory.discover()[UID]
        resolved = adapters.resolve(model, persona="Developer")
        self.assertEqual(len(resolved), 1)
        self.assertEqual(resolved[0][1], 0.75)

        hw = dict(
            native=dict(unix=False, cpu=True, gpu="Vulkan0", vision=True, batchThreads=True, poll=True, pollBatch=True, reasoning=True),
            sensors=dict(available=24 * GIB),
            total=32 * GIB,
            unified=True,
            mode="Balanced",
            threads=4,
            context=4096,
            kvCache="f16",
            speculative=False,
        )
        with tempfile.TemporaryDirectory() as tmp:
            cmd, _, _ = inference.server_command(model, "CPU", hw, Path(tmp), False, adapters=resolved)
        self.assertIn("--lora-scaled", cmd)
        idx = cmd.index("--lora-scaled")
        self.assertTrue(cmd[idx + 1].endswith(":0.75"))

        # WarmLlama identity must invalidate when adapters change
        w = inference.WarmLlama()
        w.worker = type("P", (), {"poll": lambda self: None, "pid": os.getpid()})()
        w.identity = (model.key, model.signature, "CPU", "Balanced", (4096, "f16", False, ()))
        self.assertFalse(w.matches({UID: model}, dict(hw, sensors=dict(cpuTemp=50, gpuTemp=50, npuTemp=0), limit=85), UID, "CPU", adapters=resolved))

        # Dataset curation & offline Podman recipe export
        chat_id = "abcdef0123456789"
        chats = catalog.state_dir() / "chats"
        chats.mkdir(parents=True, exist_ok=True)
        catalog.save(chats / f"{chat_id}.json", dict(
            title="Pair session",
            at=int(time.time()),
            persona="Developer",
            system="Be concise.",
            messages=[dict(role="user", content="Hi"), dict(role="assistant", content="Hello!")],
        ))
        cur = adapters.curate_dataset("my-dev", [chat_id])
        self.assertEqual(cur["examples"], 1)
        rec = adapters.export_finetune_recipe("my-dev", UID)
        recipe_path = catalog.state_dir() / "datasets" / "my-dev-recipe.sh"
        self.assertIn("--network=none", recipe_path.read_text())
        self.assertIn(rec["dataset"], "my-dev")

        after = adapters.remove_adapter(aid)
        self.assertEqual(after["adapters"], [])
        self.assertEqual(after["bindings"], {})


class SandboxJobTests(test_v4.Isolated):
    def test_real_bwrap_sandbox_isolates_home_and_governance_pauses(self):
        # Create a workspace subdir inside real HOME for strict validate_workspace() check
        real_home = Path.home()
        with tempfile.TemporaryDirectory(dir=real_home, prefix=".scout-test-ws-") as ws_str:
            ws = Path(ws_str)
            (ws / "app.py").write_text("def greet():\n    return 'hi'\n")
            with patch.object(catalog, "DATA", self.home / "data"), \
                 patch.object(catalog, "CACHE", self.cache):
                snap = jobs.sandbox_exec(str(ws), max_files=4)
            self.assertEqual(snap["sandbox"], "bwrap")
            self.assertFalse(snap["home_visible"])
            self.assertEqual(snap["items"][0]["path"], "/workspace/app.py")

            # Reject HOME itself and ~/.ssh
            with self.assertRaises(ValueError):
                jobs.validate_workspace(str(real_home))
            with self.assertRaises(ValueError):
                jobs.validate_workspace(str(real_home / ".ssh"))

            # Governance checks: low battery, high temp, and cancel flag
            created = jobs.dispatch(dict(action="create", kind="repo-audit", title="Audit", workspace=str(ws), minBattery=30, maxTemp=78))
            jid = created["job"]["id"]

            low_batt = dict(sensors=dict(unplugged=True, battery=15, cpuTemp=50, gpuTemp=50, npuTemp=0))
            st, reason = jobs.check_governance(jid, created["job"], hw=low_batt)
            self.assertEqual(st, "paused")
            self.assertIn("battery", reason.lower())

            hot_hw = dict(sensors=dict(unplugged=False, battery=90, cpuTemp=82, gpuTemp=50, npuTemp=0))
            st, reason = jobs.check_governance(jid, created["job"], hw=hot_hw)
            self.assertEqual(st, "paused")
            self.assertIn("thermal", reason.lower())

            jobs.dispatch(dict(action="cancel", id=jid))
            cool_hw = dict(sensors=dict(unplugged=False, battery=90, cpuTemp=50, gpuTemp=50, npuTemp=0))
            st, _ = jobs.check_governance(jid, created["job"], hw=cool_hw)
            self.assertEqual(st, "cancelled")

            # Run job paused gracefully on thermal ceiling with sanitized audit trail
            with patch.object(jobs.telemetry, "overview", return_value=hot_hw):
                ran = jobs.dispatch(dict(action="run", id=jid))
            self.assertEqual(ran["job"]["status"], "paused")
            self.assertTrue(ran["job"]["audit"])
            self.assertNotIn(str(real_home), json.dumps(ran["job"]["audit"]))

            jobs.dispatch(dict(action="delete", id=jid))


class AdvisorTests(test_v4.Isolated):
    def test_advisor_recommends_smaller_high_retention_quant(self):
        self.managed()
        big_p = self.home / "big.gguf"
        small_p = self.home / "small.gguf"
        write_fake_gguf(big_p, extra=b"0" * 4000)
        write_fake_gguf(small_p, extra=b"0" * 1000)
        big = inventory.Model(UID, "Model Q8", "Scout", "text", "GGUF", [inventory.Part(big_p, big_p.stat().st_size)], quant="Q8_0", uid=UID)
        small = inventory.Model("small1", "Model Q4", "Scout", "text", "GGUF", [inventory.Part(small_p, small_p.stat().st_size)], quant="Q4_K_M")
        rows = [
            dict(key=UID, suite="coding", quality=100, tps=20.0, watts=18.0, device="GPU"),
            dict(key="small1", suite="coding", quality=100, tps=38.0, watts=12.0, device="GPU"),
        ]
        with patch.object(inventory, "discover", return_value={UID: big, "small1": small}):
            res = advisor.analyze([UID, "small1"], suite="coding", rows=rows)
        self.assertEqual(res["baselineKey"], UID)
        self.assertEqual(res["recommendedKey"], "small1")
        self.assertEqual(res["reclaimableBytes"], big.size)
        small_row = next(c for c in res["comparisons"] if c["key"] == "small1")
        self.assertEqual(small_row["qualityRetention"], 100.0)
        self.assertEqual(small_row["speedRatio"], 1.9)


class LiveQuirkFixTests(test_v4.Isolated):
    def test_inline_tool_call_extraction(self):
        tools = [{"type": "function", "function": {"name": "get_temp", "parameters": {"type": "object"}}}]
        # qwen2.5-coder XML style
        qwen = '```xml\n<response>\n  <function_call>\n    {"name": "get_temp", "arguments": {"device": "CPU"}}\n  </function_call>\n</response>\n```'
        calls, cleaned = inference.extract_inline_tool_calls(qwen, tools)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["function"]["name"], "get_temp")
        self.assertEqual(json.loads(calls[0]["function"]["arguments"]), {"device": "CPU"})
        self.assertEqual(cleaned, "")

        # Hammer2.1 fenced JSON array style
        hammer = '```\n[{"name": "get_temp", "arguments": {"device": "GPU"}}]\n```'
        calls, cleaned = inference.extract_inline_tool_calls(hammer, tools)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["function"]["name"], "get_temp")
        self.assertEqual(json.loads(calls[0]["function"]["arguments"]), {"device": "GPU"})
        self.assertEqual(cleaned, "")

        # Bare JSON object style
        bare = '{"name": "get_temp", "arguments": {"device": "NPU"}}'
        calls, cleaned = inference.extract_inline_tool_calls(bare, tools)
        self.assertEqual(len(calls), 1)
        self.assertEqual(cleaned, "")

        # Unknown tool name must NOT be extracted
        unknown = '{"name": "rm_rf", "arguments": {}}'
        calls, cleaned = inference.extract_inline_tool_calls(unknown, tools)
        self.assertEqual(calls, [])
        self.assertEqual(cleaned, unknown)

    def test_npu_short_stream_tps_not_spiking(self):
        import npu_worker
        class FakePipe:
            def generate(self, prompt, max_new_tokens, do_sample, apply_chat_template, streamer):
                streamer("Ready")
                streamer(".")
                return "Ready."
        with patch("builtins.print"):
            res = npu_worker.generate_one(FakePipe(), "hi", 12, True)
        self.assertEqual(res["text"], "Ready.")
        self.assertLess(res["tps"], 200.0)

    def test_curate_all_saved_chats_when_ids_empty(self):
        chat_id = "1122334455667788"
        chats = catalog.state_dir() / "chats"
        chats.mkdir(parents=True, exist_ok=True)
        catalog.save(chats / f"{chat_id}.json", dict(
            title="Auto curate",
            at=int(time.time()),
            persona="Assistant",
            system="",
            messages=[dict(role="user", content="Ping"), dict(role="assistant", content="Pong")],
        ))
        cur = adapters.curate_dataset("auto-ds", [])
        self.assertEqual(cur["examples"], 1)


if __name__ == "__main__":
    unittest.main()
