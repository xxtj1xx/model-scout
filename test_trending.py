"""Trending picks are judged from files and memory, never from a list of names."""
import io
import json
from unittest.mock import patch

import catalog
import hardware
import maintenance
import model_files
import routing
import test_v3
import transfers
import trending
from test_scan import gguf

GIB = catalog.GIB


def q(label, size, mark, name=None):
    return dict(label=label, size=size, files=[[name or f"{label}.gguf", size, mark * 64]])


def row(repo, quants, **extra):
    base = dict(repo=repo, group=0, task="text-generation", sha="c" * 40, kv=0, basis="", arch="future9",
                params=30 * 10**9, ctx=32768, gated=False, license="mit", public=True, recipe="", date="2026-12-01",
                downloads=10, likes=1, quants=quants, family=trending.slug(repo), trend=10.0)
    return {**base, **extra}


class TrendingTests(test_v3.Isolated):
    def setUp(self):
        super().setUp()
        self.hw["native"]["lazy"] = True
        self.enterContext(patch.object(routing, "runtime_gap", return_value=""))
        profile = {**hardware.profile(), "total": 32 * GIB, "free": 6 * GIB, "disk": 900 * GIB}
        self.enterContext(patch.object(hardware, "profile", side_effect=lambda: dict(profile)))
        self.machine = trending.machine()

    def test_reuploads_count_as_one_model(self):
        rows = [dict(id="fan/Orb-30B-Uncensored-GGUF", trendingScore=90, tags=["base_model:fan/Orb-30B-Uncensored"]),
                dict(id="pack/Orb-30B-GGUF", trendingScore=80, tags=["base_model:lab/Orb-30B"]),
                dict(id="lab/Orb-300B-GGUF", trendingScore=5, tags=[]),
                dict(id="lab/Voice-GGUF", trendingScore=999, pipeline_tag="text-to-speech"),
                dict(id="../bad", trendingScore=999)]
        found = trending.families(rows)
        self.assertEqual([(f["family"], f["score"]) for f in found], [("orb-30b", 170), ("orb-300b", 5)])
        self.assertEqual(found[0]["repos"][0], "pack/Orb-30B-GGUF")

    def test_choice_uses_the_whole_machine_and_leaves_room(self):
        item = row("a/Orb-30B-GGUF", [q("Q2_K", 10 * GIB, "1"), q("Q3_K_M", 13 * GIB, "2"), q("Q4_K_S", 16 * GIB, "3"),
                                      q("Q4_K_M", 17 * GIB, "4"), q("Q8_0", 30 * GIB, "5")])
        hardware.present(dict(rows=[item]), self.machine)
        self.assertEqual(trending.choose(item, self.machine), (3, ""))
        self.assertEqual(item["quants"][3]["rank"], 1)

    def test_reasons(self):
        cases = [(row("a/Big-GGUF", [q("Q4_K_M", 90 * GIB, "1")]), "Too big for this machine"),
                 (row("a/Tiny-GGUF", [q("Q2_K", 2 * GIB, "1")], params=8 * 10**9), "Only very low-quality sizes fit"),
                 (row("a/Lic-GGUF", [q("Q4_K_M", 2 * GIB, "1")], public=False), "License needs a check")]
        for item, why in cases:
            hardware.present(dict(rows=[item]), self.machine)
            self.assertEqual(trending.choose(item, self.machine), (None, why))
        self.machine["gap"] = lambda arch: "missing"
        self.assertIn("llama.cpp", trending.choose(cases[0][0], self.machine)[1])

    def test_streamed_table_makes_a_large_download_fit(self):
        header, size = gguf([("blk.0", 5 * GIB, 5), (model_files.LOOKUP, 25 * GIB, 9)], {"general.architecture": "future9"})
        item = row("a/Orb-30B-GGUF", [q("Q4_K_M", len(header) + size, "1")])
        seen = []

        def reply(request, timeout):
            seen.append(request)
            return io.BytesIO(header)
        known = {}
        with patch.object(trending, "urlopen", side_effect=reply):
            trending.measure(item, self.machine, known)
        self.assertEqual(known, {"1" * 64: 25 * GIB})
        self.assertTrue(seen[0].get_header("Range").startswith("bytes=0-"))
        self.assertEqual(trending.choose(hardware.present(dict(rows=[item]), self.machine)["rows"][0], self.machine)[1],
                         "Too big for this machine")
        trending.apply([item], known)
        hardware.present(dict(rows=[item]), self.machine)
        self.assertEqual(trending.choose(item, self.machine), (0, ""))
        self.assertLess(item["quants"][0]["host"], 9 * GIB)

    def test_broken_header_is_an_error_not_a_guess(self):
        with patch.object(trending, "urlopen", return_value=io.BytesIO(b"GGUF" + b"\1" * 40)):
            with self.assertRaises(ValueError):
                trending.table("a/b", "c" * 40, ["x.gguf", GIB, "1" * 64])

    def test_offline_and_failures_keep_the_last_list(self):
        with patch.object(maintenance, "settings", return_value=dict(online=False)), \
             patch.object(catalog, "get", side_effect=AssertionError):
            self.assertIn("Offline", trending.listing()["error"])
        old = dict(schema=trending.SCHEMA, time=5, rows=[row("a/Orb-30B-GGUF", [q("Q4_K_M", 4 * GIB, "1")])])
        catalog.save(self.cache / "trending.json", old)
        with patch.object(maintenance, "settings", return_value=dict(online=True)), \
             patch.object(catalog, "get", side_effect=OSError):
            result = trending.listing()
        self.assertIn("last list", result["error"])
        self.assertEqual(result["rows"][0]["name"], "Orb-30B")
        self.assertEqual(json.loads((self.cache / "trending.json").read_text()), old)
        spec = transfers.cached_request("trending", "a/Orb-30B-GGUF", "c" * 40, "0", "", result["rows"][0]["fingerprint"], "CPU")
        self.assertEqual(spec["row"]["quants"][0]["label"], "Q4_K_M")

    def test_dense_models_are_marked_slow_and_experts_are_not(self):
        big = q("Q4_K_M", 16 * GIB, "1")
        self.assertTrue(trending.slow(row("a/Orb-30B-GGUF", []), big, self.machine))
        self.assertFalse(trending.slow(row("a/Orb-30B-A3B-GGUF", []), big, self.machine))
