"""Offline regression tests for Model Scout 13.0 features."""

from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import threading
import time
import unittest
from unittest.mock import MagicMock, patch

import bridge
import fleet
import fleet_cluster
import test_v4


def _make_peer_server(key, *, temp=52, fail_chat=False, delay=0.22, tag="peer"):
    class PeerHandler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def _send(self, obj, code=200):
            raw = json.dumps(obj).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self):
            if self.headers.get("Authorization") != f"Bearer {key}":
                return self._send({"error": "auth"}, 401)
            if self.path == "/v1/fleet/status":
                return self._send({"online": True, "cpuTemp": temp, "gpuTemp": temp, "gpuFree": 8 * 1024**3, "available": 16 * 1024**3})
            return self._send({"error": "nf"}, 404)

        def do_POST(self):
            if self.headers.get("Authorization") != f"Bearer {key}":
                return self._send({"error": "auth"}, 401)
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length))
            if self.path == "/v1/chat/completions":
                if fail_chat:
                    return self._send({"error": {"message": "overloaded"}}, 503)
                time.sleep(delay)
                prompt = body["messages"][-1]["content"]
                return self._send({"choices": [{"finish_reason": "stop", "message": {"content": f"{tag}:{prompt}"}}]})
            return self._send({"error": "nf"}, 404)

    srv = HTTPServer(("127.0.0.1", 0), PeerHandler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    return srv, t


class FleetClusterTests(test_v4.Isolated):
    def test_parallel_fanout_and_failover(self):
        k1 = "1" * 64
        k2 = "2" * 64
        s1, t1 = _make_peer_server(k1, temp=50, delay=0.25, tag="p1")
        s2, t2 = _make_peer_server(k2, temp=50, delay=0.25, tag="p2")
        try:
            p1 = fleet.dispatch(dict(action="add", name="One", host="127.0.0.1", port=s1.server_port, key=k1))
            p2 = fleet.dispatch(dict(action="add", name="Two", host="127.0.0.1", port=s2.server_port, key=k2))

            res = fleet_cluster.fanout_prompts(["alpha", "beta"], include_local=False)
            self.assertTrue(res["parallel"])
            self.assertEqual([r["text"] for r in res["results"]], ["p1:alpha", "p2:beta"])
            self.assertLess(res["elapsedSeconds"], 0.45)
        finally:
            s1.shutdown()
            s2.shutdown()
            s1.server_close()
            s2.server_close()
            t1.join(timeout=2)
            t2.join(timeout=2)

        # Failover from HTTP 503 peer 1 -> healthy peer 2 -> local fallback
        sf1, tf1 = _make_peer_server(k1, temp=50, fail_chat=True, tag="bad")
        sf2, tf2 = _make_peer_server(k2, temp=50, delay=0.01, tag="good")
        try:
            p1 = fleet.dispatch(dict(action="add", name="Bad", host="127.0.0.1", port=sf1.server_port, key=k1))
            p2 = fleet.dispatch(dict(action="add", name="Good", host="127.0.0.1", port=sf2.server_port, key=k2))

            out = fleet_cluster.execute_with_failover(
                [{"role": "user", "content": "hi"}],
                preferred_peer=p1["added"],
                _candidates=[p2["added"]],
            )
            self.assertEqual(out["text"], "good:hi")
            self.assertEqual(out["failoverCount"], 1)
            self.assertEqual(out["attempts"][0]["target"], p1["added"])
        finally:
            sf1.shutdown()
            sf2.shutdown()
            sf1.server_close()
            sf2.server_close()
            tf1.join(timeout=2)
            tf2.join(timeout=2)

    def test_prewarm_endpoint_and_rpc_split_planner(self):
        token = "a" * 64
        srv = bridge.LocalServer(("127.0.0.1", 0), bridge.Handler)
        srv.token = token
        srv.warm = MagicMock()
        srv.serve_peers = False
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            import http.client

            with patch.object(
                fleet_cluster,
                "prewarm_local",
                return_value=dict(ok=True, model="m1", title="Test M1", device="GPU", warm=True, loadSeconds=0.4),
            ):
                conn = http.client.HTTPConnection("127.0.0.1", srv.server_port, timeout=5)
                conn.request(
                    "POST",
                    "/v1/fleet/prewarm",
                    json.dumps({"model": "m1", "device": "GPU"}),
                    {"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
                )
                resp = conn.getresponse()
                data = json.loads(resp.read())
                conn.close()
            self.assertEqual(resp.status, 200)
            self.assertTrue(data["warm"])
            self.assertEqual(data["model"], "m1")
        finally:
            srv.shutdown()
            srv.server_close()
            t.join(timeout=2)

        plan = fleet_cluster.rpc_plan(
            model_bytes=12 * 1024**3,
            local_vram=8 * 1024**3,
            peers=[{"host": "100.64.0.9", "status": {"online": True, "gpuFree": 8 * 1024**3}}],
            rpc_port=50052,
        )
        self.assertTrue(plan["fitsCluster"])
        self.assertEqual(plan["tensorSplit"], [0.5, 0.5])
        self.assertIn("--rpc", plan["flags"])

        with self.assertRaises(ValueError):
            fleet_cluster.rpc_plan(
                model_bytes=8 * 1024**3,
                local_vram=8 * 1024**3,
                peers=[{"host": "8.8.8.8", "status": {"online": True, "gpuFree": 8 * 1024**3}}],
            )


if __name__ == "__main__":
    unittest.main()
