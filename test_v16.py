from unittest.mock import patch
import inference
import personal
import runtime_health as health
import telemetry
import test_v4
import vitals


class RuntimeTests(test_v4.Isolated):
    def test_inkling_requires_compatible_build(self):
        import routing
        self.loose("Inkling-2-mini-Q4_K_M.gguf")
        model=self.one()
        self.hw["native"]["build"]="12359"
        self.assertIn("pi-stack",routing.plan(model,"CPU",self.hw,[])["blocked"])
        self.hw["native"]["build"]="13494"
        self.assertFalse(routing.plan(model,"CPU",self.hw,[])["blocked"])

    def test_recover_and_undo_without_changing_privacy(self):
        self.managed()
        model = self.one()
        self.hw["native"].update(stamp="original", runtime="system")
        vitals.change("context", "8192")
        with patch.object(inference, "run", return_value=dict(text="OK")):
            health.dispatch(dict(action="verify", model=model.key, device="CPU"))
        vitals.change("context", "4096")
        vitals.change("memoryEnabled", "on")
        self.hw["native"].update(stamp="replaced")
        with self.assertRaisesRegex(ValueError, "changed"):
            health.dispatch(dict(action="restore", device="CPU"))
        self.assertEqual(vitals.preferences()["context"],4096)
        self.hw["native"].update(stamp="original")
        health.dispatch(dict(action="restore", device="CPU"))
        self.assertEqual(vitals.preferences()["context"],8192)
        self.assertTrue(vitals.preferences()["memoryEnabled"])
        health.dispatch(dict(action="undo"))
        self.assertEqual(vitals.preferences()["context"],4096)
        self.assertNotIn("undo", personal.load("runtime"))

    def test_failed_probe_does_not_replace_snapshot(self):
        self.managed()
        with patch.object(inference,"run", side_effect=ValueError("load error")):
            with self.assertRaisesRegex(ValueError,"load error"):
                health.dispatch(dict(action="verify", device="CPU"))
        self.assertNotIn("good",personal.load("runtime"))
        self.assertIsNone(health.executable("/tmp/unknown"))

    def test_feature_readiness_is_not_based_only_on_installed_binary(self):
        checks = health._features(self.hw, {"status":"warn","detail":"restricted"}, None)
        self.assertFalse(next(c for c in checks if c["name"]=="LoRA CLI")["ready"])
        self.assertFalse(next(c for c in checks if c["name"]=="Isolated tests")["ready"])
