from unittest.mock import patch

import patch_lab
import projects
import sandbox_checks
import test_v4


class ReviewTests(test_v4.Isolated):
    def setUp(self):
        super().setUp()
        root = self.home / "project"
        self.source = self.write(root / "calc.py", b"value = 1\n")
        self.other = self.write(root / "other.py", b"name = 'old'\n")
        self.write(root / "test_calc.py", b"""import unittest, calc
class Calc(unittest.TestCase):
    def test_value(self):
        self.assertEqual(calc.value, 2)
""")
        self.uid = projects.create(dict(root=str(root)))["id"]
        self.key = patch_lab.create(self.uid, "Fix value", [
            dict(path="calc.py", before="1", after="2"),
            dict(path="other.py", before="old", after="new"),
        ])["id"]
        self.paths = ["calc.py"]

    def checked(self):
        with patch.object(sandbox_checks, "_check", return_value=dict(passed=True)):
            return patch_lab.check(self.uid, self.key, self.paths, "Python tests")["approval"]

    def test_selection_and_undo(self):
        token = self.checked()
        apply = patch_lab.apply
        with self.assertRaises(ValueError):
            apply(self.uid, self.key, self.paths, token, False)
        with self.assertRaises(ValueError):
            apply(self.uid, self.key, ["other.py"], token, True)
        result = apply(self.uid, self.key, self.paths, token, True)
        self.assertEqual(self.source.read_text(), "value = 2\n")
        self.assertEqual(self.other.read_text(), "name = 'old'\n")
        self.other.write_text("name = 'mine'\n")
        apply(self.uid, self.key, self.paths, result["approval"], True, undo=True)
        self.assertEqual(self.source.read_text(), "value = 1\n")
        self.assertEqual(self.other.read_text(), "name = 'mine'\n")

    def test_concurrent_edit(self):
        token = self.checked()
        self.source.write_text("value = 3\n")
        with self.assertRaises(ValueError):
            patch_lab.apply(self.uid, self.key, self.paths, token, True)
        self.assertEqual(self.source.read_text(), "value = 3\n")

    def test_handoff_excludes_source_tokens_and_logs(self):
        with patch.object(sandbox_checks,"_check",return_value=dict(passed=True,output="Private log",executed=2)):
            rec=patch_lab.check(self.uid,self.key,self.paths,"Python tests")
        output=patch_lab.dispatch(dict(action="handoff",project=self.uid,id=self.key))
        self.assertIn("Checked selection · calc.py",output["summary"])
        self.assertIn("Excluded · other.py",output["summary"])
        self.assertIn("2 tests run",output["summary"])
        self.assertEqual(output["title"],"Fix value")
        for sensitive in ("value = 1","Private log",rec["approval"],"Fix value",str(self.home)):
            self.assertNotIn(sensitive,output["summary"])
        self.source.write_text("value = 4\n")
        self.assertIn("Run checks again",patch_lab.handoff(self.uid,self.key)["summary"])

    def test_failed_check_blocks_apply(self):
        with patch.object(sandbox_checks, "_check", return_value=dict(passed=False)):
            result = patch_lab.check(self.uid, self.key, self.paths, "Python tests")
        self.assertEqual(result["status"], "failed")
        self.assertFalse(result["approval"])
        with self.assertRaises(ValueError):
            patch_lab.apply(self.uid, self.key, self.paths, result["approval"], True)
        self.assertEqual(self.source.read_text(), "value = 1\n")

    def test_local_draft_from_index(self):
        reply = dict(text='{"edits":[{"path":"calc.py","before":"1","after":"2"}]}')
        with patch.object(patch_lab.conversation, "reply", return_value=reply) as model:
            result = patch_lab.dispatch(dict(action="draft", project=self.uid, goal="value"))
        self.assertTrue(model.call_args.args[0]["_local_only"])
        self.assertEqual(result["review"]["edits"]["calc.py"]["after"], "value = 2\n")

    def test_sandbox_fix(self):
        baseline = sandbox_checks.run(projects.get(self.uid))
        if "bwrap:" in baseline["output"] and "Operation not permitted" in baseline["output"]:
            self.skipTest(baseline["output"])
        self.assertIn("AssertionError", baseline["output"])
        result = patch_lab.check(self.uid, self.key, self.paths, "Python tests")
        self.assertTrue(result["test"]["passed"], result["test"]["output"])
        self.assertEqual(self.source.read_text(), "value = 1\n")

    def test_blocked_baseline_does_not_run_proposal(self):
        with patch.object(sandbox_checks, "_check", side_effect=OSError("unavailable")) as check:
            rec=patch_lab.check(self.uid,self.key,self.paths,"Python tests")
        self.assertEqual(check.call_count,1)
        self.assertEqual(rec["status"],"blocked")
        self.assertFalse(rec["approval"])

    def test_dropped_tests_cannot_pass(self):
        reports=[dict(passed=False,executed=3),dict(passed=True,executed=2)]
        with patch.object(sandbox_checks,"_check",side_effect=reports):
            rec=patch_lab.check(self.uid,self.key,self.paths,"Python tests")
        self.assertEqual(rec["status"],"blocked")
        self.assertIn("fewer tests",rec["test"]["output"])
        self.assertFalse(rec["approval"])

    def test_runner_outcomes(self):
        for output, code, outcome in (
            ("",0,"blocked"),("OK\n",0,"blocked"),("bwrap: failure",1,"blocked"),
            ("SCOUT_TESTS 1 1 0 0\n",1,"skipped"),("SCOUT_TESTS 4 0 1 0\n",1,"blocked"),
            ("SCOUT_TESTS 4 0 0 1\n",1,"failed"),("SCOUT_TESTS 4 2 0 0\n",0,"passed")
        ):
            self.assertEqual(sandbox_checks._outcome("Python tests",code,output,"")[0],outcome)
        tap="TAP version 13\n# pass 0\n# fail 0\n# cancelled 0\n"
        self.assertEqual(sandbox_checks._outcome("Node tests",0,tap,""),("skipped",0))
        self.assertEqual(sandbox_checks._outcome("Node tests",0,tap.replace("pass 0","pass 2"),""),("passed",2))
        self.assertEqual(sandbox_checks._outcome("Node tests",0,"",""),("blocked",None))
        self.assertEqual(sandbox_checks._outcome("Node tests",0,tap,"timeout"),("blocked",None))

    def test_stale_baseline(self):
        def run(*args):
            self.other.write_text("name = 'user'\n")
            return dict(passed=True)
        with patch.object(sandbox_checks,"_check",side_effect=run):
            rec=patch_lab.check(self.uid,self.key,self.paths,"Python tests")
        self.assertEqual(rec["status"],"blocked")
        self.assertFalse(rec["approval"])

    def test_changed_suite(self):
        with self.assertRaisesRegex(ValueError,"suite"):
            patch_lab.dispatch(dict(project=self.uid,id=self.key,action="apply",selected=self.paths,
                                    approval=self.checked(),confirmed=True,check="Python syntax"))

    def test_partial_write_recovery(self):
        rec=patch_lab.load(self.uid,self.key)
        rec.update(status="applying",pending=rec["paths"])
        patch_lab.save(rec)
        self.source.write_text("value = 2\n")
        recovered=patch_lab.reconcile(self.uid,self.key)
        self.assertEqual(recovered["applied"],self.paths)
        patch_lab.apply(self.uid,self.key,self.paths,recovered["approval"],True,undo=True)
        self.assertEqual(self.source.read_text(),"value = 1\n")

    def test_scoped_status(self):
        import capability_broker as broker
        token=broker.create_token("review",["project_status"],allowed_workspace=str(self.source.parent))["token"]
        route="/v1/projects/"+self.uid+"/status"
        ok,_,_,grant=broker.authorize_request(token,"GET",route)
        self.assertTrue(ok)
        self.assertFalse(broker.authorize_request(token,"POST",route)[0])
        self.assertFalse(broker.authorize_request(token,"POST","/v1/chat/completions")[0])
        self.assertEqual(patch_lab.recent()["id"],self.key)
        self.checked()
        task=patch_lab.status(self.uid,grant["allowedWorkspace"])["tasks"][0]
        self.assertEqual(task["status"],"passed")
        for private in ("approval","edits","title","output"):
            self.assertNotIn(private,task)
        with self.assertRaises(ValueError):
            patch_lab.status(self.uid,str(self.home))

    def test_saved_plan_resume_and_privacy(self):
        req=dict(project=self.uid,action="plan",goal="Fix value",paths=self.paths,
                 engine="direct",model="local",check="Python syntax")
        plan=patch_lab.dispatch(req)["review"]
        self.assertIn("value = 1",plan["preview"])
        self.assertNotIn("preview",patch_lab.load(self.uid,plan["id"]))
        self.assertEqual(patch_lab.recent()["id"],plan["id"])
        loaded=patch_lab.dispatch(dict(project=self.uid,id=plan["id"],action="list"))["review"]
        self.assertEqual(loaded["preview"],plan["preview"])
        reply=dict(text='{"edits":[{"path":"calc.py","before":"1","after":"2"}]}',title="Local",device="CPU")
        with patch.object(patch_lab.direct_cpu,"draft",return_value=reply):
            result=patch_lab.dispatch(dict(action="draft",project=self.uid,id=plan["id"],planVersion=plan["planVersion"],
                                           generation=plan["generation"]))["review"]
        self.assertEqual(result["id"],plan["id"])
        self.assertEqual(result["preferredCheck"],"Python syntax")
        self.assertEqual(result["edits"]["calc.py"]["after"],"value = 2\n")
        self.assertEqual(self.source.read_text(),"value = 1\n")

    def test_stale_plan_refuses_inference(self):
        plan=patch_lab.dispatch(dict(project=self.uid,action="plan",goal="Fix value",paths=self.paths))["review"]
        self.source.write_text("value = 3\n")
        self.assertTrue(patch_lab.present(plan)["stale"])
        with patch.object(patch_lab.conversation,"reply") as model:
            with self.assertRaisesRegex(ValueError,"changed"):
                patch_lab.dispatch(dict(project=self.uid,id=plan["id"],planVersion=plan["planVersion"],
                                        generation=plan["generation"],action="draft"))
            model.assert_not_called()

    def test_task_keeps_selected_device(self):
        req=dict(project=self.uid,action="plan",goal="Fix value",paths=self.paths,model="local",device="GPU")
        for invalid in ("fleet:example","gpu",None):
            self.assertRaises(ValueError,patch_lab.dispatch,dict(req,device=invalid))
        plan=patch_lab.dispatch(req)["review"]
        reply=dict(text='{"edits":[{"path":"calc.py","before":"1","after":"2"}]}')
        with patch.object(patch_lab.conversation,"reply",return_value=reply) as model:
            patch_lab.dispatch(dict(action="draft",project=self.uid,id=plan["id"],planVersion=plan["planVersion"],
                                    generation=plan["generation"],device="Auto"))
        self.assertEqual(model.call_args.args[0]["device"],"GPU")
        self.assertEqual(model.call_args.args[0]["key"],"local")

    def test_direct_completion_marker(self):
        from direct_cpu import decode_output
        result=decode_output(b'{"edits":[]} [end of text]\n')
        self.assertEqual(patch_lab._proposal_text(result),[])
        with self.assertRaises(ValueError):
            patch_lab._proposal_text(decode_output(b'{"edits":[]} and more [end of text]'))

    def test_changed_search_ranking_requires_another_preview(self):
        plan=patch_lab.dispatch(dict(project=self.uid,action="plan",goal="Fix value"))["review"]
        different=[dict(path="other.py",page=None,text=self.other.read_text())]
        req=dict(project=self.uid,id=plan["id"],generation=plan["generation"],action="draft")
        with patch.object(patch_lab.conversation,"reply") as model, patch.object(projects,"search",return_value=different):
            with self.assertRaisesRegex(ValueError,"revised"):
                patch_lab.dispatch(req)
            with self.assertRaisesRegex(ValueError,"changed"):
                patch_lab.dispatch(dict(req,planVersion=plan["planVersion"]))
            model.assert_not_called()
            self.assertTrue(patch_lab.present(plan)["stale"])

    def test_original_report_is_private_and_preference_survives_deletion(self):
        def call(action, **kw):
            return patch_lab.dispatch(dict(action=action,project=self.uid,**kw))
        self.write(self.source.parent/"secret.json", b"hidden")
        self.assertEqual(call("files")["paths"],["calc.py","other.py","test_calc.py"])
        plan=call("plan",goal="Calculate",paths=self.paths)["review"]
        ref=dict(id=plan["id"],planVersion=plan["planVersion"])
        with patch.object(sandbox_checks,"_check",return_value=dict(passed=False,output="Private failure")):
            checked=call("baseline",check="Python syntax",**ref)["review"]
        self.assertEqual(checked["original"]["outcome"],"failed")
        self.assertEqual(checked["status"],"planned")
        self.assertFalse(checked["approval"])
        self.assertNotIn("Private failure",str(patch_lab.status(self.uid)))
        with patch.object(patch_lab.conversation,"reply",return_value=dict(
                text='{"edits":[{"path":"calc.py","before":"1","after":"2"}]}')) as model:
            call("draft",generation=checked["generation"],**ref)
            self.assertNotIn("Private failure",str(model.call_args))
            self.assertTrue(model.call_args.args[0]["_preserve_active"])
        call("discard",id=plan["id"])
        self.assertEqual(call("list")["preferredCheck"],"Python syntax")
        other=self.write(self.home/"second/calc.py",b"1\n")
        second=projects.create(dict(root=str(other.parent)))["id"]
        self.assertEqual(patch_lab.preferred_check(second),"Python tests")

    def test_check_rechecks_the_revision_after_the_proposal(self):
        def runner(directory, suite, timeout):
            if (directory/"calc.py").read_text()=="value = 2\n":
                self.other.write_text("name = 'user'\n")
            return dict(passed=True)
        with patch.object(sandbox_checks,"_check",side_effect=runner):
            rec=patch_lab.check(self.uid,self.key,self.paths,"Python tests")
        self.assertEqual(rec["status"],"blocked")
        self.assertFalse(rec["approval"])

    def test_stale_review_never_reports_ready_after_resume(self):
        self.checked()
        self.other.write_text("name = 'user'\n")
        shown=patch_lab.dispatch(dict(action="show",project=self.uid,id=self.key))["review"]
        self.assertFalse(shown["approval"])
        self.assertTrue(shown["stale"])
        self.assertEqual(patch_lab.recent()["status"],"draft")
        self.assertEqual(patch_lab.status(self.uid)["tasks"][0]["outcome"],"stale")
        self.assertTrue(self.checked())

    def test_flush_failure_after_rename_rolls_back(self):
        import os
        fsync=os.fsync
        inode=self.source.parent.stat().st_ino
        token=self.checked()
        failed=[]
        def fail_once(fd):
            if not failed and os.fstat(fd).st_ino==inode:
                failed.append(True)
                raise OSError("flush failed")
            fsync(fd)
        with patch.object(os,"fsync",side_effect=fail_once), self.assertRaisesRegex(OSError,"flush failed"):
            patch_lab.apply(self.uid,self.key,self.paths,token,True)
        self.assertEqual(self.source.read_text(),"value = 1\n")
        self.assertEqual(patch_lab.load(self.uid,self.key)["status"],"draft")

    def test_replacements_always_reference_the_original(self):
        def change(old,new):
            return dict(path="calc.py",before=old,after=new)
        with self.assertRaisesRegex(ValueError,"overlap"):
            patch_lab.create(self.uid,"Overlap",[change("value","x"),change("val","y")])
        rec=patch_lab.create(self.uid,"Rename",[change("value","1"),change("1","2")])
        self.assertEqual(rec["edits"]["calc.py"]["after"],"1 = 2\n")
        self.source.write_text("aaaa\n")
        with self.assertRaisesRegex(ValueError,"ambiguous"):
            patch_lab.create(self.uid,"Ambiguous",[change("aaa","b")])

    def test_queued_plan_refers_to_original_evidence_only(self):
        import work_queue
        import work_store
        plan=patch_lab.dispatch(dict(project=self.uid,action="plan",goal="Fix value",paths=self.paths))["review"]
        with patch.object(work_queue,"launch"):
            uid=patch_lab.enqueue(self.uid,plan["id"],plan["planVersion"])["job"]
            with self.assertRaisesRegex(ValueError,"already queued"):
                patch_lab.enqueue(self.uid,plan["id"],plan["planVersion"])
        job=work_queue.details(uid)
        self.assertEqual(patch_lab.recent()["jobStatus"],"queued")
        self.assertEqual(patch_lab.status(self.uid)["tasks"][0]["next"],"Follow draft in Queue")
        folder=work_queue.payload_dir(job)
        spec=work_store.load(folder/"request.json")
        self.assertEqual(set(spec),{"id","project","planVersion"})
        reply=dict(text='{"edits":[{"path":"calc.py","before":"1","after":"2"}]}',title="Local",device="CPU")
        with patch.object(patch_lab.conversation,"reply",return_value=reply) as model:
            result=work_queue._perform(job["kind"],spec,0,lambda _:None,folder)
            replay=work_queue._perform(job["kind"],spec,0,lambda _:None,folder)
        self.assertEqual(model.call_count,1)
        self.assertEqual(result,replay)
        self.assertEqual(result["status"],"draft")
        self.assertEqual(self.source.read_text(),"value = 1\n")
        self.assertNotIn("approval",result)
        self.assertNotIn("edits",result)

    def test_revised_plan_cannot_run_as_an_older_job(self):
        import work_queue
        req=dict(project=self.uid,action="plan",goal="Fix value",paths=self.paths)
        plan=patch_lab.dispatch(req)["review"]
        with patch.object(work_queue,"launch"):
            uid=patch_lab.enqueue(self.uid,plan["id"],plan["planVersion"])["job"]
        patch_lab.dispatch(dict(req,id=plan["id"],planVersion=plan["planVersion"],goal="Reconsider value"))
        with self.assertRaisesRegex(ValueError,"revised"):
            patch_lab.run_job(self.uid,plan["id"],plan["planVersion"],uid,lambda _:None)

    def test_finish_requires_approval_and_keeps_files(self):
        with self.assertRaisesRegex(ValueError,"Finish or discard"):
            projects.remove(self.uid)
        applied=patch_lab.apply(self.uid,self.key,self.paths,self.checked(),True)
        req=dict(project=self.uid,id=self.key,action="finish",approval=applied["approval"])
        with self.assertRaisesRegex(ValueError,"Confirm removal"):
            patch_lab.dispatch(req)
        patch_lab.dispatch(dict(req,confirmed=True))
        self.assertEqual(patch_lab.listing(self.uid),[])
        projects.remove(self.uid)
        self.assertEqual(self.source.read_text(),"value = 2\n")
