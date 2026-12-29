"""Testing every model must separate a broken model from a bad moment."""
import tempfile
from pathlib import Path
from unittest.mock import patch

import checkup
import experiments
import inference
import routing
import telemetry
import test_v3
import vitals

GIB = test_v3.GIB


class CheckupTests(test_v3.Isolated):
    def setUp(self):
        super().setUp()
        for name in ("Alpha-9B", "Beta-9B"):
            self.write(self.home / "m" / f"{name}-Q4_K_M.gguf", b"GGUF" + name.encode() * 30)
        self.locations = [("Test", self.home / "m")]
        self.enterContext(patch.object(vitals, "cooldown"))
        self.models = checkup.inventory.discover()
        self.assertEqual(len(self.models), 2)

    def key(self, title):
        return next(k for k, m in self.models.items() if m.title.startswith(title))

    def result(self, model, device, tps=20, correct=8):
        return dict(key=model.key, title=model.title, quant=model.quant, signature=model.signature, device=device,
                    machine=routing.hardware_key(self.hw, device), version=routing.BENCH_VERSION, at=1.0, tps=tps,
                    load=1, rss=0, correct=correct, exact=correct, checks=9)

    def test_failure_falls_back_to_cpu_and_is_remembered(self):
        calls = []

        def bench(request, notify):
            model = self.models[request["key"]]
            calls.append((model.title, request["device"]))
            if request["device"] == "GPU" and model.title.startswith("Beta"):
                raise ValueError("GPU · No visible answer · check the model's chat template")
            return experiments.save(self.result(model, request["device"]))
        with patch.object(experiments, "benchmark", side_effect=bench):
            report = checkup.run({}, lambda s: None)
            self.assertEqual({(r["title"], r["device"]) for r in report["done"]},
                             {("Alpha-9B", "GPU"), ("Beta-9B", "CPU")})
            self.assertEqual(report["failed"], [])
            count = len(calls)
            self.assertEqual(checkup.run({}, lambda s: None)["done"], [])
            self.assertEqual(len(calls), count)
            checkup.run(dict(again=True), lambda s: None)
            self.assertGreater(len(calls), count)
        routes = routing.options(self.models, self.hw)
        beta = {r["device"]: r for r in routes[self.key("Beta")]}
        self.assertIn("No visible answer", beta["GPU"]["failed"])
        picks = routing.ranked(self.models, routes, self.hw, device="GPU", preferences={})
        self.assertEqual([p["key"] for p in picks], [self.key("Alpha")])
        self.assertTrue(checkup.verdict(routes[self.key("Beta")])["ok"])

    def test_a_bad_moment_is_not_a_broken_model(self):
        with patch.object(experiments, "benchmark", side_effect=ValueError("GPU · GPU already has an active test")):
            report = checkup.run({}, lambda s: None)
        self.assertEqual((len(report["skipped"]), report["failed"], checkup.failures()), (2, [], {}))
        self.hw["sensors"].update(unplugged=True, battery=30)
        with patch.object(experiments, "benchmark", side_effect=AssertionError):
            self.assertIn("30% battery", checkup.run({}, lambda s: None)["stopped"])

    def test_every_device_failing_marks_the_model(self):
        with patch.object(experiments, "benchmark", side_effect=ValueError("llama.cpp could not load this model")):
            report = checkup.run({}, lambda s: None)
        self.assertEqual(len(report["failed"]), 2)
        routes = routing.options(self.models, self.hw)
        self.assertEqual(checkup.verdict(routes[self.key("Alpha")])["ok"], False)
        self.assertEqual(routing.ranked(self.models, routes, self.hw, preferences={}), [])
        self.assertTrue(routing.ranked(self.models, routes, self.hw, key=self.key("Alpha"), preferences={}))

    def test_toys_and_wrong_answers_are_not_suggested(self):
        alpha, beta = self.models[self.key("Alpha")], self.models[self.key("Beta")]
        alpha.params = 135 * 10**6
        experiments.save(self.result(beta, "GPU", correct=1))
        self.assertEqual(routing.billions(beta), 9)
        beta.title = "Beta 0.6B"
        self.assertEqual(routing.billions(beta), .6)
        routes = routing.options(self.models, self.hw)
        self.assertEqual(routing.ranked(self.models, routes, self.hw, device="GPU", preferences={}), [])

    def test_the_runtime_reason_is_kept(self):
        with tempfile.TemporaryFile() as log:
            log.write(b"0.03 I srv start\n0.04 E srv load_model: failed to init: unsupported decision model type: other\n")
            log.flush()
            self.assertEqual(inference.load_error(log),
                             "llama.cpp cannot run it \u00b7 unsupported decision model type: other")

    def test_a_model_that_always_thinks_gets_room_to_answer(self):
        rooms = []

        def ask(addr, secret, text, limit, *args, **kwargs):
            rooms.append(limit)
            if limit < inference.THINKING_LIMIT:
                raise inference.StillThinking("short")
            return dict(text="55")
        with patch.object(inference, "ask", side_effect=ask), patch.object(inference, "ready"), \
             patch.object(inference, "server_command", return_value=(["true"], "a", "b")):
            answers, _, _ = inference.llama(self.models[self.key("Alpha")], self.hw, "CPU", [("q", 48), ("r", 48)])
            self.assertEqual([a["text"] for a in answers], ["55", "55"])
        self.assertEqual(rooms, [48, inference.THINKING_LIMIT, inference.THINKING_LIMIT])

    def test_memory_cached_by_the_graphics_driver_is_available(self):
        info = dict(MemTotal=30 * GIB, MemAvailable=16 * GIB, GPUReclaim=7 * GIB)
        with patch.object(telemetry.hardware, "meminfo", return_value=info):
            self.assertEqual(telemetry.sample(0)["available"], 23 * GIB)

    def test_calibration_tries_the_draft_head_and_efficient_cores(self):
        import calibration
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for number, speed in enumerate([4700] * 4 + [3700] * 8 + [3300] * 4):
                path = root / f"cpu{number}" / "cpufreq"
                path.mkdir(parents=True)
                (path / "cpuinfo_max_freq").write_text(str(speed))
            self.assertEqual(calibration.efficient_cores(root), "4-7")
        self.assertEqual(calibration.efficient_cores(Path("/nonexistent")), "")
        model = self.models[self.key("Alpha")]
        self.hw["native"].update(mtp=True, cpuRange=True)
        with patch.object(calibration, "efficient_cores", return_value="4-7"):
            plain = calibration.candidates(self.hw, model, "GPU")
            self.assertFalse(any(c["speculative"] for c in plain))
            model.mtp = True
            rows = calibration.candidates(self.hw, model, "GPU")
            self.assertTrue(any(c["speculative"] and c["cores"] == "4-7" and c["kvCache"] == "q8_0" for c in rows))
            self.assertFalse(any(c["speculative"] for c in calibration.candidates(self.hw, model, "CPU")))
            cfg = next(c for c in rows if c["speculative"] and c["cores"])
            with tempfile.TemporaryDirectory() as folder, patch("runtime_health.executable", return_value="/bin/true"):
                self.hw["native"].pop("stamp", None)
                cmd, *_ = inference.server_command(model, "GPU", dict(self.hw, calibrating=True, **cfg), Path(folder), False)
        self.assertIn("draft-mtp", cmd)
        self.assertEqual(cmd[cmd.index("--cpu-range") + 1], "4-7")

    def test_best_ignores_what_is_using_memory_now(self):
        self.hw["sensors"].update(available=GIB, cpuTemp=99)
        self.hw["native"].update(free=GIB, capacity=20 * GIB)
        self.assertFalse(routing.ranked(self.models, routing.options(self.models, self.hw), self.hw, preferences={}))
        free = routing.ideal(self.hw)
        self.assertTrue(routing.ranked(self.models, routing.options(self.models, free), free, preferences={}))
        self.assertEqual(self.hw["sensors"]["available"], GIB)
