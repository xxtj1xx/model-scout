"""The scan must judge any model from its files, never from a list of names."""
import os
import struct
from pathlib import Path
from unittest.mock import patch

import inference
import inventory
import model_files
import routing
import runtime_health
import test_v3

GIB = test_v3.GIB


def text(value):
    raw = value.encode()
    return struct.pack("<Q", len(raw)) + raw


def gguf(tensors, meta):
    """tensors: (name, bytes, elements). Data is sparse, so multi-GB shapes cost nothing."""
    out = b"GGUF" + struct.pack("<IQQ", 3, len(tensors), len(meta))
    for key, value in meta.items():
        out += text(key)
        out += struct.pack("<I", 8) + text(value) if isinstance(value, str) else struct.pack("<II", 4, value)
    offset = 0
    for name, size, elements in tensors:
        out += text(name) + struct.pack("<IQIQ", 1, elements, 0, offset)
        offset += size
    return out + b"\0" * (-len(out) % 32), offset


class ScanTests(test_v3.Isolated):
    def make(self, path, tensors, **meta):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        header, size = gguf(tensors, {k.replace("__", "."): v for k, v in meta.items()})
        with path.open("wb") as stream:
            stream.write(header)
            stream.truncate(len(header) + size)
        return path

    def split(self, folder, quant, core, *, table=True, elements=30 * 10**9):
        base = f"Future-30B-{quant}"
        first = self.make(folder / f"{base}-00001-of-00002.gguf", [("blk.0.ffn.weight", core, elements)],
                          general__architecture="future9", split__tensors__count=2, future9__nextn_predict_layers=1)
        if table:
            self.make(folder / f"{base}-00002-of-00002.gguf", [(model_files.LOOKUP, 10 * GIB, 10**9)],
                      split__tensors__count=2)
        return first

    def scan(self):
        with patch.object(model_files, "drives", return_value=[]):
            self.locations = [(("Scan", source), folder) for source, folder in model_files.scan()]
        return {m.quant: m for m in inventory.discover().values() if m.title == "Future-30B"}

    def test_streamed_table_is_not_counted_as_memory(self):
        self.split(self.home / "stuff/deep/lite", "Q2_K", 11 * GIB)
        model = self.scan()["Q2_K"]
        self.assertEqual((model.arch, model.params, model.lazy, model.mtp), ("future9", 30 * 10**9, 10 * GIB, True))
        self.hw["total"] = 30 * GIB
        self.assertIn("RAM", routing.plan(model, "CPU", self.hw, [])["blocked"])
        self.hw["native"]["lazy"] = True
        run = routing.plan(model, "CPU", self.hw, [])
        self.assertEqual(run["blocked"], "")
        self.assertLess(run["host"], 14 * GIB)

    def test_small_table_is_loaded_normally(self):
        path = self.make(self.home / "m/Small-Q4_K_M.gguf",
                         [("a.weight", GIB, 10), (model_files.LOOKUP, 2 * GIB, 10)], general__architecture="x")
        self.assertEqual(model_files.read_header(path)["lazy"], 0)

    def test_missing_table_is_borrowed_only_when_it_completes_the_model(self):
        self.split(self.home / "a", "Q2_K", 11 * GIB)
        first = self.split(self.home / "b", "Q3_K", 15 * GIB, table=False)
        found = self.scan()
        self.assertTrue(found["Q3_K"].complete)
        self.assertEqual([p.path.parent.name for p in found["Q3_K"].parts], ["b", "a"])
        cmd, *_ = inference.server_command(found["Q3_K"], "CPU", self.hw, self.home, False)
        main = Path(cmd[cmd.index("--model") + 1])
        self.assertEqual(main.name, "model-00001-of-00002.gguf")
        self.assertEqual(main.resolve(), first.resolve())
        self.assertEqual(main.with_name("model-00002-of-00002.gguf").resolve().parent.name, "a")
        # An ordinary weight shard from another quant must never be mixed in.
        self.make(self.home / "a/Future-30B-Q2_K-00002-of-00002.gguf", [("blk.1.ffn.weight", 10 * GIB, 9)],
                  split__tensors__count=2)
        self.assertEqual(self.scan()["Q3_K"].issue, "Missing shards")

    def test_same_folder_borrowed_table_uses_only_session_links(self):
        library = self.home / "quants"
        donor = self.split(library, "Q2_K", 11 * GIB)
        first = self.split(library, "Q3_K", 15 * GIB, table=False)
        table = donor.with_name(donor.name.replace("00001", "00002"))
        before = {p: inventory.fingerprint(p) for p in library.iterdir()}
        models = self.scan()
        self.assertTrue(models["Q3_K"].complete)
        session = self.home / "session-dir"
        session.mkdir()
        cmd, *_ = inference.server_command(models["Q3_K"], "CPU", self.hw, session, False)
        main = Path(cmd[cmd.index("--model") + 1])
        self.assertEqual(main.parent, session)
        self.assertEqual(main.resolve(strict=True), first)
        self.assertEqual(main.with_name("model-00002-of-00002.gguf").resolve(strict=True), table)
        # A complete, conventionally named split should still launch directly.
        cmd, *_ = inference.server_command(models["Q2_K"], "CPU", self.hw, session, False)
        self.assertEqual(Path(cmd[cmd.index("--model") + 1]), donor)
        self.assertEqual({p: inventory.fingerprint(p) for p in library.iterdir()}, before)

    def test_split_draft_and_main_get_separate_session_names(self):
        library = self.home / "quants"
        self.split(library, "Q2_K", 11 * GIB)
        self.split(library, "Q3_K", 15 * GIB, table=False)
        self.split(library, "Q4_K_M", 18 * GIB, table=False)
        models = self.scan()
        cmd, *_ = inference.server_command(models["Q4_K_M"], "GPU", self.hw, self.home, False,
                                           draft=models["Q3_K"])
        for flag, quant in (("--model", "Q4_K_M"), ("--model-draft", "Q3_K")):
            path = Path(cmd[cmd.index(flag) + 1])
            self.assertEqual(path.parent, self.home)
            for i, part in enumerate(models[quant].parts, 1):
                alias = path.with_name(path.name.replace("00001", f"{i:05}"))
                self.assertEqual(alias.resolve(strict=True), part.path)

    def test_copies_merge_and_hidden_or_tiny_files_are_ignored(self):
        for folder in ("one", "two", ".private", "node_modules/x"):
            self.make(self.home / folder / "Future-30B-Q4_K_M.gguf", [("a.weight", GIB, 10)], general__architecture="x")
        self.make(self.home / "one/tiny-Q4_K_M.gguf", [("a.weight", 1024, 10)], general__architecture="x")
        found = self.scan()
        self.assertEqual(len(inventory.discover()), 1)
        self.assertEqual(len(found["Q4_K_M"].aliases), 1)

    def test_damaged_header_is_harmless(self):
        path = self.home / "bad/Future-30B-Q4_K_M.gguf"
        path.parent.mkdir()
        for raw in (b"GGUF", b"GGUF" + struct.pack("<IQQ", 3, 2**60, 2**60), b"GGUF" + b"\xff" * 200,
                    b"GGUF" + struct.pack("<IQQ", 3, 1, 1) + struct.pack("<Q", 2**62)):
            path.write_bytes(raw)
            os.truncate(path, 60 * 1024**2)
            model = self.scan()["Q4_K_M"]
            self.assertEqual((model.params, model.lazy), (0, 0))

    def test_unsupported_architecture_names_the_runtime_that_works(self):
        self.split(self.home / "a", "Q2_K", 5 * GIB)
        model = self.scan()["Q2_K"]
        known = b"qwen2\0gemma\0granite\0"
        paths = {}
        for name, extra in (("system", b""), ("pi-stack", b"future9\0")):
            folder = self.home / name
            folder.mkdir()
            (folder / "libllama.so").write_bytes(known + extra)
            paths[name] = str(folder / "llama-server")
        self.hw["native"].update(runtime="system", lazy=True)
        with patch.object(runtime_health, "executable", side_effect=paths.get):
            self.assertIn("switch to pi-stack", routing.plan(model, "CPU", self.hw, [])["blocked"])
            self.hw["native"]["runtime"] = "pi-stack"
            self.assertEqual(routing.plan(model, "CPU", self.hw, [])["blocked"], "")
            # A build that cannot be read is not evidence against the model.
            (self.home / "pi-stack/libllama.so").write_bytes(b"stripped")
            self.assertEqual(routing.plan(model, "CPU", self.hw, [])["blocked"], "")

    def test_running_elsewhere_is_found_from_its_model_file(self):
        first = self.split(self.home / "a", "Q2_K", 5 * GIB)
        models = self.scan()
        proc = self.home / "proc"
        for pid, args in (("10", ["/opt/llama-server", "-m", str(first), "-c", "65536"]),
                          ("11", ["vim", "-m", str(first)]),
                          ("12", ["llama-server", "--model", str(first), "--alias", "scout-local"])):
            (proc / pid).mkdir(parents=True)
            (proc / pid / "cmdline").write_bytes("\0".join(args).encode() + b"\0")
        self.assertEqual(model_files.running(models.values(), proc), {models["Q2_K"].key: dict(context=65536)})
        (proc / "10/cmdline").write_bytes(b"")
        self.assertEqual(model_files.running(models.values(), proc), {})

    def test_large_general_model_beats_small_coder(self):
        self.hw["native"]["lazy"] = True
        self.split(self.home / "a", "Q2_K", 9 * GIB)
        self.make(self.home / "b/Tiny-Coder-7B-Q4_K_M.gguf", [("a.weight", 4 * GIB, 7 * 10**9)], general__architecture="x")
        self.scan()
        models = inventory.discover()
        self.assertEqual(routing.select(models, self.hw, "coding", "Auto")[0].title, "Future-30B")

    def test_measured_mapping_does_not_undo_the_estimate(self):
        self.split(self.home / "a", "Q2_K", 9 * GIB)
        model = self.scan()["Q2_K"]
        self.hw["native"]["lazy"] = True
        with patch.object(routing, "latest", return_value=dict(rss=19 * GIB)):
            self.assertLess(routing.plan(model, "CPU", self.hw, [])["host"], 12 * GIB)
