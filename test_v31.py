"""Model Scout 3.1 regression tests. All user state and models are isolated."""

import csv
from io import BytesIO
import json
import subprocess
from types import SimpleNamespace
from unittest.mock import patch

import catalog
import desk
import experiments
import inference
import inventory
import local_models
import maintenance
import personal
import recommend
import routing
import telemetry
import transfers
import workloads
from test_v3 import Isolated, GIB, REPO, REV, UID, WEIGHTS, file_record, sample_row


class ChoiceTests(Isolated):
    def setUp(self):
        super().setUp()
        self.managed()
        self.other_path = self.loose("small-Q4_K_M.gguf", WEIGHTS + b"1")
        for model in inventory.discover().values():
            inventory.verify(model)
        self.models = inventory.discover()
        self.one_model = self.models[UID]
        self.other = next(m for m in self.models.values() if m.key != UID)
        self.vote = ("balanced", self.other.key, self.other.signature, UID, self.one_model.signature)

    def test_favorites_survive_restarts_and_do_not_change_ranking(self):
        old = desk.dashboard()["picks"]
        desk.command("favorite", UID, "on")
        desk.command("favorite", UID, "on")
        summary = desk.dashboard()
        self.assertEqual(summary["picks"], old)
        self.assertEqual(summary["personal"]["favorites"], [UID])
        self.assertEqual((self.cache / "choices.json").stat().st_mode & 0o777, 0o600)
        self.assertNotIn(str(self.home), (self.cache / "choices.json").read_text())
        self.assertEqual(desk.command("favorite", UID, "off")["personal"]["favorites"], [])
        for key, flag in (("missing", "on"), (UID, "broken")):
            with self.assertRaises(ValueError):
                desk.command("favorite", key, flag)

    def test_choose_then_remove_default(self):
        desk.command("default", "coding", self.other.key)
        d = desk.dashboard()
        self.assertIn(self.other.key, d["defaultOptions"]["coding"])
        self.assertNotIn("fastest", d["defaultOptions"])
        self.assertNotIn(self.other.key, d["defaultOptions"]["vision"])
        pick = d["picks"]["Auto"]["coding"]
        self.assertEqual(pick["key"], self.other.key)
        self.assertIn("Your default", pick["why"])
        model, _, _ = routing.select(self.models, self.hw, "coding", "Auto", UID)
        self.assertEqual(model.key, UID)
        desk.command("default", "coding", "")
        self.assertNotIn("coding", desk.dashboard()["personal"]["defaults"])

    def test_default_cannot_override_availability_or_fastest(self):
        for task in ("fastest", "battery", "vision", "transcribe", "bad"):
            with self.assertRaises(ValueError):
                desk.command("default", task, UID)
        desk.command("default", "balanced", self.other.key)
        self.other_path.unlink()
        pick = desk.dashboard()["picks"]["Auto"]["balanced"]
        self.assertEqual(pick["key"], UID)
        self.assertIn("Default unavailable", pick["why"])
        self.hw["sensors"]["cpuTemp"] = 95
        self.assertIsNone(desk.dashboard()["picks"]["Auto"]["balanced"])

    def test_comparison_votes_influence_only_selected_task(self):
        result = desk.command("vote", *self.vote)
        self.assertEqual(result["personal"]["votes"], 1)
        self.assertEqual(result["personal"]["ratings"]["balanced"][UID], {"wins": 0, "losses": 1})
        d = desk.dashboard()
        self.assertEqual(d["picks"]["CPU"]["balanced"]["key"], self.other.key)
        self.assertIn("Your pick 1/1", d["picks"]["CPU"]["balanced"]["why"])
        self.assertNotIn("Your pick", d["picks"]["Auto"]["reasoning"]["why"])
        self.assertIsNone(d["picks"]["Auto"]["fastest"])
        self.assertEqual(
            personal.adjust(result["personal"], "fastest", self.other.key, 11, "reason"), (11, "reason")
        )
        desk.command("default", "balanced", UID)
        desk.command("favorite", UID, "on")
        self.assertEqual(desk.dashboard()["picks"]["Auto"]["balanced"]["key"], UID)
        prefs = desk.command("reset-votes")["personal"]
        self.assertEqual(prefs, dict(defaults={"balanced": UID}, favorites=[UID], ratings={}, votes=0))

    def test_stale_or_incompatible_votes_do_not_count(self):
        for args in (
            ("coding", UID, self.one_model.signature, UID, self.one_model.signature),
            ("fastest", *self.vote[1:]),
            ("vision", *self.vote[1:]),
            ("balanced", self.other.key, "outdated", UID, self.one_model.signature),
        ):
            with self.subTest(args=args), self.assertRaises(ValueError):
                desk.command("vote", *args)
        desk.command("vote", *self.vote)
        self.other_path.write_bytes(WEIGHTS + b"2")
        with self.assertRaisesRegex(ValueError, "changed"):
            desk.command("vote", *self.vote)
        stats = desk.dashboard()["personal"]["ratings"]
        self.assertNotIn(self.other.key, stats.get("balanced", {}))
        self.assertEqual(desk.dashboard()["personal"]["votes"], 1)

    def test_replaced_managed_model_requires_fresh_verification(self):
        self.one_model.parts[0].path.write_bytes(WEIGHTS[:-1] + b"z")
        self.assertFalse(inventory.discover()[UID].verified)
        with self.assertRaisesRegex(ValueError, "changed"):
            desk.command("vote", *self.vote)

    def test_bounded_votes_and_invalid_choice_files(self):
        with patch.object(personal, "MAX_VOTES", 2):
            for _ in range(3):
                desk.command("vote", *self.vote)
            self.assertEqual(desk.dashboard()["personal"]["votes"], 2)
        path = self.cache / "choices.json"
        for value in ([0], {"votes": {}}, {"defaults": []}, {"favorites": [{}]}):
            catalog.save(path, value)
            original = path.read_bytes()
            self.assertIn("error", desk.dashboard()["personal"])
            with self.assertRaises(ValueError):
                desk.command("favorite", UID, "on")
            self.assertEqual(path.read_bytes(), original)

    def test_missing_favorite_reappears_if_file_returns(self):
        desk.command("favorite", self.other.key, "on")
        self.other_path.unlink()
        self.assertEqual(desk.dashboard()["personal"]["favorites"], [])
        self.other_path.write_bytes(WEIGHTS + b"1")
        self.assertEqual(desk.dashboard()["personal"]["favorites"], [self.other.key])


class PromptTests(Isolated):
    def send(self, action, **options):
        payload = json.dumps(dict(action=action, **options)).encode()
        with patch.object(desk.sys, "stdin", SimpleNamespace(buffer=BytesIO(payload))):
            return desk.command("prompts")["result"]["entries"]

    def test_prompts_are_opt_in_and_never_in_dashboard_or_diagnostics(self):
        path = self.cache / "prompts.json"
        self.assertEqual(self.send("list"), [])
        self.assertFalse(path.exists())
        data = self.send("save", name="   Personal  task ", text=" Private phrase\nline two ")
        self.assertEqual(data[0]["name"], "Personal task")
        self.assertEqual(data[0]["text"], "Private phrase\nline two")
        self.assertEqual(self.send("list"), data)
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        summary = json.dumps([desk.dashboard(), maintenance.diagnostics(self.hw, inventory.discover())])
        for needle in ("Private phrase", "Personal task", data[0]["id"]):
            self.assertNotIn(needle, summary)
        self.assertEqual(self.send("delete", id=data[0]["id"]), [])
        self.assertNotIn("Private phrase", path.read_text())

    def test_invalid_duplicate_and_full_template_library(self):
        for name, text in [
            ("", "Foo"),
            ("Name", ""),
            ("n" * 61, "t"),
            ("n", "t" * 3001),
            ("n", None),
            ("n", "test\0"),
            ("bad\0name", "test"),
            ("name", "\ud800"),
        ]:
            with self.assertRaises(ValueError):
                self.send("save", name=name, text=text)
        saved = self.send("save", name="Name", text="original")
        with self.assertRaisesRegex(ValueError, "taken"):
            self.send("save", name="name", text="another")
        with patch.object(personal, "MAX_PROMPTS", 1), self.assertRaisesRegex(ValueError, "full"):
            self.send("save", name="new", text="another")
        with self.assertRaises(ValueError):
            self.send("delete", id="../choices")
        self.assertEqual(self.send("list"), saved)

    def test_maximum_unicode_library_is_readable(self):
        values = {
            f"{i:016x}": dict(name=f"Prompt {i}", text="🖊" * 3000) for i in range(personal.MAX_PROMPTS)
        }
        catalog.save(self.cache / "prompts.json", values)
        self.assertEqual(len(self.send("list")), 40)

    def test_malformed_or_linked_prompt_library_preserved(self):
        path = self.cache / "prompts.json"
        for invalid in ({UID: None}, {"unexpected": {}}, {UID: {"name": "Broken"}}):
            catalog.save(path, invalid)
            raw = path.read_bytes()
            with self.assertRaises(ValueError):
                self.send("save", name="New", text="example")
            self.assertEqual(path.read_bytes(), raw)
        backup = path.with_suffix(".old")
        path.rename(backup)
        path.symlink_to(backup)
        with self.assertRaises(ValueError):
            self.send("list")
        self.assertTrue(path.is_symlink())


class ExperimentTests(Isolated):
    def setUp(self):
        super().setUp()
        self.example = self.loose()
        self.model = self.one()
        self.request = dict(
            key=self.model.key, benchmark=True, device="Auto", repeats=3, allDevices=True
        )
        self.speeds = iter([10, 80, 12, 24, 26, 28])
        self.calls = []
        self.enterContext(
            patch.object(telemetry, "power", return_value=dict(unplugged=False, watts=None))
        )
        self.enterContext(patch.object(telemetry, "temperatures", return_value=dict(cpuTemp=50)))
        self.enterContext(patch.object(inference, "llama", side_effect=self.runner))
        self.enterContext(patch.object(inference, "time", SimpleNamespace(time=lambda: 1800000000)))

    def runner(self, model, hw, device, prompts, picture, stream):
        self.assertIn(device, workloads.busy_devices())
        self.assertEqual(len(prompts), 1 + len(inference.CHECKS))
        self.assertEqual(prompts[0][0], inference.STANDARD)
        self.calls.append(device)
        speed = next(self.speeds)
        if isinstance(speed, Exception):
            raise speed
        first = dict(
            text="Do not store this answer",
            tokens=64,
            seconds=2,
            ttft=33,
            tps=speed,
            gpuBuffers=GIB if device == "GPU" else None,
        )
        return (
            [first] + [dict(text=answer) for _, answer in inference.CHECKS],
            0.3,
            GIB + len(self.calls),
        )

    def test_device_comparison_median_and_history(self):
        updates = []
        result = inference.execute(self.request, updates.append)
        self.assertEqual(self.calls, ["CPU"] * 3 + ["GPU"] * 3)
        self.assertTrue(any("GPU · 3/3" in message for message in updates))
        a, b = routing.history()
        self.assertEqual(a["device"], "CPU")
        self.assertEqual((a["repeats"], a["minTps"], a["tps"], a["maxTps"]), (3, 10, 12, 80))
        self.assertEqual(a["rss"], GIB + 3)
        self.assertEqual((a["correct"], a["exact"], a["checks"]), (3 * len(inference.CHECKS),) * 3)
        self.assertEqual((a["gpuBuffers"], b["gpuBuffers"]), (None, GIB))
        self.assertEqual(result["comparedAt"], a["at"])
        self.assertNotEqual(b["at"], a["at"])
        self.assertEqual(result["at"], b["at"])
        self.assertIn("GPU 26.0 tok/s", result["summary"])
        self.assertEqual(workloads.busy_devices(), {})
        self.assertEqual(desk.dashboard()["picks"]["Auto"]["fastest"]["device"], "GPU")
        store = (self.cache / "benchmarks.json").read_text()
        self.assertNotIn("Do not store", store)
        self.assertNotIn(inference.STANDARD, store)
        self.assertNotIn("comparedAt", store)

    def test_auto_sticks_to_one_device_for_every_repeat(self):
        self.speeds = iter([i + 1 for i in range(5)])
        result = inference.execute(dict(self.request, allDevices=False, repeats=5))
        self.assertEqual(self.calls, [result["device"]] * 5)
        self.assertEqual(result["checks"], 5 * len(inference.CHECKS))
        self.assertEqual(result["tps"], 3)
        self.assertEqual(result["comparedAt"], 0)
        self.assertEqual(len(routing.history()), 1)

    def test_partial_series_never_saved_and_failure_explained(self):
        self.speeds = iter([7, subprocess.TimeoutExpired("private command", 2), 10, 9, 11])
        result = inference.execute(self.request)
        self.assertEqual(result["device"], "GPU")
        self.assertIn("CPU · Worker timed out", result["warning"])
        self.assertNotIn("private", result["warning"])
        self.assertEqual([r["device"] for r in routing.history()], ["GPU"])
        self.assertEqual(workloads.busy_devices(), {})

    def test_rechecks_hot_device_and_preserves_completed_group(self):
        def check_hw():
            if len(self.calls) == 4:
                self.hw["sensors"]["throttle"] = True
            return self.hw

        with patch.object(telemetry, "overview", side_effect=check_hw):
            result = inference.execute(self.request)
        self.assertEqual(result["device"], "CPU")
        self.assertEqual(len(self.calls), 4)
        self.assertIn("cool", result["warning"])
        self.assertEqual(len(routing.history()), 1)

    def test_benchmark_skips_busy_device(self):
        with workloads.reserve(inventory.discover(), self.hw, "balanced", "CPU", self.model.key):
            result = inference.execute(dict(self.request, repeats=1))
            self.assertIn("active test", result["warning"])
            self.assertEqual(self.calls, ["GPU"])

    def test_model_changed_during_repeats_fails(self):
        original = self.runner

        def swap(*args):
            answer = original(*args)
            self.example.write_bytes(WEIGHTS + b"changed")
            return answer

        with (
            patch.object(inference, "llama", side_effect=swap),
            self.assertRaisesRegex(ValueError, "changed"),
        ):
            inference.execute(dict(self.request, allDevices=False))
        self.assertEqual(routing.history(), [])
        self.assertEqual(workloads.busy_devices(), {})

    def test_reject_invalid_series_inputs(self):
        for value in [
            dict(repeats=0),
            dict(repeats=2),
            dict(repeats=True),
            dict(repeats=3.0),
            dict(repeats=None),
            dict(allDevices=1),
            dict(key="unknown"),
            dict(key=""),
            dict(device="made-up"),
            dict(text="different"),
            dict(image="/tmp/image.png"),
        ]:
            with self.subTest(value=value), self.assertRaises(ValueError):
                inference.execute(dict(self.request, **value))
        self.assertEqual(self.calls, [])

    def test_invalid_benchmark_summaries_and_history(self):
        inference.execute(dict(self.request, repeats=1, allDevices=False))
        valid = routing.history()[0]
        for value in [
            dict(tps=-2),
            dict(tps=None),
            dict(ttft=float("inf")),
            dict(version=1),
            dict(machine="different"),
        ]:
            with self.subTest(value=value), self.assertRaises(ValueError):
                experiments.summarize([valid, dict(valid, **value)])
        for value in [
            dict(repeats=3, maxTps=None),
            dict(repeats=True),
            dict(quant=[]),
            dict(repeats=7),
            dict(minTps=15, maxTps=99),
            dict(at=10**15),
        ]:
            catalog.save(self.cache / "benchmarks.json", [dict(valid, **value), valid])
            self.assertEqual(routing.history(), [valid])

    def test_csv_private_mode_allowlisted_columns_and_safe_cell_values(self):
        with self.assertRaises(ValueError):
            desk.command("csv")
        inference.execute(dict(self.request, repeats=1, allDevices=False))
        result = routing.history()[0]
        for field in ("repeats", "minTps", "maxTps"):
            del result[field]
        result.update(title="\t=Test\nFormula", quant="@foo", prompt="hidden", answer="sensitive")
        catalog.save(self.cache / "benchmarks.json", [result])
        message = desk.command("csv")
        path = next((self.home / "Downloads").glob("*.csv"))
        self.assertIn(path.name, message)
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        with path.open(newline="") as stream:
            row = next(csv.DictReader(stream))
        self.assertEqual(row["model"], "'=Test Formula")
        self.assertEqual(row["quantization"], "'@foo")
        self.assertEqual(row["runs"], "1")
        self.assertEqual(row["tokens_per_second"], row["max_tokens_per_second"])
        self.assertNotIn("hidden", path.read_text())
        self.assertNotIn("sensitive", path.read_text())
        self.assertNotIn(self.model.key, path.read_text())
        for marker in ("+", "-", "=", "@"):
            self.assertTrue(experiments.safe_cell("\n" + marker + "xyz").startswith("'"))
        self.assertNotEqual(message, desk.command("csv"))


class PreviewTests(Isolated):
    def setUp(self):
        super().setUp()
        self.row = sample_row()
        self.spec = dict(row=self.row, target="CPU")
        self.q = self.row["quants"][0]
        self.uid = catalog.install_id(REPO, REV, self.q["files"], "chat")
        self.staging = self.cache / self.uid
        self.part = self.staging / (".scout-" + file_record()[2] + ".part")

    def inspect(self, space=10 * GIB, spec=None):
        with patch.object(transfers.shutil, "disk_usage", return_value=SimpleNamespace(free=space)):
            return transfers.preview(self.spec if spec is None else spec)

    def test_preview_only_actual_remaining_with_safety_reserve(self):
        self.write(self.part, WEIGHTS[:-4096])
        info = self.inspect(GIB + 4096)
        self.assertEqual(info["remaining"], 4096)
        self.assertEqual(info["partial"], len(WEIGHTS) - 4096)
        self.assertEqual(info["required"], 4096 + GIB)
        self.assertTrue(info["fits"])
        self.assertEqual(info["files"][0]["status"], "Resume")
        self.assertFalse(self.inspect(GIB + 4095)["fits"])
        self.assertEqual(transfers.snapshot(), [])
        self.assertEqual(self.part.read_bytes(), WEIGHTS[:-4096])

    def test_staged_complete_and_legacy_no_free_disk_needed(self):
        self.write(self.part, WEIGHTS)
        for path in [self.part, self.staging / "download.part"]:
            if path != self.part:
                self.part.rename(path)
            info = self.inspect(0)
            self.assertEqual(info["remaining"], 0)
            self.assertEqual(info["required"], 0)
            self.assertEqual(info["partial"], len(WEIGHTS))
            self.assertTrue(info["fits"])
        hw = dict(self.hw, disk=0, runtimes={"chat": True})
        q = dict(self.q, remaining=0, rank=0, device=0)
        self.assertEqual(recommend.reason(self.row, q, hw, "chat"), "")
        self.assertIn("disk", recommend.reason(self.row, dict(q, remaining=1), hw, "chat"))

    def test_one_partial_only_counts_once_for_two_names(self):
        self.q["files"].append(file_record(name="second.gguf"))
        self.q["size"] = 2 * len(WEIGHTS)
        uid = catalog.install_id(REPO, REV, self.q["files"], "chat")
        self.write(self.cache / uid / self.part.name, WEIGHTS[:-100])
        space = GIB + len(WEIGHTS) + 100
        info = self.inspect(space)
        self.assertEqual(info["partial"], len(WEIGHTS) - 100)
        self.assertEqual(info["remaining"], 100)
        self.assertEqual(info["copies"], len(WEIGHTS))
        self.assertEqual(info["required"], space)
        self.assertFalse(self.inspect(space - 1)["fits"])
        self.assertEqual(catalog.download_bytes(self.row, self.q, "chat"), space - GIB)

    def test_exact_same_content_across_revisions_opens_library(self):
        self.managed()
        self.row["sha"] = "9" * 40
        self.q["files"][0][0] = "other-name.gguf"
        info = self.inspect(0)
        self.assertEqual(info["match"], UID)
        self.assertEqual(info["reusable"], len(WEIGHTS))
        self.assertEqual(info["remaining"], 0)
        self.assertEqual(info["required"], 0)
        self.assertEqual(transfers.snapshot(), [])

    def test_external_match_in_place_with_no_network(self):
        source = self.loose()
        with patch.object(transfers, "urlopen", side_effect=AssertionError("Unexpected network")):
            info = self.inspect(0)
        self.assertEqual(info["match"], self.one().key)
        self.assertEqual(info["remaining"], 0)
        self.assertEqual(info["copies"], 0)
        self.assertTrue(info["fits"])
        self.assertTrue(self.one().verified)
        self.assertEqual(source.read_bytes(), WEIGHTS)
        self.assertFalse(self.staging.exists())

    def test_external_files_require_space_for_partial_bundle_copy(self):
        self.loose()
        row = sample_row(file_record(), file_record(b"GGUFproj", "projection.gguf"))
        info = self.inspect(spec=dict(row=row, target="GPU"))
        self.assertEqual(info["match"], "")
        self.assertEqual(info["remaining"], 8)
        self.assertEqual(info["copies"], len(WEIGHTS))
        self.assertEqual(info["required"], len(WEIGHTS) + 8 + GIB)

    def test_equal_size_is_not_a_match(self):
        self.loose(data=WEIGHTS[:-1] + b"X")
        info = self.inspect()
        self.assertFalse(info["match"])
        self.assertEqual(info["remaining"], len(WEIGHTS))
        self.assertEqual(info["reusable"], 0)

    def test_hugging_face_npu_snapshot_uses_existing_links(self):
        spec = dict(repo="OpenVINO/test", sha=REV, files=[file_record()])
        hub = self.home / "hub/models--OpenVINO--test"
        blob = self.write(hub / "blobs" / file_record()[2], WEIGHTS)
        snapshot = hub / "snapshots" / REV
        snapshot.mkdir(parents=True)
        (snapshot / "model.gguf").symlink_to(blob)
        with patch.object(local_models, "MODELS", {"4": spec}):
            info = self.inspect(0, dict(npu="4"))
            self.assertEqual(info["match"], "npu-4")
            self.assertEqual(info["remaining"], 0)
            self.assertEqual(info["reusable"], len(WEIGHTS))
            self.assertTrue(info["fits"])

    def test_preview_revalidates_fingerprint_and_restrictions(self):
        catalog.save(self.cache / "popular.json", dict(rows=[self.row]))
        args = ("preview", "download", "popular", REPO, REV, "0", "")
        with patch.object(desk, "start_worker", side_effect=AssertionError("Worker must not start")):
            info = desk.command(*args, self.uid, "CPU")["preview"]
            self.assertEqual(info["remaining"], len(WEIGHTS))
            self.assertEqual(transfers.snapshot(), [])
            with self.assertRaisesRegex(ValueError, "changed"):
                desk.command(*args, "bad", "CPU")
            with self.assertRaises(ValueError):
                desk.command("preview", "unknown")
            self.row["gated"] = True
            with self.assertRaisesRegex(ValueError, "Restricted"):
                self.inspect()
            self.q["files"][0][2] = ""
            with self.assertRaisesRegex(ValueError, "checksum"):
                self.inspect()

    def test_queued_item_and_priority_controls(self):
        ids = []
        specs = []
        for i in range(4):
            spec = dict(row=sample_row(file_record(WEIGHTS + bytes([i]))), target="CPU")
            specs.append(spec)
            ids.append(transfers.enqueue(spec))
        self.assertEqual(self.inspect(spec=specs[2])["existing"], "queued")
        transfers.control(ids[1], "pause")
        transfers.update(ids[0], "downloading")
        with transfers.guard("worker"), patch.object(desk, "start_worker") as worker:
            desk.command("control", ids[3], "earlier")
            self.assertEqual([j["id"] for j in transfers.snapshot()], [ids[0], ids[1], ids[3], ids[2]])
            desk.command("control", ids[3], "later")
            self.assertEqual([j["id"] for j in transfers.snapshot()], ids)
            self.assertEqual(
                [j["state"] for j in transfers.snapshot()],
                ["downloading", "paused", "queued", "queued"],
            )
            for index, action in ((0, "later"), (1, "later"), (2, "earlier"), (3, "later")):
                with self.assertRaises(ValueError):
                    transfers.control(ids[index], action)
            worker.assert_not_called()


class CoolModeTests(Isolated):
    def setUp(self):
        self.probe_native = telemetry.native
        super().setUp()
        self.loose()
        self.model = self.one()

    def test_opt_in_and_stop_admission_when_warm(self):
        self.assertFalse(maintenance.settings()["coolMode"])
        desk.command("preference", "coolMode", "on")
        self.assertTrue(maintenance.settings()["coolMode"])
        self.hw["coolMode"] = True
        self.hw["sensors"]["cpuTemp"] = 78
        self.assertIn("Cool mode", routing.plan(self.model, "CPU", self.hw, [])["blocked"])
        self.assertIsNone(desk.dashboard()["picks"]["Auto"]["balanced"])
        with patch.object(inference, "llama") as runner, self.assertRaisesRegex(ValueError, "78"):
            inference.execute(dict(key=self.model.key, device="CPU", text="Test"))
        runner.assert_not_called()
        self.hw["sensors"]["cpuTemp"] = 77.9
        self.assertEqual(routing.plan(self.model, "CPU", self.hw, [])["blocked"], "")
        self.hw["sensors"]["gpuTemp"] = 80
        self.assertIn("Cool mode", routing.plan(self.model, "GPU", self.hw, [])["blocked"])
        desk.command("preference", "coolMode", "off")
        self.assertFalse(maintenance.settings()["coolMode"])

    def test_cool_mode_limits_cpu_and_separates_timings(self):
        default = routing.hardware_key(self.hw, "CPU")
        self.hw["coolMode"] = True
        self.hw["native"].update(batchThreads=True, poll=True, pollBatch=True)
        self.assertNotEqual(default, routing.hardware_key(self.hw, "CPU"))
        with patch.object(inference.os, "cpu_count", return_value=24):
            cmd, *_ = inference.server_command(self.model, "CPU", self.hw, self.home, False)
        for flag, arg in [
            ("--threads", "2"),
            ("--threads-batch", "2"),
            ("--poll", "0"),
            ("--poll-batch", "0"),
        ]:
            self.assertEqual(cmd[cmd.index(flag) + 1], arg)
        self.hw["native"].update(batchThreads=False, poll=False, pollBatch=False)
        cmd, *_ = inference.server_command(self.model, "GPU", self.hw, self.home, False)
        self.assertNotIn("--poll", cmd)
        self.assertNotIn("--threads-batch", cmd)

    def test_screen_probe_cache_has_explicit_refresh_and_expiry(self):
        value = {"ready": True, "whisper": False, "name": "AI Boost"}
        with patch.object(local_models, "probe", return_value=value) as probe:
            self.assertEqual(telemetry.display_device(), value)
            self.assertEqual(telemetry.display_device(), value)
            self.assertEqual(probe.call_count, 1)
            telemetry.display_device(True)
            self.assertEqual(probe.call_count, 2)
            with patch.object(telemetry.time, "time", return_value=2600000000):
                telemetry.display_device()
            self.assertEqual(probe.call_count, 3)
            local_models.inventory(GIB)
            self.assertEqual(probe.call_count, 4)

    def test_rescan_command_always_refreshes_display_probe(self):
        desk.command("dashboard", "refresh")
        telemetry.overview.assert_called_once_with(display=True, refresh=True)

    def test_binary_flags_cached_but_free_memory_is_live(self):
        binary = self.write(self.home / "llama-server", b"example")
        flags = "--device --offline --api-key-file --no-webui --host --threads-batch --poll --poll-batch --mmproj UNIX socket"
        outputs = iter(
            (
                flags,
                "version: 1.0",
                "Vulkan0: Test (4000 MiB, 2000 MiB free)",
                "Vulkan0: Test (4000 MiB, 1000 MiB free)",
                flags,
                "version: 2.0",
                "",
            )
        )

        def fake(args, **kwargs):
            return SimpleNamespace(stdout=next(outputs))

        with (
            patch.object(telemetry.shutil, "which", return_value=str(binary)),
            patch.object(telemetry.subprocess, "run", side_effect=fake) as cmd,
        ):
            first = self.probe_native()
            self.assertEqual(first["version"], "1.0")
            self.assertTrue(first["batchThreads"] and first["poll"] and first["pollBatch"])
            second = self.probe_native()
            self.assertEqual(cmd.call_count, 4)
            self.assertEqual(second["free"], first["free"] // 2)
            binary.write_bytes(b"new version")
            self.assertEqual(self.probe_native()["version"], "2.0")
            self.assertEqual(cmd.call_count, 7)
