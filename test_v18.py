import os
from pathlib import Path
import signal
import subprocess
import time
from unittest.mock import patch
import test_v4
import activity
import volumes
import workloads
import work_queue as q
import work_store as store


class QueueTests(test_v4.Isolated):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.object(q,"VOLATILE",self.home/"ram"))
        self.enterContext(patch.object(q,"launch"))
        self.enterContext(patch.object(q,"_reason",return_value=""))

    def submit(self, **opts):
        return q.enqueue("batch",dict(prompts=["private one","private two"],**opts))

    def run_unit(self,job,leader):
        q.unit(job["id"])
        return "finished",""

    def test_dashboard_shows_only_live_work_and_safe_messages(self):
        self.managed()
        model=self.one()
        with workloads.reserve({model.key:model},dict(self.hw,mode="Eco"),"coding","CPU",model.key):
            active=activity.snapshot()["active"]
            self.assertEqual(active,[dict(key=model.key,profile="Eco",device="CPU",background=False)])
        self.assertEqual(activity.snapshot()["active"],[])
        uid=self.submit()
        self.assertEqual(activity.queue()["queued"],1)
        with q.database(True) as db:
            q._update(db,uid,"paused","Thermal ceiling reached")
        self.assertEqual(activity.queue()["reason"],"Thermal ceiling reached")
        with q.database(True) as db:
            q._update(db,uid,"failed","private one")
        self.assertNotIn("private",str(activity.snapshot()))
        self.assertEqual(activity.queue()["paused"],1)

    def test_drive_markers_and_detached_links(self):
        key="1"*16
        disk=self.home/"ssd"/".model-scout"/key
        disk.mkdir(parents=True)
        link=self.home/"Work/glimmer-laptop/ssd"
        link.parent.mkdir(parents=True)
        link.symlink_to(disk)
        volumes.switch(key,None,disk,self.home/"original")
        self.assertEqual(activity.drives(),dict(connected=1,missing=0,glimmer=True))
        disk.rename(disk.with_name("removed"))
        self.assertEqual(activity.drives(),dict(connected=0,missing=1,glimmer=False))
        self.assertFalse(disk.exists())

    def test_recovery_uses_atomic_receipt(self):
        uid=self.submit(persist=True)
        with q.database(True) as db:
            q._update(db,uid,"running")
        with patch.object(q,"_perform",side_effect=[dict(text="1"),dict(text="2")]) as perform:
            q.unit(uid)
            self.assertEqual(q.listing()[0]["status"],"interrupted")
            q.control(uid,"resume")
            with patch.object(q,"_run",side_effect=self.run_unit):
                q.drain()
        self.assertEqual(perform.call_count,2)
        self.assertEqual([r["text"] for r in q.details(uid)["outputs"]],["1","2"])
        self.assertFalse((q.payload_dir(q.details(uid))/"request.json").exists())
        q.control(uid,"forget")
        self.assertEqual(q.listing(),[])

    def test_sensitive_data_is_volatile_and_expiry_is_explicit(self):
        uid=self.submit()
        job=q.listing()[0]
        self.assertNotIn("private one",str(job))
        for file in store.root().rglob("*"):
            if file.is_file():
                self.assertNotIn(b"private one",file.read_bytes())
        q._remove(job)
        self.assertEqual(q.listing()[0]["status"],"expired")
        self.assertRaises(ValueError,q.control,uid,"resume")

    def test_order_pause_and_cancel(self):
        first=self.submit(priority=0)
        second=self.submit(priority=2)
        third=self.submit()
        q.control(third,"cancel")
        self.assertIsNone(q.payload_dir(q.details(third)))
        with patch.object(q,"_run",return_value=("paused","low")) as run:
            q.drain()
        self.assertEqual([r.args[0]["id"] for r in run.call_args_list],[second,first])
        self.assertTrue(all(j["status"] in ("paused","cancelled") for j in q.listing()))

    def test_silent_process_is_stopped(self):
        child=subprocess.Popen(["sleep","15"],start_new_session=True)
        try:
            q._halt(child)
            self.assertEqual(child.returncode,-signal.SIGTERM)
        finally:
            if child.poll() is None:
                child.kill()
                child.wait()

    def test_job_input_validation(self):
        for req in [dict(prompts=["x"],device="fleet:peer"),dict(prompts=["a"]*257),dict(prompts=[])]:
            self.assertRaises(ValueError,q.enqueue,"batch",req)
        self.assertRaises(ValueError,q.control,"../","forget")
