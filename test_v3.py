"""Model Scout integration tests using temporary libraries and loopback-only HTTP."""

import errno
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import contextmanager
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
from pathlib import Path
from threading import Thread
from types import SimpleNamespace
from unittest.mock import patch

import catalog
import desk
import hardware
import inference
import inventory
import local_models
import maintenance
import routing
import scout
import telemetry
import transfers

GIB = catalog.GIB
REV = "c" * 40
REPO = "example/Model"
WEIGHTS = b"GGUF" + b"0123456789" * 48000
UID = "0123456789abcdef"


def file_record(data=WEIGHTS, name="model.gguf"):
    return [name, len(data), sha256(data).hexdigest()]


def sample_row(*records):
    files = list(records) or [file_record()]
    q = dict(label="Q4_K_M", size=sum(r[1] for r in files), files=files)
    return dict(
        repo=REPO,
        sha=REV,
        recipe="",
        group=0,
        kv=4 * GIB,
        ctx=32768,
        public=True,
        gated=False,
        quants=[q],
        downloads=10,
        likes=8,
        date="2026-01-01",
    )


def hardware_info():
    sensors = dict(
        cpu="Test CPU",
        hot=False,
        low=False,
        unplugged=False,
        watts=None,
        battery=61,
        available=19 * GIB,
        cpuTemp=43,
        gpuTemp=None,
        npuTemp=None,
        throttle=False,
    )
    native = dict(cpu=True, gpu="Vulkan0", unix=True, vision=True, version="123")
    return dict(
        total=24 * GIB,
        free=19 * GIB,
        gpuRam=14 * GIB,
        gpuFree=12 * GIB,
        gpu="Test GPU",
        unified=True,
        runtimes={},
        vendor="",
        disk=100 * GIB,
        native=native,
        sensors=sensors,
        local=dict(device=dict(name="Test NPU", ready=True), speech=[dict(key="kokoro")]),
    )


class Isolated(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.data = self.home / "data"
        self.cache = self.data / "__pycache__"
        self.cache.mkdir(parents=True)
        self.hw = hardware_info()
        self.enterContext(
            patch.dict(os.environ, HOME=str(self.home), HF_HUB_CACHE=str(self.home / "hub"))
        )
        self.enterContext(patch.multiple(catalog, DATA=self.data, CACHE=self.cache))
        self.enterContext(
            patch.multiple(
                scout,
                DATA=self.data,
                CACHE=self.cache,
                LIB=self.data / "library.json",
                MEDIA=self.data / "media.json",
                STATUS=self.cache / "status.json",
            )
        )
        self.enterContext(patch.object(hardware, "DATA", self.data))
        stack = self.home / "stack"
        self.enterContext(
            patch.multiple(
                local_models,
                STACK=stack,
                DATA=self.data,
                NPU=stack / "npu",
                ASR=stack / "asr",
                AUDIO=stack / "audio",
                KOKORO=stack / "python",
                WHISPER=stack / "whisper",
            )
        )
        self.locations = []
        self.enterContext(patch.object(inventory, "roots", side_effect=lambda: iter(self.locations)))
        self.enterContext(patch.object(hardware, "profile", side_effect=lambda: hardware_info()))
        self.enterContext(patch.object(telemetry, "overview", return_value=self.hw))
        self.enterContext(patch.object(telemetry, "native", return_value=self.hw["native"]))
        self.enterContext(patch.object(scout, "container", return_value=None))
        self.enterContext(patch.object(maintenance, "runtime_fixes", return_value=[]))

    def write(self, path, content):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        return path

    def managed(self, key=UID, records=None):
        files = records or [file_record()]
        q = sample_row(*files)["quants"][0]
        item = dict(
            repo=REPO,
            revision=REV,
            engine="chat",
            label=q["label"],
            recipe="",
            weights=q["size"],
            files=files,
            port=31337,
            file=files[0][0],
            projector=None,
            ctx=4096,
            kv=GIB,
        )
        catalog.save(scout.LIB, {**scout.installed(), key: item})
        return self.write(self.data / key / files[0][0], WEIGHTS)

    def loose(self, name="example-Q4_K_M.gguf", data=WEIGHTS):
        root = self.home / "models"
        self.locations = [("llama.cpp", root)]
        return self.write(root / name, data)

    def one(self):
        result = inventory.discover()
        self.assertEqual(len(result), 1)
        return next(iter(result.values()))


class LibraryTests(Isolated):
    def test_safe_external_discovery(self):
        path = self.loose()
        self.write(path.parent / "not-a-gguf.gguf", b"junk")
        self.write(path.parent / "draft.gguf", WEIGHTS)
        self.write(path.parent / "other.safetensors", b"weights")
        (path.parent / "alias.gguf").symlink_to(path)
        self.assertEqual({m.kind for m in inventory.discover().values()}, {"text", "weights"})

    def test_shards_and_projector(self):
        p = self.loose("Sample-Q4_K_M-00001-of-00002.gguf")
        self.write(p.parent / "mmproj.gguf", WEIGHTS)
        self.assertFalse(self.one().complete)
        self.loose("Sample-Q4_K_M-00002-of-00002.gguf")
        model = self.one()
        self.assertTrue(model.complete)
        self.assertEqual(model.kind, "vision")
        self.assertEqual(model.quant, "Q4_K_M")
        self.assertEqual([p.role for p in model.parts], ["model", "model", "projector"])

    def test_hf_links_and_escape(self):
        root = self.home / "hub" / "models--example--Model"
        snapshot = root / "snapshots" / REV
        blob = self.write(root / "blobs" / file_record()[2], WEIGHTS)
        snapshot.mkdir(parents=True)
        (snapshot / "valid.gguf").symlink_to(blob)
        (snapshot / "outside.gguf").symlink_to(self.write(self.home / "escape.gguf", WEIGHTS))
        self.locations = [("Hugging Face", root.parent)]
        model = self.one()
        self.assertEqual(model.repo, REPO)
        self.assertEqual(model.parts[0].path, blob)
        self.assertFalse(model.managed)
        self.assertFalse(model.verified)
        self.assertEqual(inventory.by_hash([model]), {(len(WEIGHTS), file_record()[2]): blob})
        inventory.verify(model)
        self.assertTrue(self.one().verified)

    def test_ollama_alias_and_storage(self):
        root = self.home / "ollama"
        _, size, digest = file_record()
        self.write(root / "blobs" / ("sha256-" + digest), WEIGHTS)
        entry = dict(
            layers=[
                dict(
                    mediaType="application/vnd.ollama.image.model", size=size, digest="sha256:" + digest
                )
            ]
        )
        catalog.save(root / "manifests/registry.ollama.ai/library/model/latest", entry)
        self.locations = [("Ollama", root)]
        external = self.one()
        self.assertEqual(external.title, "model:latest")
        self.assertEqual(external.fmt, "GGUF")
        self.managed()
        model = self.one()
        self.assertTrue(model.managed)
        self.assertEqual(model.aliases, ["Ollama · model:latest"])
        self.assertEqual(inventory.usage([external, model])["managed"], size)

    def test_shared_hardlinks_only_counted_once(self):
        path = self.managed()
        second = "1" * 16
        other = self.data / second / path.name
        other.parent.mkdir()
        os.link(path, other)
        catalog.save(
            scout.LIB,
            {UID: scout.installed()[UID], second: dict(scout.installed()[UID], repo="other/Model")},
        )
        models = inventory.discover()
        self.assertEqual(len(models), 2)
        self.assertEqual(
            inventory.usage(models.values()),
            dict(managed=len(WEIGHTS), shared=len(WEIGHTS), external=0),
        )
        self.assertEqual(inventory.reclaimable(models[UID]), 0)
        maintenance.remove(UID, models[UID].signature)
        maintenance.purge(UID, str(maintenance.removed()[0]["at"]))
        self.assertEqual(other.read_bytes(), WEIGHTS)

    def test_verified_external_stable_after_rescan_and_edit(self):
        path = self.loose()
        model = self.one()
        self.assertEqual(inventory.by_hash([model]), {})
        self.assertIn("fingerprints", inventory.verify(model))
        self.assertEqual(self.one().signature, model.signature)
        self.assertTrue(self.one().verified)
        self.assertIn((len(WEIGHTS), file_record()[2]), inventory.by_hash(inventory.external_entries()))
        path.write_bytes(WEIGHTS[:-1] + b"x")
        self.assertFalse(self.one().verified)
        self.assertNotEqual(self.one().signature, model.signature)

    def test_managed_checksum_failure_is_visible(self):
        path = self.managed()
        path.write_bytes(WEIGHTS[:-1] + b"x")
        with self.assertRaisesRegex(ValueError, "Checksum"):
            inventory.verify(self.one())
        model = self.one()
        self.assertFalse(model.complete)
        self.assertEqual(model.issue, "Checksum mismatch")
        self.assertFalse(inventory.by_hash([model]))
        self.assertEqual(maintenance.repair_spec(UID)["repair"], UID)

    def test_pi_npu_relocated_bundle_stays_external(self):
        spec = dict(repo="Example/NPU", sha=REV, files=[file_record()])
        with patch.object(local_models, "MODELS", {"4": spec}):
            path = self.write(self.home / "drive/npu/NPU/model.gguf", WEIGHTS)
            local_models.NPU.mkdir(parents=True, exist_ok=True)
            (local_models.NPU / "NPU").symlink_to(path.parent)
            model = self.one()
            self.assertEqual(model.source, "Pi")
            self.assertFalse(model.managed)
            self.assertEqual(model.parts[0].path, path)
            path.unlink()
            path.symlink_to(self.write(self.home / "outside", WEIGHTS))
            self.assertEqual(inventory.discover(), {})

    def test_npu_discovery_prefers_managed_and_constrains_links(self):
        spec = dict(repo="Example/NPU", sha=REV, files=[file_record()])
        with patch.object(local_models, "MODELS", {"4": spec}):
            location = self.home / "hub/models--Example--NPU/snapshots" / REV
            location.mkdir(parents=True)
            outside = self.write(self.home / "untrusted", WEIGHTS)
            (location / "model.gguf").symlink_to(outside)
            self.assertEqual(inventory.discover(), {})
            self.write(local_models.NPU / "NPU/model.gguf", WEIGHTS)
            self.assertEqual(self.one().source, "Pi")
            self.write(self.data / "npu/NPU/model.gguf", WEIGHTS)
            self.assertTrue(self.one().managed)
            maintenance.remove("npu-4", self.one().signature)
            self.assertEqual(self.one().source, "Pi")
            maintenance.restore("npu-4")
            self.assertTrue(self.one().managed)

    def test_external_removal_and_repair_refused(self):
        path = self.loose()
        model = self.one()
        with self.assertRaises(ValueError):
            maintenance.remove(model.key, model.signature)
        with self.assertRaises(ValueError):
            maintenance.repair_spec(model.key)
        with self.assertRaises(ValueError):
            maintenance.purge("../untrusted", "0")
        self.assertTrue(path.exists())

    def test_reversible_remove_guarded_purge(self):
        path = self.managed()
        model = self.one()
        with self.assertRaises(ValueError):
            maintenance.remove(UID, "invalid")
        maintenance.remove(UID, model.signature)
        self.assertFalse(path.exists())
        self.assertFalse(scout.installed())
        with self.assertRaises(ValueError):
            maintenance.purge(UID, "wrong time")
        maintenance.restore(UID)
        self.assertEqual(path.read_bytes(), WEIGHTS)
        self.assertIn(UID, scout.installed())
        self.assertFalse(maintenance.removed())

    def test_refuse_running_unknown_and_extra_files(self):
        path = self.managed()
        model = self.one()
        with (
            patch.object(scout, "server_active", return_value=True),
            self.assertRaisesRegex(ValueError, "Stop"),
        ):
            maintenance.remove(UID, model.signature)
        with (
            patch.object(scout, "server_active", side_effect=ValueError("unknown")),
            self.assertRaisesRegex(ValueError, "unknown"),
        ):
            maintenance.remove(UID, model.signature)
        self.write(path.parent / "unknown.txt", b"preserve")
        with self.assertRaisesRegex(ValueError, "Unrecognized"):
            maintenance.remove(UID, model.signature)
        self.assertTrue(path.exists())

    def test_legacy_staging_cleanup_requires_fresh_stamp(self):
        path = self.write(self.cache / UID / "download.part", b"one")
        stamp = maintenance.orphan_parts()[0]["stamp"]
        path.write_bytes(b"two!")
        with self.assertRaises(ValueError):
            maintenance.clear_part(UID, stamp)
        maintenance.clear_part(UID, maintenance.orphan_parts()[0]["stamp"])
        self.assertFalse(path.exists())


@contextmanager
def loopback(payload=WEIGHTS, mode="normal"):
    """Real HTTP requests with byte ranges, deliberate disconnects and corrupted data."""
    state = SimpleNamespace(body=payload, mode=mode, requests=[], hook=None)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_GET(self):
            header = self.headers.get("Range")
            state.requests.append((self.path, header))
            offset = int(header[6:-1]) if header else 0
            data = state.body
            if state.mode == "ignore":
                offset = 0
            self.send_response(206 if offset else 200)
            if offset:
                begin = offset + 1 if state.mode == "bad-range" else offset
                self.send_header("Content-Range", f"bytes {begin}-{len(data) - 1}/{len(data)}")
            self.send_header("Content-Length", str(len(data) - offset))
            self.end_headers()
            if state.hook:
                state.hook()
            end = 173222 if state.mode == "interrupt" else len(data)
            try:
                self.wfile.write(data[offset:end])
            except (ConnectionResetError, BrokenPipeError):
                pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        worker = Thread(target=server.serve_forever, args=(0.02,), daemon=True)
        worker.start()
        with (
            patch.object(catalog, "HF", f"http://127.0.0.1:{server.server_port}/"),
            patch.dict(os.environ, no_proxy="127.0.0.1"),
        ):
            try:
                yield state
            finally:
                server.shutdown()
                worker.join(3)


class TransferTests(Isolated):
    def setUp(self):
        super().setUp()
        self.row = sample_row()
        self.spec = dict(row=self.row, target="CPU")
        self.q = self.row["quants"][0]
        self.uid = catalog.install_id(REPO, REV, self.q["files"], "chat")
        self.folder = self.cache / self.uid
        self.part = self.folder / (".scout-" + file_record()[2] + ".part")
        self.enterContext(patch.object(scout, "revision_info", side_effect=self.metadata))

    def metadata(self, repo, sha):
        self.assertEqual((repo, sha), (REPO, REV))
        return dict(
            siblings=[dict(rfilename=n, size=s, lfs=dict(sha256=d)) for n, s, d in self.q["files"]]
        )

    def job(self):
        return transfers.snapshot()[0]

    def test_cpu_only_install_and_revision_reuse(self):
        catalog.save(self.cache / "popular.json", dict(rows=[self.row]))
        with self.assertRaisesRegex(ValueError, "Files changed"):
            transfers.cached_request("popular", REPO, REV, "0", "", "bad", "CPU")
        req = transfers.cached_request("popular", REPO, REV, "0", "", self.uid, "CPU")
        key = transfers.enqueue(req)
        with self.assertRaisesRegex(ValueError, "Already"):
            transfers.enqueue(req)
        with loopback() as server:
            transfers.drain()
            self.assertEqual(self.job()["state"], "complete", self.job())
            self.assertEqual(server.requests, [(f"/{REPO}/resolve/{REV}/model.gguf", None)])
            self.assertEqual((self.data / self.uid / "model.gguf").read_bytes(), WEIGHTS)
            self.assertIn(self.uid, scout.installed())
            self.row["sha"] = "d" * 40
            self.q["files"][0][0] = "renamed.gguf"
            transfers.enqueue(req)
            transfers.drain()
            self.assertEqual(len(server.requests), 1)
            self.assertEqual(self.job()["state"], "complete")
        transfers.control(key, "clear")
        self.assertFalse(transfers.snapshot())
        self.assertFalse((transfers.root() / (key + ".json")).exists())

    def test_external_matching_size_reuses_without_network(self):
        source = self.loose()
        transfers.enqueue(self.spec)
        with patch.object(transfers, "urlopen", side_effect=AssertionError("duplicate download")):
            transfers.drain()
        self.assertEqual(self.job()["state"], "complete", self.job())
        self.assertFalse((self.data / self.uid).exists())
        self.assertEqual(self.one().key, self.job()["modelKey"])
        self.assertTrue(self.one().verified)
        self.assertIn("Already downloaded", self.job()["message"])
        self.assertEqual(source.read_bytes(), WEIGHTS)

    def test_partial_bundle_can_reuse_an_independent_copy(self):
        source = self.loose()
        target = self.data / UID
        files = self.q["files"]
        scout.reuse_files(target, files, {}, inventory.by_hash(inventory.external_entries(), files))
        installed = target / "model.gguf"
        self.assertFalse(installed.samefile(source))
        source.write_bytes(b"modified outside")
        self.assertEqual(installed.read_bytes(), WEIGHTS)

    def test_same_size_modified_install_never_reports_success(self):
        path = self.managed()
        path.write_bytes(WEIGHTS[:-1] + b"z")
        transfers.enqueue(self.spec)
        transfers.drain()
        self.assertEqual(self.job()["state"], "error")
        self.assertIn("Checksum", self.job()["message"])
        self.assertFalse(self.one().complete)

    def test_disconnect_then_range_resume(self):
        key = transfers.enqueue(self.spec)
        with loopback(mode="interrupt") as server:
            transfers.drain()
            self.assertEqual(self.job()["state"], "error")
            self.assertFalse(scout.installed())
            self.assertEqual(self.part.stat().st_size, 173222)
            self.assertEqual(catalog.download_bytes(self.row, self.q, "chat"), len(WEIGHTS) - 173222)
            server.mode = "normal"
            transfers.control(key, "resume")
            transfers.drain()
            self.assertEqual(self.job()["state"], "complete", self.job())
            self.assertEqual(server.requests[-1][1], "bytes=173222-")
            self.assertEqual((self.data / self.uid / "model.gguf").read_bytes(), WEIGHTS)

    def test_bad_range_preserves_partial_and_200_restarts(self):
        self.write(self.part, WEIGHTS[:8000])
        key = transfers.enqueue(self.spec)
        with loopback(mode="bad-range") as server:
            transfers.drain()
            self.assertIn("Invalid resume", self.job()["message"])
            self.assertEqual(self.part.read_bytes(), WEIGHTS[:8000])
            server.mode = "ignore"
            transfers.control(key, "resume")
            transfers.drain()
            self.assertEqual(self.job()["state"], "complete", self.job())
            self.assertEqual(server.requests[-1][1], "bytes=8000-")

    def test_pause_during_transfer_then_resume(self):
        key = transfers.enqueue(self.spec)
        with loopback() as server:
            server.hook = lambda: transfers.control(key, "pause")
            transfers.drain()
            self.assertEqual(self.job()["state"], "paused", self.job())
            self.assertFalse(scout.installed())
            server.hook = None
            transfers.control(key, "resume")
            transfers.drain()
            self.assertEqual(self.job()["state"], "complete", self.job())
            self.assertTrue(scout.installed())

    def test_cancel_interrupted_transfer_preserves_unrelated_data(self):
        path = self.managed()
        self.row["quants"][0]["label"] = "Different"
        self.write(self.part, b"a few bytes")
        untouched = self.write(self.folder / "user-project.txt", b"leave this alone")
        key = transfers.enqueue(self.spec)
        transfers.control(key, "pause")
        self.assertEqual(self.job()["state"], "paused")
        transfers.control(key, "cancel")
        transfers.drain()
        self.assertEqual(self.job()["state"], "cancelled", self.job())
        self.assertEqual(path.read_bytes(), WEIGHTS)
        self.assertFalse(self.part.exists())
        self.assertTrue(untouched.exists())

    def test_cancel_repair_while_streaming_leaves_original(self):
        path = self.managed()
        damaged = WEIGHTS[:-1] + b"x"
        path.write_bytes(damaged)
        key = transfers.enqueue(maintenance.repair_spec(UID))
        with loopback() as server:
            server.hook = lambda: transfers.control(key, "cancel")
            transfers.drain()
            self.assertEqual(self.job()["state"], "cancelled", self.job())
            self.assertEqual(path.read_bytes(), damaged)
            self.assertEqual(list(path.parent.iterdir()), [path])
            server.hook = None
            transfers.enqueue(maintenance.repair_spec(UID))
            transfers.drain()
            self.assertEqual(self.job()["state"], "complete", self.job())
            self.assertEqual(path.read_bytes(), WEIGHTS)

    def test_repair_equal_digests_uses_one_partial_and_independent_files(self):
        self.q = sample_row(file_record(name="one.gguf"), file_record(name="two.gguf"))["quants"][0]
        first = self.managed(records=self.q["files"])
        first.write_bytes(b"damaged")
        second = first.with_name("two.gguf")
        part = self.write(first.parent / self.part.name, WEIGHTS)
        spec = maintenance.repair_spec(UID)
        transfers.enqueue(spec)
        with patch.object(transfers, "urlopen", side_effect=AssertionError("redundant download")):
            transfers.drain()
        self.assertEqual(self.job()["state"], "complete", self.job())
        self.assertEqual(first.read_bytes(), WEIGHTS)
        self.assertEqual(second.read_bytes(), WEIGHTS)
        self.assertFalse(first.samefile(second))
        self.assertFalse(part.exists())
        self.assertEqual(set(first.parent.iterdir()), {first, second})

    def test_repair_second_replace_failure_restores_shared_original_and_can_retry(self):
        other = self.managed("a" * 16)
        other.write_bytes(b"damaged shared bytes")
        good_second = b"GGUFanother"
        files = [file_record(), file_record(good_second, "two.gguf")]
        self.q = sample_row(*files)["quants"][0]
        first = self.managed(records=files)
        first.unlink()
        first.hardlink_to(other)
        second = self.write(first.with_name("two.gguf"), b"original second")
        marker = self.write(first.with_name("notes.txt"), b"leave alone")
        for record, data in zip(files, (WEIGHTS, good_second)):
            self.write(first.parent / (".scout-" + record[2] + ".part"), data)
        key = transfers.enqueue(maintenance.repair_spec(UID))
        replace = os.replace

        def fail_second(src, dst):
            if Path(dst) == second:
                self.assertEqual(first.read_bytes(), WEIGHTS)
                raise OSError("simulated storage failure")
            replace(src, dst)

        with patch.object(os, "replace", side_effect=fail_second) as calls:
            transfers.drain()
        self.assertTrue(any(Path(c.args[1]) == second for c in calls.call_args_list))
        self.assertEqual(self.job()["state"], "error")
        self.assertTrue(first.samefile(other))
        self.assertEqual(first.read_bytes(), b"damaged shared bytes")
        self.assertEqual(second.read_bytes(), b"original second")
        self.assertEqual(marker.read_bytes(), b"leave alone")
        with patch.object(transfers, "urlopen", side_effect=AssertionError("lost verified bytes")):
            transfers.control(key, "resume")
            transfers.drain()
        self.assertEqual(self.job()["state"], "complete", self.job())
        self.assertEqual(first.read_bytes(), WEIGHTS)
        self.assertEqual(second.read_bytes(), good_second)
        self.assertEqual(other.read_bytes(), b"damaged shared bytes")
        self.assertEqual(set(first.parent.iterdir()), {first, second, marker})

    def test_failed_repair_does_not_publish_reused_or_new_files(self):
        other = self.managed("b" * 16)
        files = [file_record(), file_record(b"GGUFmissing", "two.gguf")]
        self.q = sample_row(*files)["quants"][0]
        first = self.managed(records=files)
        first.unlink()
        key = transfers.enqueue(maintenance.repair_spec(UID))
        with patch.object(transfers, "urlopen", side_effect=TimeoutError):
            transfers.drain()
        self.assertEqual(self.job()["state"], "error")
        self.assertFalse(first.exists())
        self.assertFalse(first.with_name("two.gguf").exists())
        transfers.control(key, "cancel")
        transfers.drain()
        self.assertEqual(list(first.parent.iterdir()), [])
        self.assertEqual(other.read_bytes(), WEIGHTS)

    def test_resume_never_appends_to_another_models_inode(self):
        source = self.managed()
        source.write_bytes(WEIGHTS[:100])
        self.folder.mkdir()
        self.part.hardlink_to(source)
        transfers.enqueue(self.spec)
        with patch.object(transfers, "urlopen") as request:
            request.return_value = BytesIO(WEIGHTS[100:])
            request.return_value.status = 206
            request.return_value.headers = {"Content-Range": f"bytes 100-{len(WEIGHTS)-1}/{len(WEIGHTS)}"}
            transfers.drain()
        self.assertEqual(self.job()["state"], "error")
        self.assertEqual(source.read_bytes(), WEIGHTS[:100])
        request.assert_not_called()

    def test_resume_rechecks_shared_partial_after_connect(self):
        self.write(self.part, WEIGHTS[:100])
        other = self.home / "other.gguf"

        def connect(*args, **kwargs):
            other.hardlink_to(self.part)
            response = BytesIO(WEIGHTS[100:])
            response.status = 206
            response.headers = {"Content-Range": f"bytes 100-{len(WEIGHTS)-1}/{len(WEIGHTS)}"}
            return response

        transfers.enqueue(self.spec)
        with patch.object(transfers, "urlopen", side_effect=connect):
            transfers.drain()
        self.assertEqual(self.job()["state"], "error")
        self.assertEqual(other.read_bytes(), WEIGHTS[:100])

    def test_missing_and_damaged_files_roll_back_on_drives_without_links(self):
        folder = self.home / "drive"
        files = [file_record(name=name) for name in ("a.gguf", "b.gguf", "c.gguf")]
        q = sample_row(*files)["quants"][0]
        a = self.write(folder / "a.gguf", b"old")
        c = self.write(folder / "c.gguf", b"last")
        partial = self.write(folder / self.part.name, WEIGHTS)
        replace = os.replace

        def fail_last(src, dst):
            if Path(dst) == c:
                raise OSError("simulated failure")
            replace(src, dst)

        with (patch.object(transfers, "update"), patch.object(os, "replace", side_effect=fail_last),
              patch.object(os, "link", side_effect=OSError(errno.EOPNOTSUPP, "no hard links")),
              self.assertRaisesRegex(OSError, "simulated failure")):
            transfers.Transfer(UID).download(folder, q, [(REPO, REV)] * 3)
        self.assertEqual(set(folder.iterdir()), {a, c, partial})
        self.assertEqual(a.read_bytes(), b"old")
        self.assertEqual(c.read_bytes(), b"last")
        self.assertEqual(partial.read_bytes(), WEIGHTS)

    def test_rollback_preserves_concurrent_edits_and_recovery_copy(self):
        folder = self.home / "models"
        files = [file_record(name=name) for name in ("first.gguf", "last.gguf")]
        q = sample_row(*files)["quants"][0]
        first = self.write(folder / "first.gguf", b"original")
        last = self.write(folder / "last.gguf", b"unchanged")
        self.write(folder / self.part.name, WEIGHTS)
        replace = os.replace

        def external_edit(src, dst):
            if Path(dst) == last:
                self.write(self.home / "edit", b"external edit").rename(first)
                raise OSError("simulated failure")
            replace(src, dst)

        with (patch.object(transfers, "update"), patch.object(os, "replace", side_effect=external_edit),
              self.assertRaisesRegex(ValueError, "inspect originals") as failure):
            transfers.Transfer(UID).download(folder, q, [(REPO, REV)] * 2)
        backup, = folder.glob(".scout-rollback-*")
        self.assertIn(backup.name, str(failure.exception))
        self.assertEqual((backup / first.name).read_bytes(), b"original")
        self.assertEqual(first.read_bytes(), b"external edit")
        self.assertEqual(last.read_bytes(), b"unchanged")

    def test_rejects_corrupt_bytes_and_oversize_before_commit(self):
        key = transfers.enqueue(self.spec)
        with loopback(WEIGHTS[:-2] + b"hz") as server:
            transfers.drain()
            self.assertIn("mismatch", self.job()["message"])
            self.assertFalse(self.part.exists())
            server.body = WEIGHTS + b"extra"
            transfers.control(key, "resume")
            transfers.drain()
            self.assertIn("exceeded", self.job()["message"])
            self.assertFalse(scout.installed())

    def test_recover_interrupted_leader(self):
        key = transfers.enqueue(self.spec)
        transfers.update(key, "downloading")
        self.assertEqual(self.job()["state"], "interrupted")
        transfers.control(key, "resume")
        self.assertEqual(self.job()["state"], "queued")
        with transfers.guard("worker"):
            transfers.drain()
            self.assertEqual(self.job()["state"], "queued")
        self.write(self.part, WEIGHTS)
        with patch.object(transfers, "urlopen", side_effect=AssertionError("should be local")):
            transfers.drain()
        self.assertEqual(self.job()["state"], "complete", self.job())

    def test_remaining_disk_and_symlink_guard(self):
        self.write(self.part, WEIGHTS[:-4096])
        key = transfers.enqueue(self.spec)
        with loopback() as server:
            with patch.object(
                transfers.shutil, "disk_usage", return_value=SimpleNamespace(free=GIB + 4095)
            ):
                transfers.drain()
            self.assertIn("remaining", self.job()["message"])
            self.assertFalse(server.requests)
            self.part.unlink()
            target = self.write(self.home / "sentinel", b"safe")
            self.part.symlink_to(target)
            transfers.control(key, "resume")
            transfers.drain()
            self.assertEqual(self.job()["state"], "error")
            self.assertEqual(target.read_bytes(), b"safe")
            self.assertFalse(server.requests)
            self.part.unlink()
            self.write(self.part, WEIGHTS[:-4096])
            with patch.object(
                transfers.shutil, "disk_usage", return_value=SimpleNamespace(free=GIB + 4096)
            ):
                transfers.control(key, "resume")
                transfers.drain()
                self.assertEqual(self.job()["state"], "complete", self.job())

    def test_speed_eta_and_pause_precedence(self):
        key = transfers.enqueue(self.spec)
        transfer = transfers.Transfer(key)
        transfer.received = 10000
        transfer.base = time.monotonic() - 1
        with transfers.guard("worker"):
            transfer.progress(10000, 50000, True)
            self.assertGreater(self.job()["speed"], 0)
            self.assertEqual(self.job()["eta"], 4)
            transfers.control(key, "pause")
            with self.assertRaises(transfers.Control):
                transfer.progress(11000, 50000, True)

    def test_input_validation(self):
        for key in ("xyz", "../jobs", "0" * 15):
            with self.assertRaises(ValueError):
                transfers.control(key, "pause")
        self.row["gated"] = True
        with self.assertRaises(ValueError):
            transfers.enqueue(self.spec)
        self.row["gated"] = False
        self.q["files"][0][2] = "x"
        with self.assertRaisesRegex(ValueError, "checksum"):
            transfers.enqueue(self.spec)


class RouteTests(Isolated):
    def setUp(self):
        super().setUp()
        self.path = self.loose()
        self.model = self.one()
        self.models = {self.model.key: self.model}
        self.npu = inventory.Model(
            "npu-4", "Qwen3 4B", "Pi", "npu", "OpenVINO", self.model.parts, npu="4"
        )
        self.models[self.npu.key] = self.npu

    def record(self, model, device, speed, watts=None):
        reply = dict(
            tps=speed,
            tokens=60,
            seconds=1.7,
            load=1,
            ttft=50,
            rss=GIB,
            watts=watts,
            temperature=51,
            text="do not store",
            prompt="private text",
        )
        answers = [reply] + [dict(text=word) for _, word in inference.CHECKS]
        return inference.record_benchmark(model, device, self.hw, reply, answers)

    def test_fastest_requires_measurements_for_matching_machine(self):
        with self.assertRaisesRegex(ValueError, "benchmark"):
            routing.select(self.models, self.hw, "fastest", "Auto")
        self.record(self.model, "GPU", 61)
        self.record(self.model, "CPU", 42)
        self.record(self.npu, "NPU", 25)
        fastest, dev, _ = routing.select(self.models, self.hw, "fastest", "Auto")
        self.assertIs(fastest, self.model)
        self.assertEqual(dev, "GPU")
        self.hw["native"]["version"] = "new"
        self.assertEqual(routing.select(self.models, self.hw, "fastest", "Auto")[1], "NPU")
        self.hw["sensors"]["cpu"] = "different"
        with self.assertRaisesRegex(ValueError, "benchmark"):
            routing.select(self.models, self.hw, "fastest", "Auto")

    def test_history_persists_only_metrics(self):
        self.record(self.model, "GPU", 61)
        data = routing.history()[0]
        self.assertEqual((data["correct"], data["exact"]), (len(inference.CHECKS),) * 2)
        raw = (self.cache / "benchmarks.json").read_text()
        self.assertNotIn("do not store", raw)
        self.assertNotIn("private text", raw)
        self.assertNotIn(str(self.home), raw)
        for malformed in [None, {"version": 2}, dict(data, tps="61"), dict(data, checks=-1)]:
            catalog.save(self.cache / "benchmarks.json", [malformed, data])
            self.assertEqual(routing.history(), [data])

    def test_battery_power_and_summarization(self):
        self.assertEqual(routing.select(self.models, self.hw, "summarize", "Auto")[1], "NPU")
        self.record(self.model, "GPU", 80, 9)
        self.record(self.model, "CPU", 8, 25)
        pick = routing.select(self.models, self.hw, "battery", "Auto")
        self.assertEqual(pick[1], "GPU")
        self.assertIn("9.0 W", pick[2])
        self.hw["local"]["device"]["ready"] = False
        with self.assertRaises(ValueError):
            routing.select(self.models, self.hw, "npu", "NPU")

    def test_low_memory_hot_battery_and_unknown_gpu(self):
        info = self.hw["sensors"]
        for changes, reason in [
            ({"available": 4 * GIB}, "RAM"),
            ({"cpuTemp": 93}, "cool"),
            ({"throttle": True}, "cool"),
            ({"unplugged": True, "battery": 5}, "power"),
        ]:
            with self.subTest(changes=changes), patch.dict(info, changes):
                with self.assertRaisesRegex(ValueError, reason):
                    routing.select(self.models, self.hw, "balanced", "CPU", self.model.key)
        self.hw.update(unified=False, gpuFree=None)
        with self.assertRaisesRegex(ValueError, "VRAM"):
            routing.select(self.models, self.hw, "balanced", "GPU", self.model.key)
        self.assertEqual(
            routing.select(self.models, self.hw, "balanced", "Auto", self.model.key)[1], "CPU"
        )

    def test_task_compatibility_and_specialist_priority(self):
        self.loose("Qwen-Coder-3B-Q4_K_M.gguf", WEIGHTS + b"code")
        self.loose("Deepseek-R1-Q4_K_M.gguf", WEIGHTS + b"logic")
        models = inventory.discover()
        self.assertIn("Coder", routing.select(models, self.hw, "coding", "Auto")[0].title)
        self.assertIn("Deepseek", routing.select(models, self.hw, "reasoning", "Auto")[0].title)
        for goal in ["transcribe", "vision", "npu", "speech", "music", "image", "bad"]:
            with self.subTest(goal=goal), self.assertRaises(ValueError):
                routing.select(self.models, self.hw, goal, "Auto", self.model.key)
        with self.assertRaisesRegex(ValueError, "no longer"):
            routing.select(models, self.hw, "balanced", "Auto", "stale")

    def test_npu_threshold_includes_headroom(self):
        self.hw["sensors"]["available"] = 10 * GIB
        self.assertEqual(routing.plan(self.npu,"NPU",self.hw,[])["blocked"],"")
        self.hw["sensors"]["available"] -= 1
        self.assertIn("RAM",routing.plan(self.npu,"NPU",self.hw,[])["blocked"])

    def test_autoroute_does_not_mutate_hardware(self):
        self.hw["sensors"]["unplugged"] = True
        options = routing.options(self.models, self.hw)
        choices = routing.suggestions(self.models, self.hw, options)
        self.assertEqual(choices["Auto"]["balanced"]["device"], "NPU")
        self.assertEqual(choices["CPU"]["private"]["device"], "CPU")
        self.assertIsNone(choices["NPU"]["vision"])
        self.assertIsNone(choices["Auto"]["fastest"])
        self.assertEqual(self.hw["runtimes"], {})

    def test_concurrent_runs_reserve_memory_and_block_removal(self):
        import workloads

        self.managed()
        models = inventory.discover()
        with workloads.reserve(models, self.hw, "balanced", "CPU", UID):
            with self.assertRaisesRegex(ValueError, "active"):
                with workloads.reserve(models, self.hw, "balanced", "CPU", UID):
                    self.fail()
            with self.assertRaisesRegex(ValueError, "in use"):
                maintenance.remove(UID, models[UID].signature)
            with workloads.reserve(self.models, self.hw, "npu", "NPU", "npu-4"):
                self.assertEqual(set(workloads.busy_devices()), {"CPU", "NPU"})
        self.assertFalse(workloads.busy_devices())
        self.hw["sensors"]["available"] = 11 * GIB
        with workloads.reserve(models, self.hw, "balanced", "CPU", UID):
            with self.assertRaisesRegex(ValueError, "RAM"):
                with workloads.reserve(self.models, self.hw, "npu", "NPU", "npu-4"):
                    self.fail()

    def test_catalog_cpu_plan_does_not_require_podman_or_32k_cache(self):
        row = sample_row()
        row["kv"] = 64 * GIB
        hw = hardware.for_catalog(self.hw, self.hw["native"], "CPU")
        plan = hardware.plan(hw, row, row["quants"][0], {})
        self.assertEqual(plan["rank"], 0)
        self.assertEqual(plan["device"], 0)
        self.assertIn("chat", hw["runtimes"])
        self.assertNotIn("chat", self.hw["runtimes"])
        self.hw["native"]["vision"] = False
        self.assertNotIn("vision", hardware.for_catalog(self.hw, self.hw["native"])["runtimes"])

    def test_server_arguments_and_correctness_grading(self):
        cmd, addr, key = inference.server_command(self.model, "CPU", self.hw, self.home, False)
        self.assertIn("--offline", cmd)
        self.assertIn("--no-webui", cmd)
        self.assertIn("--api-key-file", cmd)
        self.assertNotIn(key, cmd)
        self.assertEqual(cmd[cmd.index("--device") + 1], "none")
        self.assertNotIn("0.0.0.0", cmd)
        self.assertTrue(addr.endswith(".sock"))
        cmd, *_ = inference.server_command(self.model, "GPU", self.hw, self.home, False)
        self.assertIn("Vulkan0", cmd)
        with self.assertRaisesRegex(ValueError, "projector"):
            inference.server_command(self.model, "GPU", self.hw, self.home, True)
        self.assertTrue(inference.answer_correct("The answer is 55.", "55"))
        self.assertFalse(inference.answer_matches("The answer is 55.", "55"))
        for bad in ("It is not 55.", "155", "55 is wrong", "-55", "wrong, 55"):
            self.assertFalse(inference.answer_correct(bad, "55"), bad)

    def test_validate_playground_inputs(self):
        for request in (
            {"goal": {}},
            {"device": 1},
            {"text": []},
            {"key": []},
            {"text": "a" * 3001},
            {"benchmark": "1"},
        ):
            with self.assertRaises(ValueError):
                inference.execute(request)
        with self.assertRaisesRegex(ValueError, "vision"):
            inference.run(self.model, "CPU", self.hw, "Question", image="test.jpg")
        with self.assertRaisesRegex(ValueError, "PNG"):
            inference.image_input(self.path)
        image = self.write(self.home / "test.png", b"\x89PNG\r\n\x1a\nimage")
        self.assertTrue(inference.image_input(image).startswith("data:image/png;base64,"))
        with self.assertRaises(ValueError):
            inference.run(self.model, "CPU", self.hw, " ")

    def test_native_streaming_delta_and_ttft(self):
        events = [{"choices": [{"delta": {"content": piece}}]} for piece in ("On", " device")]
        events.append({"usage": {"completion_tokens": 2}, "timings": {"predicted_per_second": 17.3}})
        stream = BytesIO(
            b"".join(b"data: " + json.dumps(e).encode() + b"\n\n" for e in events) + b"data: [DONE]\n\n"
        )
        stream.status = 200
        output = []
        with patch.object(inference, "LocalConnection") as cls:
            conn = cls.return_value.__enter__.return_value
            conn.getresponse.return_value = stream
            reply = inference.ask(1234, "key", "question", 64, stream=output.append)
        self.assertEqual(reply["text"], "On device")
        self.assertEqual(output, ["On", " device"])
        self.assertEqual(reply["tps"], 17.3)
        self.assertEqual(reply["tokens"], 2)
        self.assertGreaterEqual(reply["ttft"], 0)


class MaintenanceTests(Isolated):
    def test_update_review_and_stale_protection(self):
        self.managed()
        row = sample_row(file_record(WEIGHTS + b"better"))
        row["sha"] = "d" * 40
        with patch.object(catalog, "detail", return_value=row):
            self.assertIn("1 update", desk.command("updates"))
        public = maintenance.updates()["rows"][0]
        self.assertNotIn("spec", public)
        self.assertEqual(public["remaining"], len(WEIGHTS) + 6)
        self.assertEqual(maintenance.update_spec(UID, row["sha"]), dict(row=row))
        with patch.object(catalog, "detail", side_effect=TimeoutError()):
            maintenance.check_updates()
        self.assertEqual(maintenance.updates()["errors"], 1)
        self.assertTrue(maintenance.updates()["rows"][0]["stale"])
        with patch.object(catalog, "detail", return_value=sample_row()):
            maintenance.check_updates()
        self.assertFalse(maintenance.updates()["rows"])
        with self.assertRaises(ValueError):
            maintenance.update_spec(UID, row["sha"])
        self.assertEqual(scout.installed()[UID]["revision"], REV)

    def test_update_matching_hash_is_ignored(self):
        self.managed()
        row = sample_row()
        row["sha"] = "f" * 40
        with patch.object(catalog, "detail", return_value=row):
            maintenance.check_updates()
        self.assertEqual(maintenance.updates()["rows"], [])

    def test_invalid_receipt_cannot_purge(self):
        self.managed()
        maintenance.remove(UID, self.one().signature)
        receipt = self.data / "removed" / (UID + ".json")
        info = catalog.read(receipt)
        info["files"].append(["extra", 4, "a" * 64])
        self.write(self.data / "removed" / UID / "extra", b"data")
        catalog.save(receipt, info)
        with self.assertRaisesRegex(ValueError, "recovery record"):
            maintenance.purge(UID, str(info["at"]))
        self.assertTrue((self.data / "removed" / UID / "extra").is_file())

    def test_rollback_on_failed_remove(self):
        path = self.managed()
        save = catalog.save

        def fail(index, records):
            if index == scout.LIB:
                raise OSError("disk error")
            save(index, records)

        with patch.object(catalog, "save", side_effect=fail), self.assertRaises(OSError):
            maintenance.remove(UID, self.one().signature)
        self.assertTrue(path.is_file())
        self.assertIn(UID, scout.installed())
        self.assertFalse(maintenance.removed())

    def test_offline_mode_fails_closed_and_keeps_cached_browse(self):
        desk.command("preference", "autoUpdates", "on")
        desk.command("preference", "online", "off")
        self.assertEqual(maintenance.settings(), {"autoUpdates": False, "online": False, "coolMode": False})
        catalog.save(self.cache / "popular.json", dict(schema=2, rows=[sample_row()], time=100))
        with (
            patch.object(catalog, "get", side_effect=AssertionError("network forbidden")),
            patch.object(catalog, "emit") as emit,
        ):
            desk.command("browse", "", "refresh", "CPU")
            self.assertTrue(emit.call_args.args[0]["stale"])
            self.assertEqual(len(emit.call_args.args[0]["rows"]), 1)
            for args in [
                ("updates",),
                ("fix", "podman"),
                ("download", "popular"),
                ("repair", UID),
                ("upgrade", UID, REV),
                ("npu", "4"),
                ("control", UID, "resume"),
            ]:
                with self.subTest(args=args), self.assertRaisesRegex(ValueError, "Offline"):
                    desk.command(*args)
        with self.assertRaises(ValueError):
            desk.command("preference", "unrecognized", "on")
        desk.command("preference", "online", "on")
        self.assertTrue(maintenance.settings()["online"])

    def test_pending_transfer_requires_pause_before_offline(self):
        key = transfers.enqueue(dict(row=sample_row()))
        with self.assertRaisesRegex(ValueError, "Pause"):
            desk.command("preference", "online", "off")
        desk.command("control", key, "pause")
        desk.command("preference", "online", "off")
        self.assertFalse(maintenance.settings()["online"])

    def test_diagnostic_report_excludes_private_fields(self):
        self.managed()
        self.loose("private-name-Q5.gguf", WEIGHTS + b"other")
        self.hw.update(secret="do-not-export")
        self.hw["sensors"]["cpu"] = "private chip"
        self.hw["runtimes"] = {"chat": {"key": "do-not-export"}, "untrusted": {}}
        report = maintenance.diagnostics(self.hw, inventory.discover())
        self.assertEqual(report["managed"], 1)
        self.assertEqual(report["external"], 1)
        self.assertEqual(report["runtimes"], ["chat"])
        result = desk.command("export")
        self.assertIn("Downloads", result)
        raw = next((self.home / "Downloads").glob("*.json")).read_text()
        self.assertEqual(json.loads(raw), report)
        for protected in [
            str(self.home),
            UID,
            REPO,
            "do-not-export",
            "untrusted",
            "private",
            "model.gguf",
            file_record()[2],
        ]:
            self.assertNotIn(protected, raw)

    def test_dashboard_and_no_shell_fallback(self):
        self.managed()
        with patch.object(scout, "container", side_effect=ValueError("lookup failed")):
            board = desk.command("dashboard")
            self.assertIsNone(board["models"][0]["running"])
            self.assertEqual(board["picks"]["CPU"]["balanced"]["key"], UID)
        with patch.object(maintenance.subprocess, "Popen") as launch:
            with self.assertRaisesRegex(ValueError, "status changed"):
                desk.command("fix", "unapproved")
            launch.assert_not_called()

    def test_main_interface_rejects_malformed_payload_without_echo(self):
        for data in [
            "null",
            "[]",
            '["PRIVATE"]',
            '{"text":"PRIVATE", "benchmark":4}',
            "{" + "x" * 70000,
        ]:
            result = subprocess.run(
                [sys.executable, "-B", str(catalog.ROOT / "desk.py"), "run"],
                text=True,
                input=data,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=20,
                check=True,
            )
            self.assertIn("error", json.loads(result.stdout))
            self.assertNotIn("PRIVATE", result.stdout)
            self.assertFalse(result.stderr)

    def test_sensor_sampling_and_missing_values(self):
        sysfs = self.home / "sys"
        proc = self.home / "proc"
        bat = sysfs / "power_supply/BAT0"
        for file, data in {
            "type": "Battery",
            "status": "Discharging",
            "capacity": "17",
            "current_now": "1200000",
            "voltage_now": "12000000",
        }.items():
            self.write(bat / file, data.encode())
        self.write(proc / "cpuinfo", b"model name : Test Chip")
        self.write(sysfs / "thermal/thermal_zone1/type", b"x86_pkg_temp")
        self.write(sysfs / "thermal/thermal_zone1/temp", b"88000")
        with patch.multiple(telemetry, SYS=sysfs, PROC=proc):
            data = telemetry.sample(0)
            self.assertEqual(data["watts"], 14.4)
            self.assertTrue(data["hot"])
            self.assertTrue(data["low"])
            self.assertEqual(data["cpu"], "Test Chip")
            self.assertIsNone(data["gpuLoad"])
            self.assertIsNone(data["npuLoad"])
            self.assertIsNone(data["cpuLoad"])

    def test_utilization_counters_and_resets(self):
        first = dict(
            total=100,
            idle=20,
            npu=0,
            gpu=None,
            gpuIdle=0,
            at=4,
            gpuMHz=600,
            npuMHz=500,
            npuMemory=100,
            throttle=False,
        )
        last = dict(first, total=120, idle=25, npu=125000, gpuIdle=800, at=5)
        data = telemetry.utilization(first, last)
        self.assertEqual(data["cpuLoad"], 75)
        self.assertEqual(data["npuLoad"], 12.5)
        self.assertEqual(data["gpuLoad"], 20)
        self.assertEqual(data["gpuActivity"], "GT awake")
        self.assertIsNone(telemetry.utilization(last, first)["npuLoad"])
        self.assertEqual(telemetry.utilization(first, dict(last, gpu=45))["gpuLoad"], 45)


class NpuSpeechTests(Isolated):
    def test_manifest_and_runtime_requirements(self):
        key = "whisper-tiny"
        bundle = local_models.bundles()[key]
        self.assertEqual(local_models.bundle_info(key)["kind"], "transcribe")
        self.assertEqual(bundle["repo"], "OpenVINO/whisper-tiny-int8-ov")
        self.assertRegex(bundle["sha"], "^[a-f0-9]{40}$")
        self.assertLess(sum(f[1] for f in bundle["files"]), 50 * 1024**2)
        for name, size, digest in bundle["files"]:
            self.assertEqual(name, Path(name).name)
            self.assertGreater(size, 0)
            self.assertTrue(inventory.DIGEST.fullmatch(digest))
        files = {r[0] for r in bundle["files"]}
        self.assertTrue(
            {"openvino_encoder_model.bin", "openvino_decoder_model.bin", "tokenizer.json"} <= files
        )
        with patch.object(local_models, "probe", return_value=dict(ready=True, whisper=False)):
            option = next(m for m in local_models.inventory(12 * GIB)["models"] if m["key"] == key)
            self.assertFalse(option["ready"])
            self.assertFalse(option["local"])

    def test_speech_is_distinct_from_chat(self):
        key = "whisper-tiny"
        info = dict(local_models.NPU_SPEECH[key], files=[file_record(WEIGHTS, "encoder.bin")])
        with patch.object(local_models, "NPU_SPEECH", {key: info}):
            self.write(local_models.NPU / "whisper-tiny-int8-ov" / "encoder.bin", WEIGHTS)
            model = self.one()
            self.assertEqual(model.kind, "transcribe")
            self.assertFalse(routing.devices(model, self.hw))
            self.hw["local"]["device"]["whisper"] = True
            self.assertEqual(routing.devices(model, self.hw), ["NPU"])
            with self.assertRaises(ValueError):
                routing.select({model.key: model}, self.hw, "npu", "NPU")
            with patch.object(
                inference, "npu_transcribe", return_value=dict(text="hello")
            ) as transcribe:
                result = inference.execute(dict(goal="transcribe", device="NPU", text="recording.wav"))
            transcribe.assert_called_once()
            self.assertEqual(result["text"], "hello")
            self.assertEqual(result["title"], "Whisper Tiny")
            self.assertEqual(result["device"], "NPU")
            self.assertFalse((self.cache / "benchmarks.json").exists())

    def test_block_remote_audio_and_long_inputs(self):
        with self.assertRaisesRegex(ValueError, "local"):
            inference.npu_transcribe(None, "https://example.org/input.wav", lambda s: None)
        audio = self.write(self.home / "audio.wav", b"audio")
        with patch.object(inference, "owned_process") as worker:
            child = worker.return_value.__enter__.return_value
            child.returncode = 0
            child.communicate.return_value = (b"0" * (16000 * 4 * 300 + 1), None)
            with self.assertRaisesRegex(ValueError, "5 minutes"):
                inference.npu_transcribe(None, str(audio), lambda s: None)
            cmd = worker.call_args.args[0]
            self.assertEqual(cmd[cmd.index("-protocol_whitelist") + 1], "file,pipe")

    def test_offline_worker_never_opens_network(self):
        transfers.enqueue({"npu": "whisper-tiny"})
        maintenance.preference("online", "off")
        with patch.object(catalog, "get", side_effect=AssertionError("Network contacted")):
            transfers.drain()
        self.assertEqual(transfers.snapshot()[0]["state"], "paused")

    def test_repair_cancel_and_purge_npu(self):
        spec = dict(
            local_models.NPU_SPEECH["whisper-tiny"], files=[file_record(WEIGHTS, "encoder.bin")]
        )
        with (
            patch.object(local_models, "NPU_SPEECH", {"whisper-tiny": spec}),
            patch.object(catalog, "revision_info", return_value={}),
        ):
            transfers.enqueue(dict(npu="whisper-tiny"))
            with loopback():
                transfers.drain()
            model = self.one()
            self.assertEqual(transfers.snapshot()[0]["state"], "complete")
            self.assertEqual(model.key, "npu-whisper-tiny")
            self.assertTrue(model.managed)
            transfers.enqueue(maintenance.repair_spec(model.key))
            key = transfers.snapshot()[-1]["id"]
            transfers.control(key, "cancel")
            transfers.drain()
            self.assertEqual(self.one().parts[0].path.read_bytes(), WEIGHTS)
            maintenance.remove(model.key, model.signature)
            maintenance.purge(model.key, str(maintenance.removed()[0]["at"]))
            self.assertFalse(inventory.discover())

    def test_corrupt_download_index_is_preserved(self):
        path = self.write(transfers.root() / "jobs.json", b"not json")
        with self.assertRaisesRegex(ValueError, "index"):
            transfers.enqueue(dict(npu="4"))
        self.assertEqual(path.read_bytes(), b"not json")


if __name__ == "__main__":
    unittest.main()
