"""Offline regression tests for Model Scout 14.0 features."""

import json
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import adapters
import conversation
import inference
import inventory
import telemetry
import test_v4
import training_lab


def _fake_gguf_header():
    return b"GGUF" + struct.pack("<I", 3) + b"\x00" * 64


class TrainingLabTests(test_v4.Isolated):
    def test_trainer_requires_adapter_output(self):
        with (patch.object(training_lab.shutil, "which", return_value="/bin/trainer"),
              patch.object(training_lab.sp, "run") as probe):
            probe.return_value.stdout = "--output --epochs --lora"
            self.assertIsNone(training_lab._trainer())
            probe.return_value.stdout = "--lora-out FILE --epochs N --lora-r N"
            self.assertEqual(training_lab._trainer(), "/bin/trainer")

    def test_silent_trainer_obeys_battery_and_records_launch_failure(self):
        tid = "123456789abc"
        training_lab._save_run(dict(id=tid, title="test", status="queued", outputAdapter="missing.gguf"))
        with (patch.object(training_lab.workloads, "request_api_yield"),
              patch.object(training_lab.workloads, "busy_devices", return_value=[]),
              patch.object(telemetry, "overview", side_effect=[{"sensors": {}}, {"sensors": {"unplugged": True, "battery": 5}}, {"sensors": {}}]),
              patch.object(training_lab, "_default_trainer_cmd", return_value=["sleep", "5"]) as command):
            run = training_lab.execute_run(tid)["run"]
            self.assertEqual(run["status"], "paused")
            self.assertIn("battery", run["reason"])
            command.side_effect = ValueError("Trainer missing")
            with self.assertRaises(ValueError):
                training_lab.execute_run(tid)
            self.assertEqual(training_lab._load_run(tid)["status"], "failed")

    def test_loss_parser_governed_training_auto_import_and_thermal_pause(self):
        pts = training_lab.parse_loss_points(
            "iter 10 loss 2.4102\nstep=20 loss=1.8200\nstep: 30, loss: 1.1500\nnoise line\n"
        )
        self.assertEqual([p["step"] for p in pts], [10, 20, 30])
        self.assertAlmostEqual(pts[-1]["loss"], 1.15, places=3)

        with tempfile.TemporaryDirectory(dir=str(Path.home())) as tmp:
            base = Path(tmp) / "base.gguf"
            base.write_bytes(_fake_gguf_header())
            model = MagicMock()
            model.key = "m1"
            model.title = "Base 7B"
            model.complete = True
            model.fmt = "GGUF"
            model.parts = [MagicMock(path=base)]

            ds_dir = adapters._datasets_dir()
            ds_file = ds_dir / "coding-mini.jsonl"
            ds_file.write_text('{"messages":[{"role":"user","content":"hi"},{"role":"assistant","content":"ok"}]}\n')

            with (
                patch.object(inventory, "discover", return_value={"m1": model}),
                patch.object(telemetry, "overview", return_value={"sensors": {"unplugged": False, "cpuTemp": 55}}),
            ):
                created = training_lab.create_run(
                    dict(dataset="coding-mini", model="m1", epochs=2, rank=8, minBattery=25, maxTemp=82)
                )
                tid = created["run"]["id"]
                trained_file = Path(tmp) / "adapter.gguf"
                rec = training_lab._load_run(tid)
                rec["outputAdapter"] = str(trained_file)
                training_lab._save_run(rec)

                def ok_runner(run_rec):
                    out = Path(run_rec["outputAdapter"])
                    out.parent.mkdir(parents=True, exist_ok=True)
                    out.write_bytes(_fake_gguf_header())
                    return ["step=1 loss=2.41", "step=2 loss=1.82", "step=3 loss=1.15"]

                with patch.object(training_lab.workloads, "request_api_yield"):
                    done = training_lab.execute_run(tid, runner=ok_runner)
                self.assertEqual(done["run"]["status"], "complete")
                self.assertEqual(len(done["run"]["lossPoints"]), 3)
                self.assertTrue(done["run"]["importedAdapterId"], done["run"]["reason"])

                # Now simulate thermal spike mid-training
                created2 = training_lab.create_run(
                    dict(dataset="coding-mini", model="m1", epochs=1, rank=4, minBattery=25, maxTemp=82)
                )
                tid2 = created2["run"]["id"]
                with (
                    patch.object(training_lab.workloads, "request_api_yield"),
                    patch.object(
                        telemetry,
                        "overview",
                        side_effect=[
                            {"sensors": {"unplugged": False, "cpuTemp": 60}},
                            {"sensors": {"unplugged": False, "cpuTemp": 86}},
                        ],
                    ),
                ):
                    paused = training_lab.execute_run(tid2, runner=lambda r: ["step=1 loss=2.0", "step=2 loss=1.9"])
                self.assertEqual(paused["run"]["status"], "paused")
                self.assertIn("thermal", paused["run"]["reason"].lower())

    def test_distill_dataset_filters_failed_checks(self):
        # coding suite has 4 items: [4,2], 11, enumerate, squares=...
        answers = [
            {"text": "Answer: [4,2]"},
            {"text": "Answer: 99"},  # wrong -> discarded
            {"text": "Answer: enumerate"},
            {"text": "squares = [x*x for x in range(5)]"},
        ]
        with patch.object(conversation, "reply", side_effect=answers):
            res = training_lab.distill_dataset("distill-code", suite="coding")
        self.assertEqual(res["total"], 4)
        self.assertEqual(res["kept"], 3)
        self.assertEqual(res["discarded"], 1)
        out = adapters._datasets_dir() / "distill-code.jsonl"
        self.assertEqual(out.stat().st_mode & 0o777, 0o600)
        lines = [json.loads(x) for x in out.read_text().splitlines()]
        self.assertEqual(len(lines), 3)

    def test_ab_compare_recommends_best_scale(self):
        with tempfile.TemporaryDirectory(dir=str(Path.home())) as tmp:
            ad_file = Path(tmp) / "lora.gguf"
            ad_file.write_bytes(_fake_gguf_header())
            model = MagicMock()
            model.key = "m1"
            model.title = "Base 7B"
            model.complete = True
            model.fmt = "GGUF"
            imp = adapters.import_adapter(str(ad_file), title="Code LoRA")
            aid = imp["adapter"]["id"]

            def fake_llama(m, hw, dev, prompts, pic="", *, adapters=None):
                scale = adapters[0][1] if adapters else 0.0
                if scale == 0.0:
                    ans = [{"text": "Answer: [4,2]", "tps": 20.0}, {"text": "Answer: 11", "tps": 20.0}, {"text": "Answer: bad", "tps": 20.0}, {"text": "bad", "tps": 20.0}]
                elif scale == 0.5:
                    ans = [{"text": "Answer: [4,2]", "tps": 22.0}, {"text": "Answer: 11", "tps": 22.0}, {"text": "Answer: enumerate", "tps": 22.0}, {"text": "squares = [x*x for x in range(5)]", "tps": 22.0}]
                else:
                    ans = [{"text": "Answer: [4,2]", "tps": 19.0}, {"text": "Answer: 11", "tps": 19.0}, {"text": "Answer: enumerate", "tps": 19.0}, {"text": "bad", "tps": 19.0}]
                return ans, 0.5, 1024

            dummy_reserve = MagicMock()
            dummy_reserve.__enter__.return_value = (model, "GPU", "local")
            dummy_reserve.__exit__.return_value = False

            with (
                patch.object(inventory, "discover", return_value={"m1": model}),
                patch.object(telemetry, "overview", return_value={"sensors": {"cpuTemp": 50}}),
                patch.object(training_lab.vitals, "cooldown"),
                patch.object(training_lab.workloads, "reserve", return_value=dummy_reserve),
                patch.object(inference, "llama", side_effect=fake_llama),
            ):
                rep = training_lab.ab_compare("m1", aid, suite="coding", scales=(0.0, 0.5, 1.0))

            self.assertEqual(rep["recommendedScale"], 0.5)
            self.assertEqual(rep["bestQuality"], 100.0)
            self.assertEqual(rep["variants"][1]["deltaQuality"], 50.0)


if __name__ == "__main__":
    unittest.main()
