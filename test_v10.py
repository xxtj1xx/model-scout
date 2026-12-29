"""Offline regression tests for Model Scout 10.0 features."""

import io
import json
import os
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import arena
import catalog
import doctor
import packs
import pipelines
import profiles_mgr
import test_v4
import vitals


class ProfilesAndBundlesTests(test_v4.Isolated):
    def test_presets_capture_signed_export_import_and_tamper_rejection(self):
        applied = profiles_mgr.dispatch(dict(action="apply", id="coding-workstation"))
        self.assertEqual(applied["active"], "coding-workstation")
        self.assertEqual(vitals.preferences()["context"], 16384)
        self.assertEqual(vitals.preferences()["kvCache"], "q8_0")
        self.assertTrue(vitals.preferences()["smartRouting"])

        saved = profiles_mgr.dispatch(dict(action="save", name="Night Desk"))
        self.assertEqual(saved["saved"]["id"], "night-desk")

        # Put a fake secret key that MUST never enter the backup bundle
        api_dir = catalog.state_dir() / "api"
        api_dir.mkdir(parents=True, exist_ok=True)
        (api_dir / "key").write_text("a" * 64)

        with tempfile.TemporaryDirectory() as out_dir:
            exp = profiles_mgr.export_bundle(dest_dir=out_dir, passphrase="pw123")
            bundle_path = Path(exp["fullPath"])
            self.assertTrue(bundle_path.is_file())
            with tarfile.open(bundle_path, "r:gz") as tf:
                names = tf.getnames()
            self.assertNotIn("api/key", names)
            self.assertNotIn("key", names)

            # Wrong passphrase rejected
            with self.assertRaises(ValueError):
                profiles_mgr.import_bundle(bundle_path, passphrase="wrong")

            # Correct passphrase restores cleanly
            restored = profiles_mgr.import_bundle(bundle_path, passphrase="pw123")
            self.assertGreater(restored["restored"], 0)

            # Tampered traversal entry rejected
            bad = Path(out_dir) / "bad.tar.gz"
            with tarfile.open(bad, "w:gz") as tf:
                info = tarfile.TarInfo("../evil.json")
                data = b"{}"
                info.size = len(data)
                tf.addfile(info, io.BytesIO(data))
            with self.assertRaises(ValueError):
                profiles_mgr.import_bundle(bad)


class PacksTests(test_v4.Isolated):
    def test_builtin_pack_install_and_uninstall(self):
        installed = packs.dispatch(dict(action="install", target="rust-systems-pack"))
        self.assertTrue(any(p["id"] == "rust-systems-pack" and p["installed"] for p in installed["packs"]))
        self.assertTrue(any(p["id"] == "pack-rust-audit" for p in pipelines.listing()))
        self.assertIn("systems-edge", arena.all_suites())

        removed = packs.dispatch(dict(action="uninstall", id="rust-systems-pack"))
        self.assertFalse(any(p["id"] == "rust-systems-pack" and p["installed"] for p in removed["packs"]))
        self.assertFalse(any(p["id"] == "pack-rust-audit" for p in pipelines.listing()))
        self.assertNotIn("systems-edge", arena.all_suites())


class DoctorTests(test_v4.Isolated):
    def test_doctor_checks_permissions_privacy_sandbox_and_live_smoke(self):
        api_dir = catalog.state_dir() / "api"
        api_dir.mkdir(parents=True, exist_ok=True)
        key = api_dir / "key"
        key.write_text("b" * 64)
        os.chmod(key, 0o600)

        rep = doctor.run_doctor(live=True)
        self.assertEqual(len(rep["checks"]), 8)
        self.assertEqual(rep["failed"], 0, rep["checks"])
        self.assertTrue(rep["ok"])

        # World-readable key must fail the permissions check
        os.chmod(key, 0o644)
        bad = doctor.run_doctor(live=False)
        self.assertFalse(bad["ok"])
        perm_check = next(c for c in bad["checks"] if c["id"] == "permissions")
        self.assertEqual(perm_check["status"], "fail")


if __name__ == "__main__":
    unittest.main()
