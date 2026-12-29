"""Exercise the actual HTTP handler with in-memory requests and responses."""
from io import BytesIO
import json
from types import SimpleNamespace
from unittest.mock import patch

import bridge
import capability_broker as broker
import patch_lab
import projects
import test_v4


class ProjectApiTests(test_v4.Isolated):
    def setUp(self):
        super().setUp()
        root=self.home/"project"
        self.write(root/"a.py",b"x = 1\n")
        self.pid=projects.create(dict(root=str(root)))["id"]
        patch_lab.create(self.pid,"Private goal",[dict(path="a.py",before="1",after="2")])
        self.grant=broker.create_token("Pi","Project status",allowed_workspace=str(root))
        self.url=f"/v1/projects/{self.pid}/status"

    def get(self,token,*,addr="127.0.0.1",url=None):
        handler=bridge.Handler.__new__(bridge.Handler)
        handler.command="GET"
        handler.server=SimpleNamespace(server_port=12345,token="a"*64,serve_peers=True)
        handler.client_address=(addr,1000)
        handler.path=url or self.url
        handler.headers={"Host":"127.0.0.1:12345","Authorization":"Bearer "+token}
        handler.request_version="HTTP/1.1"
        handler.requestline=f"GET {handler.path} HTTP/1.1"
        handler.wfile=BytesIO()
        handler.do_GET()
        raw=handler.wfile.getvalue()
        return int(raw.split(b" ")[1]),json.loads(raw.split(b"\r\n\r\n")[1])

    def test_status_payload(self):
        for token in ("a"*64,self.grant["token"]):
            code,body=self.get(token)
            self.assertEqual(code,200)
            self.assertEqual(body["project"],self.pid)
            self.assertEqual(body["tasks"][0]["files"],["a.py"])
            for forbidden in ("Private goal","approval","x =","before","after","output"):
                self.assertNotIn(forbidden,str(body))

    def test_scope_and_revocation(self):
        self.assertEqual(self.get(broker.create_token("Old","Full Studio")["token"])[0],403)
        self.assertEqual(self.get(broker.create_token("Chat","Chat only")["token"])[0],403)
        self.assertEqual(self.get("a"*64,addr="192.168.1.2")[0],403)
        with patch.object(bridge.fleet,"allowed_peer_key",return_value=True):
            self.assertEqual(self.get("fleet")[0],403)
        self.assertEqual(self.get(self.grant["token"],url="/v1/projects/"+"0"*16+"/status")[0],404)
        broker.revoke_token(self.grant["grant"]["id"])
        self.assertEqual(self.get(self.grant["token"])[0],401)
