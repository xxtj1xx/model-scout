"""Offline regression tests for Model Scout 9.0 features."""

import http.client
import json
import os
import threading
import time
import unittest
from unittest.mock import patch

import bridge
import catalog
import conversation
import council
import inventory
import observability
import smart_router
import test_v4
import vitals

UID = test_v4.UID


class SmartRouterTests(test_v4.Isolated):
    def test_complexity_classification(self):
        self.assertEqual(smart_router.classify([dict(role="user", content="Summarize this paragraph.")])["tier"], "fast")
        self.assertEqual(smart_router.classify([dict(role="user", content="def foo(x):\n    return x + 1\nDebug this function")])["goal"], "coding")
        self.assertEqual(smart_router.classify([dict(role="user", content="Compare the trade-offs and prove why option A wins step by step.")])["goal"], "reasoning")
        self.assertEqual(smart_router.classify([dict(role="user", content="What is in this photo?")], image="/tmp/a.png")["goal"], "vision")
        self.assertEqual(smart_router.classify([dict(role="user", content="Call tool")], tools=[{"type": "function"}])["tier"], "heavy")


class CouncilTests(test_v4.Isolated):
    def test_council_judge_verify_and_consensus(self):
        self.managed()
        m1 = inventory.discover()[UID]
        m2 = inventory.Model("m2", "Model Two", "Scout", "text", "GGUF", m1.parts, verified=True)
        hw = dict(mode="Balanced", sensors=dict(cpuTemp=50, gpuTemp=50, npuTemp=0), limit=85)
        with patch.object(inventory, "discover", return_value={UID: m1, "m2": m2}), \
             patch.object(council.telemetry, "overview", return_value=hw), \
             patch.object(council.vitals, "cooldown") as cd, \
             patch.object(conversation, "reply", side_effect=[
                 dict(text="Answer: 42", title="M1", device="GPU", tps=20.0),
                 dict(text="Answer: 42", title="M2", device="CPU", tps=15.0),
             ]):
            res = council.run_council(dict(prompt="Meaning?", mode="consensus", picks=[dict(key=UID, device="GPU"), dict(key="m2", device="CPU")]))
        self.assertEqual(res["agreement"], "unanimous")
        self.assertEqual(cd.call_count, 1)

        with patch.object(inventory, "discover", return_value={UID: m1, "m2": m2}), \
             patch.object(council.telemetry, "overview", return_value=hw), \
             patch.object(council.vitals, "cooldown"), \
             patch.object(conversation, "reply", side_effect=[
                 dict(text="Draft A", title="M1", device="GPU", tps=20.0),
                 dict(text="Draft B", title="M2", device="CPU", tps=15.0),
                 dict(text="Synthesized best answer", title="M1", device="GPU", tps=20.0),
             ]):
            res = council.run_council(dict(prompt="Explain X", mode="judge", picks=[dict(key=UID, device="GPU"), dict(key="m2", device="CPU")]))
        self.assertEqual(res["final"], "Synthesized best answer")

    def test_api_smart_and_council_models(self):
        self.assertTrue(bridge.parse(dict(model="smart", messages=[test_v4.QUESTION]))["smart"])
        self.assertTrue(bridge.parse(dict(model="council", messages=[test_v4.QUESTION]))["_council"])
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
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        try:
            c.request("GET", "/v1/models", headers={"Authorization": "Bearer " + key})
            ids = [m["id"] for m in json.loads(c.getresponse().read().decode())["data"]]
        finally:
            c.close()
        self.assertIn("smart", ids)
        self.assertIn("council", ids)


class ObservabilityTests(test_v4.Isolated):
    def test_opt_in_content_free_metrics_and_wipe_on_disable(self):
        self.assertFalse(observability.record(surface="chat", model_title="M", tps=10.0))
        vitals.change("observability", "on")
        self.assertTrue(observability.record(surface="chat", model_title="M", device="GPU", ttft_ms=120, tps=30.0, tokens=100, seconds=2.0, watts=10.0, warm=True))
        self.assertTrue(observability.record(surface="chat", model_title="M", device="GPU", ttft_ms=320, tps=20.0, tokens=50, seconds=1.0, watts=10.0, warm=False))
        sum_data = observability.summary()
        self.assertEqual(sum_data["totalRuns"], 2)
        self.assertEqual(sum_data["totalTokens"], 150)
        self.assertEqual(sum_data["warmRate"], 50.0)
        self.assertGreater(sum_data["estimatedWh"], 0.0)
        raw = (catalog.state_dir() / "metrics.json").read_text()
        self.assertNotIn("prompt", raw.lower())
        vitals.change("observability", "off")
        self.assertFalse((catalog.state_dir() / "metrics.json").exists())


if __name__ == "__main__":
    unittest.main()
