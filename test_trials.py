import json
import sys
from unittest.mock import Mock,patch

import model_trials as trials
import patch_lab
import projects
import sandbox_checks
import task_replay
import npu_worker
import test_v4


class TrialTests(test_v4.Isolated):
    def test_replay_exact_match_only_and_no_source_in_results(self):
        source=self.write(self.home/"project/add.py",b"def add(a,b): return a-b\n")
        excluded=self.write(source.parent/"ignored.py",b"hidden = 1\n")
        project=projects.create(dict(root=str(source.parent)))["id"]
        fix=dict(path="add.py",before="a-b",after="a+b")
        other=dict(path="ignored.py",before="1",after="2")
        key=patch_lab.create(project,"Private goal",[fix,other])["id"]
        with self.assertRaises(ValueError):
            task_replay.preview(project,key)
        with patch.object(sandbox_checks,"_check",return_value=dict(passed=True)):
            checked=patch_lab.check(project,key,["add.py"],"Python tests")
        applied=patch_lab.apply(project,key,["add.py"],checked["approval"],True)
        preview=trials.dispatch(dict(action="preview",project=project,id=key))
        ref=preview["ref"]
        self.assertIn("a-b",preview["preview"])
        self.assertNotIn("a+b",str(preview))
        self.assertNotIn("hidden",str(preview))
        with self.assertRaisesRegex(ValueError,"changed"):
            task_replay.resolve(dict(ref,version="older"))
        self.managed()
        self.managed(test_v4.SECOND)
        models=list(trials.inventory.discover())
        req=dict(action="compare",models=models,device="CPU",replay=ref)
        def response(edit):
            return [dict(text=json.dumps(dict(edits=[edit])),seconds=1)],0,1000
        with patch.object(trials.vitals,"cooldown"), patch.object(
                trials.inference,"llama",side_effect=[response(fix),response(other)]) as generate:
            result=trials.dispatch(req)["runs"][0]
            self.assertEqual(generate.call_args_list[0].args[3],generate.call_args_list[1].args[3])
            self.assertNotIn("a+b",str(generate.call_args.args[3]))
        self.assertEqual([row["score"] for row in result["rows"]],[1,0])
        self.assertIn("reproduced",result["verdict"])
        for private in ("a-b","a+b","Private goal","ignored.py","add.py",applied["approval"]):
            self.assertNotIn(private,str(trials._saved()))
        self.assertEqual(source.read_text(),"def add(a,b): return a+b\n")
        self.assertEqual(excluded.read_text(),"hidden = 1\n")
        patch_lab.apply(project,key,["add.py"],applied["approval"],True,undo=True)
        with self.assertRaises(ValueError):
            trials.dispatch(req)
        self.assertEqual(source.read_text(),"def add(a,b): return a-b\n")

    def test_strict_answers(self):
        for _,_,expected in trials.CASES:
            self.assertTrue(trials.correct(json.dumps(expected),expected))
            self.assertFalse(trials.correct("unstructured",expected))
        self.assertFalse(trials.correct('{"darkMode":0,"scale":false}',trials.CASES[1][2]))

    def test_order_and_staleness(self):
        fast=dict(title="Quick",score=2,seconds=1)
        slow=dict(title="Precise",score=5,seconds=12)
        self.assertIn("Precise",trials.verdict([fast,slow]))
        self.assertIn("changed",trials.verdict([fast,dict(slow,stale=True)]))
        self.assertIn("Tied",trials.verdict([fast,fast]))

    def test_measured_profile_and_history(self):
        self.managed()
        model=self.one()
        answers=[dict(text=json.dumps(expected),seconds=1) for _,_,expected in trials.CASES]
        with patch.object(trials.vitals,"cooldown"),patch.object(trials.inference,"llama",return_value=(answers,1,2048)):
            row=trials.measure(model.key,"CPU",lambda _:None)
        self.assertEqual(row["score"],5)
        with patch.object(trials,"measure",side_effect=[row,dict(row,key="removed",signature="old")]):
            trials.dispatch(dict(action="compare",models=[model.key,"removed"]))
        run=trials.history()[0]
        self.assertFalse(run["rows"][0]["stale"])
        self.assertTrue(run["rows"][1]["stale"])
        self.hw["native"]["stamp"]="new"
        self.assertTrue(trials.history()[0]["rows"][0]["stale"])

    def test_npu_fallback(self):
        backend=Mock()
        with patch.dict(sys.modules,openvino_genai=backend):
            backend.LLMPipeline.side_effect=[RuntimeError("Compilation failed"),"pipeline"]
            self.assertEqual(npu_worker.load_pipeline("model","cache",True),("pipeline","CPU"))
            backend.LLMPipeline.side_effect=RuntimeError("Compilation failed")
            with self.assertRaises(SystemExit) as stopped:
                npu_worker.load_pipeline("model","cache",False)
            self.assertEqual(stopped.exception.code,3)
            backend.LLMPipeline.side_effect=RuntimeError("unrelated")
            with self.assertRaises(RuntimeError):
                npu_worker.load_pipeline("model","cache",True)

    def test_interrupt_resume_does_not_rerun_a_saved_task(self):
        self.managed()
        model=self.one()
        self.enterContext(patch.object(trials.vitals,"cooldown"))
        self.enterContext(patch.object(trials.direct_cpu,"profile",return_value={"threads":1}))
        cases=[dict(text=json.dumps(answer),seconds=1,load=0.1) for _,_,answer in trials.CASES]
        req=dict(action="compare",engine="direct",models=[model.key,"not-installed"])
        with patch.object(trials.direct_cpu,"generate",side_effect=[*cases[:2],ValueError("Cooling")]):
            partial=trials.dispatch(req)["runs"][0]
        self.assertFalse(partial["complete"])
        self.assertEqual(partial["rows"][0]["score"],2)
        self.assertEqual(partial["reason"],"Cooling")
        with patch.object(trials.direct_cpu,"generate",side_effect=cases[2:]) as generate:
            paused=trials.dispatch(dict(action="resume",id=partial["id"]))["runs"][0]
        self.assertEqual(generate.call_count,3)
        self.assertEqual(paused["rows"][0]["score"],5)
        self.assertIn("Incomplete",paused["verdict"])
        self.assertFalse(paused["complete"])
        self.assertEqual(trials.dispatch(dict(action="delete",id=paused["id"]))["runs"],[])
