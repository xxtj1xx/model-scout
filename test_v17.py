from unittest.mock import patch
import calibration as c
import inference
import routing
import test_v4
import tempfile
from pathlib import Path


class CalibrationTests(test_v4.Isolated):
    def setUp(self):
        super().setUp()
        self.managed()
        self.model=self.one()
        self.enterContext(patch.object(c.vitals,"cooldown"))

    def test_trial_and_holdout(self):
        def measure(model,device,hw,config,validation):
            score=0 if validation and device=="GPU" else 2
            return dict(device=device,config=config,tps=32 if device=="GPU" else 3,
                        unit="tok/s",rss=1000,ttft=12,correct=score,checks=2,watts=None)
        with patch.object(c, "trial", side_effect=measure), patch.object(routing,"select",return_value=(self.model,"CPU","")):
            report=c.run(dict(model=self.model.key),lambda _:None)["report"]
        self.assertTrue(report["fallback"])
        self.assertEqual(report["selected"]["device"],"CPU")
        self.assertFalse(c.active())
        c.dispatch(dict(action="activate",profile="Fast"))
        self.hw["calibration"]=c.active()
        self.assertTrue(c.matched(self.model,"CPU",self.hw))
        self.hw["native"]["stamp"]="new-runtime"
        self.assertFalse(c.matched(self.model,"CPU",self.hw))
        self.assertTrue(c.dispatch({})["runs"][0]["stale"])

    def test_quality_and_energy_take_priority(self):
        rows=[dict(tps=t,correct=q,checks=2,config={"threads":2},rss=1200,watts=w)
              for t,q,w in [(10,2,3),(11,2,7),(30,1,4)]]
        self.assertIs(c.choose(rows,"Fast"),rows[1])
        self.assertIs(c.choose(rows,"Battery"),rows[0])

    def test_flags_are_applied_and_pressure_disables_tuning(self):
        entry=dict(profile="Quiet",fingerprint=c.identity(self.model,"GPU",self.hw),
                   selected=dict(device="GPU",tps=10,unit="tok/s",
                                 config=dict(context=8192,kvCache="q8_0",threads=2,gpuLayers=12)))
        self.hw["calibration"]={self.model.key:entry}
        with tempfile.TemporaryDirectory() as path:
            args,*_=inference.server_command(self.model,"GPU",self.hw,Path(path),False)
        self.assertEqual(args[args.index("--gpu-layers")+1],"12")
        self.assertEqual(args[args.index("--threads")+1],"2")
        self.hw["sensors"]["available"]=10000
        self.assertIsNone(c.matched(self.model,"GPU",self.hw))
        self.assertRaises(ValueError,routing.select,{self.model.key:self.model},self.hw,"balanced","GPU")
