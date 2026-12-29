"""Offline regression tests for Model Scout 12.0 features."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import catalog
import copilot_desk
import desktop_io
import inference
import test_v4


class CopilotDeskTests(test_v4.Isolated):
    def test_timeout_removes_partial_capture(self):
        def timeout(cmd, **kwargs):
            Path(cmd[-1]).write_bytes(b"partial")
            raise copilot_desk.sp.TimeoutExpired(cmd, 10)

        with (tempfile.TemporaryDirectory() as tmp,
              patch.object(desktop_io, "captures_dir", return_value=Path(tmp)),
              patch.object(copilot_desk, "active_window_info", return_value=dict(geometry="0,0 20x20")),
              patch.object(copilot_desk.shutil, "which", return_value="grim"),
              patch.object(copilot_desk.sp, "run", side_effect=timeout)):
            with self.assertRaises(copilot_desk.sp.TimeoutExpired):
                copilot_desk.capture_active_window()
            self.assertFalse(list(Path(tmp).iterdir()))

    def test_window_question_skips_model_scout_itself(self):
        def window(title, order, space=1, **extra):
            return {"class": "foot", "title": title, "at": [order, 0], "size": [700, 800], "mapped": True,
                    "workspace": {"id": space}, "focusHistoryID": order, **extra}
        scout = window("Model Scout", 0, **{"class": "org.quickshell"})
        rows = [window("older", 3), scout, window("elsewhere", 1, space=2), window("wanted", 2)]
        def ask(clients):
            reply = lambda cmd, **_: MagicMock(returncode=0, stdout=json.dumps(clients if "clients" in cmd else scout).encode())
            with (patch.object(copilot_desk.shutil, "which", return_value="hyprctl"),
                  patch.object(copilot_desk.time, "sleep"),
                  patch.object(copilot_desk.sp, "run", side_effect=reply)):
                return copilot_desk.active_window_info()
        self.assertEqual(ask(rows)["title"], "wanted")
        with self.assertRaises(ValueError):
            ask([scout])

    def test_active_window_info_validation_and_ephemeral_cleanup(self):
        good_json = json.dumps({"class": "foot", "title": "build.sh", "at": [100, 50], "size": [900, 600]}).encode()
        bad_json = json.dumps({"class": "ghost", "title": "", "at": [0, 0], "size": [0, 0]}).encode()

        with (
            patch.object(copilot_desk.shutil, "which", return_value="/usr/bin/hyprctl"),
            patch.object(copilot_desk.sp, "run", return_value=MagicMock(returncode=0, stdout=good_json)),
        ):
            info = copilot_desk.active_window_info()
        self.assertEqual(info["geometry"], "100,50 900x600")
        self.assertEqual(info["class"], "foot")

        with (
            patch.object(copilot_desk.shutil, "which", return_value="/usr/bin/hyprctl"),
            patch.object(copilot_desk.sp, "run", return_value=MagicMock(returncode=0, stdout=bad_json)),
        ):
            with self.assertRaises(ValueError):
                copilot_desk.active_window_info()

        captured = []

        def fake_run(cmd, **kwargs):
            if cmd[0].endswith("hyprctl"):
                return MagicMock(returncode=0, stdout=good_json)
            if cmd[0].endswith("grim"):
                out = Path(cmd[-1])
                out.write_bytes(desktop_io.PNG_MAGIC + b"\x00" * 128)
                captured.append(out)
                return MagicMock(returncode=0, stdout=b"")
            return MagicMock(returncode=1, stdout=b"")

        dummy_reserve = MagicMock()
        dummy_reserve.__enter__.return_value = (MagicMock(title="SmolVLM2"), "GPU", "vision")
        dummy_reserve.__exit__.return_value = False

        # Ensure temp PNG is unlinked even when inference raises
        with (
            patch.object(copilot_desk.shutil, "which", side_effect=lambda name: f"/usr/bin/{name}"),
            patch.object(copilot_desk.sp, "run", side_effect=fake_run),
            patch.object(copilot_desk.workloads, "request_api_yield"),
            patch.object(copilot_desk.workloads, "reserve", return_value=dummy_reserve),
            patch.object(inference, "run", side_effect=ValueError("Simulated model failure")),
        ):
            with self.assertRaises(ValueError):
                copilot_desk.explain_active_window(callouts=True)

        self.assertEqual(len(captured), 1)
        self.assertFalse(captured[0].exists())

    def test_log_path_confinement_error_frames_and_bounded_tail(self):
        # Reject sensitive paths and Scout state directory
        with self.assertRaises(ValueError):
            copilot_desk.validate_log_path(str(Path.home() / ".ssh" / "config.log"))
        with self.assertRaises(ValueError):
            copilot_desk.validate_log_path(str(catalog.state_dir() / "secret.log"))

        with tempfile.TemporaryDirectory(dir=str(Path.home())) as tmp:
            log_file = Path(tmp) / "build.log"
            prefix = "INFO building module...\n" * 4000  # > 90 KiB
            tail = (
                "Traceback (most recent call last):\n"
                "  File 'main.py', line 12\n"
                "error[E0382]: borrow of moved value\n"
                "FAILED: target exited 1\n"
            )
            log_file.write_text(prefix + tail)

            sym = Path(tmp) / "link.log"
            sym.symlink_to(log_file)
            with self.assertRaises(ValueError):
                copilot_desk.validate_log_path(str(sym))

            import conversation

            with (
                patch.object(conversation, "reply", return_value=dict(text="Fix ownership.", title="Coder", device="GPU")) as rep_mock,
                patch.object(copilot_desk.shutil, "which", return_value=None),
            ):
                res = copilot_desk.analyze_log_tail(path=str(log_file), alert=True)

            self.assertEqual(res["bytesRead"], copilot_desk.MAX_LOG_TAIL_BYTES)
            self.assertTrue(any("Traceback" in f for f in res["errorFrames"]))
            self.assertTrue(any("E0382" in f for f in res["errorFrames"]))
            self.assertEqual(res["text"], "Fix ownership.")
            self.assertFalse(res["alertSent"])
            self.assertTrue(rep_mock.called)


if __name__ == "__main__":
    unittest.main()
