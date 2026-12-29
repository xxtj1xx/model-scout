"""Offline regression tests for Model Scout 6.0 features."""

import json
import os
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import bar_status
import bridge
import catalog
import conversation
import fleet
import inference
import inventory
import pipelines
import studio
import test_v4
import workloads

UID = test_v4.UID


class FleetTests(test_v4.Isolated):
    def test_private_ip_validation(self):
        for good in ("127.0.0.1", "10.0.0.5", "172.16.1.2", "192.168.1.42", "100.64.0.10", "100.101.202.5", "::1", "fd00::1"):
            self.assertTrue(fleet.valid_peer_host(good), good)
        for bad in ("8.8.8.8", "1.1.1.1", "93.184.216.34", "2001:4860:4860::8888"):
            with self.assertRaises(ValueError):
                fleet.valid_peer_host(bad)

    def test_loopback_fleet_status_probe_and_pull(self):
        self.managed()
        model = inventory.discover()[UID]
        # Start a local API server simulating a paired Fleet peer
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
        port = json.loads((bridge.files() / "endpoint.json").read_text())["port"]

        added = fleet.dispatch(dict(action="add", name="Desktop GPU", host="127.0.0.1", port=port))
        pid = added["added"]
        probed = fleet.dispatch(dict(action="probe"))
        peer = next(p for p in probed["peers"] if p["id"] == pid)
        self.assertTrue(peer["status"]["online"])
        self.assertTrue(any(m["key"] == UID for m in peer["status"]["models"]))

        # Test HTTP Range streaming via fleet blob endpoint
        conn, res = fleet._request(peer, "GET", f"/v1/fleet/blob/{UID}/0", headers={"Range": "bytes=0-15"})
        try:
            self.assertEqual(res.status, 206)
            self.assertEqual(len(res.read()), 16)
        finally:
            conn.close()

        # Test fleet:<pid> routing via conversation.reply
        with patch.object(fleet, "chat", return_value=dict(text="from peer", device="Fleet:Desktop GPU", title="M", key=UID, finish_reason="stop")):
            routed = conversation.reply(dict(messages=[test_v4.QUESTION], device=f"fleet:{pid}"), lambda _: None, None)
        self.assertEqual(routed["text"], "from peer")
        self.assertEqual(routed["device"], "Fleet:Desktop GPU")

        # Test verified SHA-256 LAN pull into Scout library
        import scout
        pulled = fleet.pull(pid, UID)
        self.assertIn(pulled["key"], scout.installed())
        self.assertEqual(len(scout.installed()[pulled["key"]]["files"]), len(model.parts))

        fleet.dispatch(dict(action="remove", id=pid))
        self.assertEqual(fleet.summary()["peers"], [])


class PipelineAndBarTests(test_v4.Isolated):
    def test_pipeline_execution_and_bar_pins(self):
        saved = pipelines.dispatch(dict(
            action="save",
            id="my-flow",
            title="Test Flow",
            showInBar=True,
            steps=[
                dict(kind="prompt", persona="Editor", template="Clean: {{input}}", maxTokens=128),
                dict(kind="prompt", persona="Assistant", template="Bullets: {{prev}}", maxTokens=128),
            ],
        ))
        self.assertTrue(any(p["id"] == "my-flow" for p in saved["pins"]))
        with patch.multiple(bar_status, cache=self.cache, state=self.cache), patch("builtins.print") as out:
            bar_status.main()
        snap = json.loads(out.call_args.args[0])
        self.assertTrue(any(p["id"] == "my-flow" for p in snap["pins"]))

        with patch.object(conversation, "reply", side_effect=[
            dict(text="Cleaned text", device="CPU", title="M"),
            dict(text="- Action 1", device="CPU", title="M"),
        ]):
            res = pipelines.dispatch(dict(action="run", id="my-flow", input="rough notes"))
        self.assertEqual(res["final"], "- Action 1")
        self.assertEqual(len(res["steps"]), 2)

        after = pipelines.dispatch(dict(action="delete", id="my-flow"))
        self.assertFalse(any(p["id"] == "my-flow" for p in after["pipelines"]))


class StudioTests(test_v4.Isolated):
    def test_ocr_and_media_yield(self):
        self.managed()
        img = self.home / "note.png"
        img.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 32)
        fake_model = inventory.Model("vis", "SmolVLM", "Scout", "vision", "GGUF", [])
        with patch.object(workloads, "request_api_yield") as yld, \
             patch.object(workloads, "reserve") as res, \
             patch.object(inference, "run", return_value=dict(text="# Heading")):
            res.return_value.__enter__.return_value = (fake_model, "GPU", "ok")
            res.return_value.__exit__.return_value = False
            out = studio.ocr(str(img))
        self.assertTrue(yld.called)
        self.assertEqual(out["text"], "# Heading")


if __name__ == "__main__":
    unittest.main()
