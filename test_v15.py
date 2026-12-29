"""Offline regression tests for Model Scout 15.0 features."""

import http.client
import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import bridge
import capability_broker
import catalog
import conversation
import doctor
import graph_rag
import knowledge
import swarm_local
import test_v4


class GraphRagTests(test_v4.Isolated):
    def test_symbol_graph_1hop_expansion(self):
        with tempfile.TemporaryDirectory(dir=str(Path.home())) as tmp:
            ws = Path(tmp)
            (ws / "auth.py").write_text(
                "class TokenVerifier:\n"
                "    def check_digest(self, raw):\n"
                "        return raw == 'ok'\n"
            )
            (ws / "api.py").write_text(
                "from auth import TokenVerifier\n"
                "def handle_request(hdr):\n"
                "    return TokenVerifier().check_digest(hdr)\n"
            )
            created = knowledge.dispatch(dict(action="create", name="CodeGraph", paths=[str(ws)]))
            cid = created["collection"]["id"]
            stats = graph_rag.graph_stats(cid)
            self.assertGreater(stats["entities"], 0)
            self.assertGreater(stats["edges"], 0)

            res = graph_rag.graph_search(cid, "handle_request hdr", limit=4, hops=1)
            names = [s["name"] for s in res["sources"]]
            self.assertIn("api.py", names)
            self.assertIn("auth.py", names)


class SwarmLocalTests(test_v4.Isolated):
    def test_composed_prompts_accept_long_evidence_without_memory(self):
        text = "evidence " * 900
        messages, _, _ = conversation.prepare(dict(_composed=True, useMemory=False, messages=[dict(role="user", content=text)]))
        self.assertEqual(messages[-1]["content"], text.strip())

    def test_verifier_requires_explicit_verdict(self):
        for reply in ("", "Unable to verify", "VERDICT: approved?"):
            self.assertEqual(swarm_local._verdict(reply), "unverified")
        self.assertEqual(swarm_local._verdict("Verdict: REVISED\nCorrection"), "revised")

    def test_three_role_swarm_in_bwrap_workspace(self):
        with tempfile.TemporaryDirectory(dir=str(Path.home())) as tmp:
            ws = Path(tmp)
            (ws / "main.py").write_text("def greet():\n    return 'hello'\n")

            fake_model = MagicMock()
            fake_model.key = "m1"
            fake_model.title = "Coder"
            fake_model.complete = True
            fake_model.fmt = "GGUF"
            fake_ranked = [{"key": "m1", "device": "GPU"}]
            replies = [
                dict(text="- Found main.py with greet()", title="NPU 4B", device="NPU", tokens=12),
                dict(text="Keep greet() returning 'hello'", title="Coder", device="GPU", tokens=18),
                dict(text="VERDICT: approved\nFinal answer: greet() looks clean.", title="Verifier", device="GPU", tokens=20),
            ]
            with (
                patch.object(swarm_local.inventory, "discover", return_value={"m1": fake_model}),
                patch.object(swarm_local.telemetry, "overview", return_value={"mode": "Balanced", "sensors": {"cpuTemp": 52, "unplugged": False}}),
                patch.object(swarm_local.routing, "options", return_value={"m1": []}),
                patch.object(swarm_local.routing, "ranked", return_value=fake_ranked),
                patch.object(swarm_local.vitals, "cooldown"),
                patch.object(conversation, "reply", side_effect=replies),
            ):
                out = swarm_local.run_swarm(dict(prompt="Audit main.py", workspace=str(ws)))
            self.assertEqual(out["verdict"], "approved")
            self.assertEqual([r["role"] for r in out["roles"]], ["Researcher", "Builder", "Verifier"])
            self.assertGreaterEqual(out["steps"], 4)


class CapabilityBrokerTests(test_v4.Isolated):
    def test_agent_permissions(self):
        check = capability_broker.check_payload_policy
        agent = dict(scopes=capability_broker.SCOPE_PRESETS["Agent (Read-only)"])
        full = dict(scopes=capability_broker.SCOPE_PRESETS["Full Studio"])
        write = dict(method="tools/call", params=dict(name="scout_memory_remember"))
        self.assertEqual(check(agent, "/v1/mcp", write)[1], 403)
        self.assertEqual(check(full, "/v1/mcp", write)[1], 200)
        self.assertEqual(check(dict(scopes=["tools"]), "/v1/responses", dict(collection="notes"))[1], 403)
        self.assertEqual(check(dict(scopes=["swarm"]), "/v1/swarm", dict(useMemory=True))[1], 403)
        for invalid in (dict(method=12), dict(method="tools/call", params=["x"])):
            self.assertIn("error", bridge.mcp_bridge.handle_rpc(dict(invalid, id=1)))

    def test_scoped_tokens_rate_limit_workspace_confinement_and_doctor(self):
        with tempfile.TemporaryDirectory(dir=str(Path.home())) as tmp:
            proj_a = Path(tmp) / "projA"
            proj_b = Path(tmp) / "projB"
            proj_a.mkdir()
            proj_b.mkdir()
            (proj_a / "a.py").write_text("x = 1\n")
            (proj_b / "b.py").write_text("y = 2\n")

            emb_tok = capability_broker.create_token("Embed Script", ["embeddings"], rate_per_minute=2)
            raw_emb = emb_tok["token"]
            ws_tok = capability_broker.create_token(
                "Agent A", ["tools", "workspace"], rate_per_minute=10, allowed_workspace=str(proj_a)
            )
            raw_ws = ws_tok["token"]

            # broker.json MUST never store plaintext ms_cap_ tokens
            broker_file = catalog.state_dir() / "broker.json"
            self.assertEqual(broker_file.stat().st_mode & 0o777, 0o600)
            broker_raw = broker_file.read_text()
            self.assertNotIn(raw_emb, broker_raw)
            self.assertNotIn(raw_ws, broker_raw)
            self.assertNotIn(raw_emb[13:], broker_raw)
            self.assertNotIn(raw_ws[13:], broker_raw)

            # Doctor passes 8/8 with hashed tokens
            doc = doctor.run_doctor(live=False)
            self.assertEqual(len(doc["checks"]), 8)
            self.assertTrue(doc["ok"], doc["checks"])

            srv = bridge.LocalServer(("127.0.0.1", 0), bridge.Handler)
            srv.token = "f" * 64
            srv.warm = None
            srv.serve_peers = False
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            try:
                def call(method, path, token, payload=None):
                    conn = http.client.HTTPConnection("127.0.0.1", srv.server_port, timeout=5)
                    hdrs = {"Authorization": f"Bearer {token}"}
                    body = None
                    if payload is not None:
                        hdrs["Content-Type"] = "application/json"
                        body = json.dumps(payload)
                    conn.request(method, path, body, hdrs)
                    resp = conn.getresponse()
                    data = json.loads(resp.read())
                    conn.close()
                    return resp.status, data

                # Embeddings-only token: 200 on embeddings, 403 on chat, 429 on 3rd call
                with patch.object(bridge.embeddings, "embed", return_value=dict(vectors=[[1.0, 0.0]], model="lex", backend="lexical")):
                    s1, _ = call("POST", "/v1/embeddings", raw_emb, {"input": ["hi"], "use_gguf": False})
                    s2, _ = call("POST", "/v1/embeddings", raw_emb, {"input": ["hi"], "use_gguf": False})
                    s3, _ = call("POST", "/v1/embeddings", raw_emb, {"input": ["hi"], "use_gguf": False})
                self.assertEqual(s1, 200)
                self.assertEqual(s2, 200)
                self.assertEqual(call("POST", "/v1/responses", raw_ws, [1])[0], 400)
                self.assertEqual(s3, 429)

                s_chat, _ = call("POST", "/v1/chat/completions", raw_emb, {"messages": [{"role": "user", "content": "hi"}]})
                self.assertEqual(s_chat, 403)

                # Workspace-confined token: allowed for projA, forbidden for projB
                with patch.object(bridge.agent_loop, "run_agent", return_value=dict(answer="ok", steps=[], model="m", device="CPU")):
                    sa, _ = call("POST", "/v1/responses", raw_ws, {"prompt": "hi", "workspace": str(proj_a)})
                sb, _ = call("POST", "/v1/responses", raw_ws, {"prompt": "hi", "workspace": str(proj_b)})
                self.assertEqual(sa, 200)
                self.assertEqual(sb, 403)

                # Revoking invalidates immediately (401)
                capability_broker.revoke_token(ws_tok["grant"]["id"])
                sr, _ = call("POST", "/v1/responses", raw_ws, {"prompt": "hi", "workspace": str(proj_a)})
                self.assertEqual(sr, 401)
            finally:
                srv.shutdown()
                srv.server_close()
                t.join(timeout=2)


if __name__ == "__main__":
    unittest.main()
