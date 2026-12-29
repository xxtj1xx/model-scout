"""Offline regression tests for Model Scout 5.0 features."""

import http.client
import json
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import arena
import bridge
import catalog
import conversation
import embeddings
import inference
import insights
import inventory
import knowledge
import npu_worker
import routing
import telemetry
import test_v4
import vitals
import workloads

GIB = 1024**3
UID = test_v4.UID
QUESTION = test_v4.QUESTION


class StreamingAndVoiceTests(test_v4.Isolated):
    def test_npu_worker_stream_mode(self):
        class FakeMetrics:
            def get_num_generated_tokens(self):
                return 3
            def get_ttft(self):
                return type("M", (), {"mean": 45.0})()
            def get_throughput(self):
                return type("M", (), {"mean": 22.5})()

        class FakeResult:
            texts = ["Hello world!"]
            perf_metrics = FakeMetrics()

        class FakePipe:
            def generate(self, prompt, max_new_tokens, do_sample, apply_chat_template, streamer):
                for tok in ("Hello ", "world", "!"):
                    streamer(tok)
                return FakeResult()

        out = []
        with patch("builtins.print", side_effect=lambda s, **kw: out.append(json.loads(s))):
            ans = npu_worker.generate_one(FakePipe(), "hi", 64, True)
        self.assertEqual(ans["text"], "Hello world!")
        self.assertEqual(ans["tps"], 22.5)
        self.assertEqual("".join(x["delta"] for x in out if "delta" in x), "Hello world!")

    def test_npu_stream_parses_deltas_and_result(self):
        self.managed()
        model = inventory.discover()[UID]
        model = inventory.Model(model.key, "Qwen3 4B", "Scout", "npu", "OpenVINO", model.parts, npu="4", verified=True)
        lines = [
            json.dumps({"delta": "Hel"}).encode() + b"\n",
            json.dumps({"delta": "lo"}).encode() + b"\n",
            json.dumps({"result": [[{"text": "Hello", "tps": 20.0, "tokens": 2}], 1.0, 512]}).encode() + b"\n",
        ]

        class FakeProc:
            returncode = 0
            stdin = type("S", (), {"write": lambda self, b: None, "close": lambda self: None})()
            stdout = iter(lines)
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def wait(self, timeout=None): return 0

        deltas = []
        with patch.object(inference.local_models, "runtime", return_value=("python3", {})), \
             patch.object(inference.local_models, "bundles", return_value={"4": {"sha": "abc"}}), \
             patch.object(inference.local_models, "location", return_value=self.home), \
             patch.object(inference, "owned_process", return_value=FakeProc()):
            res = inference.npu(model, [("hi", 32)], stream=deltas.append)
        self.assertEqual("".join(deltas), "Hello")
        self.assertEqual(res[0][0]["text"], "Hello")

    def test_voice_finish_stops_recording_early(self):
        self.managed()
        finish = catalog.state_dir() / "voice.finish"
        sent_signals = []

        class FakeProc:
            returncode = None
            calls = 0
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def poll(self):
                self.calls += 1
                if self.calls == 2:
                    finish.touch()
                return None
            def send_signal(self, sig):
                sent_signals.append(sig)
                self.returncode = 0
            def wait(self, timeout=None):
                return 0

        def fake_owned(cmd, env, **kw):
            Path(cmd[-1]).write_bytes(b"RIFF" + b"\x00" * 100)
            return FakeProc()

        fake_model = inventory.Model("whisper", "Whisper", "Pi", "transcribe", "GGML", [])
        with patch.object(workloads, "reserve") as res, \
             patch.object(inference, "owned_process", side_effect=fake_owned), \
             patch.object(inference, "run", return_value={"text": "hello scout"}):
            res.return_value.__enter__.return_value = (fake_model, "CPU", "ok")
            res.return_value.__exit__.return_value = False
            out = conversation.voice({"action": "listen", "seconds": 120}, lambda _: None)
        self.assertEqual(out["text"], "hello scout")
        self.assertTrue(sent_signals)
        self.assertFalse(finish.exists())


class TuningAndInsightsTests(test_v4.Isolated):
    def test_context_kv_and_speculative_flags(self):
        self.managed()
        model = inventory.discover()[UID]
        model = inventory.Model(model.key, "Qwen3-8B", "Scout", "text", "GGUF", model.parts, verified=True)
        draft = inventory.Model("draft1", "Qwen3-0.6B", "Scout", "text", "GGUF", model.parts, verified=True)
        hw = dict(
            native=dict(unix=False, cpu=True, gpu="Vulkan0", vision=True, batchThreads=True, poll=True, pollBatch=True, reasoning=True),
            sensors=dict(available=24 * GIB),
            total=32 * GIB,
            unified=True,
            mode="Balanced",
            threads=4,
            context=16384,
            kvCache="q8_0",
            speculative=True,
        )
        with tempfile.TemporaryDirectory() as tmp:
            cmd, _, _ = inference.server_command(model, "CPU", hw, Path(tmp), False, draft=draft)
        self.assertIn("--ctx-size", cmd)
        self.assertIn("16384", cmd)
        self.assertIn("--cache-type-k", cmd)
        self.assertIn("q8_0", cmd)
        self.assertIn("--model-draft", cmd)

    def test_draft_candidate_and_regressions(self):
        self.managed()
        pb = self.home / "big.gguf"
        ps = self.home / "small.gguf"
        pb.write_bytes(b"GGUF" + b"\x00" * 1000)
        ps.write_bytes(b"GGUF" + b"\x00" * 200)
        big = inventory.Model("big", "Qwen3-8B", "Scout", "text", "GGUF", [inventory.Part(pb, 1004)])
        small = inventory.Model("small", "Qwen3-0.6B", "Scout", "text", "GGUF", [inventory.Part(ps, 204)])
        other = inventory.Model("other", "Llama-1B", "Scout", "text", "GGUF", [inventory.Part(ps, 204)])
        self.assertEqual(insights.draft_candidate(big, {"big": big, "small": small, "other": other}).key, "small")

        records = [
            dict(signature="s1", device="GPU", mode="Balanced", setup="old", runtime="r1", key="k1", title="M", tps=50.0, correct=3),
            dict(signature="s1", device="GPU", mode="Balanced", setup="new", runtime="r2", key="k1", title="M", tps=35.0, correct=2),
        ]
        alerts = insights.regressions(records, {"stack": "new"})
        self.assertEqual(len(alerts), 1)
        self.assertEqual(alerts[0]["dropPercent"], 30.0)
        self.assertEqual(alerts[0]["qualityDrop"], 1)

    def test_warm_pool_keeps_cpu_and_gpu_separate(self):
        self.managed()
        pool = inference.WarmPool(idle_seconds=60)
        model = inventory.discover()[UID]
        hw = dict(mode="Balanced", context=4096, kvCache="f16", speculative=False,
                  sensors=dict(cpuTemp=50, gpuTemp=50, npuTemp=0), limit=85)
        dummy = type("P", (), {"poll": lambda self: None, "pid": os.getpid()})()
        for dev in ("CPU", "GPU"):
            slot = pool.slot(dev)
            slot.worker = dummy
            slot.device = dev
            slot.identity = (model.key, model.signature, dev, "Balanced", (4096, "f16", False, ()))
            slot.last_used = time.monotonic()
        hit_cpu, _ = pool.find({UID: model}, hw, UID, "CPU")
        hit_gpu, _ = pool.find({UID: model}, hw, UID, "GPU")
        self.assertEqual((hit_cpu, hit_gpu), ("CPU", "GPU"))
        pool.close()


class KnowledgeAndEmbeddingsTests(test_v4.Isolated):
    def test_embeddings_rerank_and_knowledge_collection(self):
        emb = embeddings.embed(["vulkan gpu acceleration", "banana smoothie recipe"], use_gguf=False)
        self.assertEqual(emb["backend"], "lexical")
        self.assertEqual(len(emb["vectors"]), 2)
        rr = embeddings.rerank("vulkan acceleration", ["banana smoothie", "intel vulkan gpu shader"], top_n=2, use_gguf=False)
        self.assertEqual(rr["results"][0]["index"], 1)

        docs = self.home / "docs"
        docs.mkdir()
        (docs / "gpu.md").write_text("Vulkan GPU acceleration enables local llama.cpp inference.\n\nUse Eco mode to stay cool.")
        (docs / "food.txt").write_text("Sourdough bread requires flour, water, salt, and fermentation time.")
        outside = self.home / "secret.txt"
        outside.write_text("TOP SECRET KEY")
        try:
            (docs / "escape.txt").symlink_to(outside)
        except OSError:
            pass

        created = knowledge.dispatch(dict(action="create", name="Notes", paths=[str(docs)]))
        cid = created["collection"]["id"]
        self.assertEqual(created["collection"]["files"], 2)  # symlink outside root skipped

        res = knowledge.dispatch(dict(action="search", id=cid, query="Vulkan inference", limit=2))
        self.assertTrue(res["sources"])
        self.assertIn("Vulkan", res["sources"][0]["text"])
        self.assertNotIn("SECRET", json.dumps(res))

        # Incremental reindex skips unchanged files
        reidx = knowledge.dispatch(dict(action="reindex", id=cid))
        self.assertEqual(reidx["collection"]["updated"], 0)

        deleted = knowledge.dispatch(dict(action="delete", id=cid))
        self.assertEqual(deleted["collections"], [])


class ApiV5Tests(test_v4.Isolated):
    def start(self):
        umask = os.umask(0o077)
        self.addCleanup(os.umask, umask)
        worker = threading.Thread(target=bridge.serve, daemon=True)
        worker.start()
        def finish():
            (bridge.files() / "stop").touch()
            worker.join(6)
        self.addCleanup(finish)
        limit = time.monotonic() + 5
        while not (bridge.files() / "endpoint.json").exists():
            self.assertLess(time.monotonic(), limit)
            time.sleep(0.01)
        self.port = json.loads((bridge.files() / "endpoint.json").read_text())["port"]
        self.key = (bridge.files() / "key").read_text()

    def call(self, method, path, body=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            c.request(method, path, None if body is None else json.dumps(body),
                      {"Authorization": "Bearer " + self.key, "Content-Type": "application/json"})
            r = c.getresponse()
            return r.status, r.read().decode()
        finally:
            c.close()

    def test_tools_response_format_and_endpoints(self):
        tools = [{"type": "function", "function": {"name": "read_file", "parameters": {"type": "object"}}}]
        req = bridge.parse(dict(
            messages=[
                dict(role="user", content="Read notes.md"),
                dict(role="assistant", content=None, tool_calls=[{"id": "call_1", "type": "function", "function": {"name": "read_file", "arguments": "{}"}}]),
                dict(role="tool", tool_call_id="call_1", content="Hello"),
            ],
            tools=tools,
            tool_choice="auto",
            response_format={"type": "json_object"},
        ))
        self.assertEqual(len(req["raw_messages"]), 3)
        self.assertEqual(req["tools"][0]["function"]["name"], "read_file")
        self.assertEqual(req["response_format"]["type"], "json_object")

        self.start()
        code, raw = self.call("POST", "/v1/embeddings", dict(input=["hello", "world"], use_gguf=False))
        self.assertEqual(code, 200)
        self.assertEqual(len(json.loads(raw)["data"]), 2)

        code, raw = self.call("POST", "/v1/rerank", dict(query="hello", documents=["bye", "hello there"], use_gguf=False))
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(raw)["results"][0]["index"], 1)

        tc_reply = dict(
            text="",
            finish_reason="tool_calls",
            tool_calls=[{"id": "c1", "type": "function", "function": {"name": "read_file", "arguments": "{}"}}],
        )
        with patch.object(conversation, "reply", return_value=tc_reply):
            code, raw = self.call("POST", "/v1/chat/completions", dict(messages=[QUESTION], tools=tools))
        self.assertEqual(code, 200)
        choice = json.loads(raw)["choices"][0]
        self.assertEqual(choice["finish_reason"], "tool_calls")
        self.assertEqual(choice["message"]["tool_calls"][0]["function"]["name"], "read_file")


class CustomArenaSuiteTests(test_v4.Isolated):
    def test_custom_suite_save_check_and_delete(self):
        rep = arena.dispatch(dict(
            action="save-suite",
            id="my-json-eval",
            name="JSON Eval",
            questions=[
                dict(prompt="Return JSON with ok true", expected="ok", check="json"),
                dict(prompt="Say hello world", expected="hello", check="contains"),
            ],
        ), lambda _: None)
        self.assertIn("my-json-eval", rep["suites"])
        self.assertTrue(arena.check('{"ok": true}', dict(check="json", expected="ok")))
        self.assertTrue(arena.check("Hello World!", dict(check="contains", expected="hello")))
        self.assertTrue(arena.check("port=8080", dict(check="regex", expected=r"port=\d+")))
        self.assertFalse(arena.check("not json", dict(check="json", expected="ok")))
        rep2 = arena.dispatch(dict(action="delete-suite", id="my-json-eval"), lambda _: None)
        self.assertNotIn("my-json-eval", rep2["suites"])


if __name__ == "__main__":
    unittest.main()
