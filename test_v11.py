"""Offline regression tests for Model Scout 11.0 features."""

import io
import math
import struct
import tempfile
import threading
import time
import unittest
import wave
from pathlib import Path
from unittest.mock import MagicMock, patch

import catalog
import inference
import test_v4
import voice_assistant


def _pcm_frame(amp, freq=440.0, samples=1600, rate=16000):
    if amp <= 0:
        return b"\x00\x00" * samples
    vals = [int(amp * math.sin(2.0 * math.pi * freq * i / rate)) for i in range(samples)]
    return struct.pack(f"<{samples}h", *vals)


class VoiceAssistantTests(test_v4.Isolated):
    def test_pcm_rms_and_vad_auto_stop_writes_valid_wav(self):
        quiet = _pcm_frame(40)
        loud = _pcm_frame(4000)
        self.assertLess(voice_assistant.pcm_rms(quiet), 50)
        self.assertGreater(voice_assistant.pcm_rms(loud), 2500)

        # 3 quiet frames, 4 speech frames, 15 silence frames (1.5 s > 1.0 s tail)
        stream = io.BytesIO(quiet * 3 + loud * 4 + quiet * 15)
        fake_proc = MagicMock()
        fake_proc.stdout = stream
        fake_proc.poll.return_value = 0
        fake_ctx = MagicMock()
        fake_ctx.__enter__.return_value = fake_proc
        fake_ctx.__exit__.return_value = False

        with tempfile.TemporaryDirectory() as tmp:
            wav_path = Path(tmp) / "vad.wav"
            with patch.object(inference, "owned_process", return_value=fake_ctx):
                info = voice_assistant.vad_record(wav_path, max_seconds=10, silence_seconds=1.0, min_rms=300.0)
            self.assertTrue(info["speechDetected"])
            self.assertTrue(info["autoStopped"])
            self.assertEqual(wav_path.stat().st_mode & 0o777, 0o600)
            with wave.open(str(wav_path), "rb") as wf:
                self.assertEqual(wf.getnchannels(), 1)
                self.assertEqual(wf.getsampwidth(), 2)
                self.assertEqual(wf.getframerate(), 16000)
                self.assertGreater(wf.getnframes(), 0)
            # Stopped early before draining all 22 frames (should stop at 3+4+10 = 17 frames)
            self.assertLess(info["duration"], 2.0)

    def test_sentence_split_and_barge_in_interruption(self):
        text = "Hi! This is sentence one with enough detail. This is sentence two! And sentence three."
        parts = voice_assistant.split_sentences(text, max_chunk=80)
        self.assertGreaterEqual(len(parts), 2)
        self.assertTrue(all(len(p) <= 80 for p in parts))

        synth_calls = []

        def fake_synth(cmd, input="", env=None, timeout=90):
            target = Path(cmd[-1])
            target.write_bytes(b"RIFF" + b"\x00" * 60)
            synth_calls.append(input)

        class FakePlayProc:
            def __init__(self, *args, **kwargs):
                self._started = time.monotonic()
                self.returncode = 0
                self.terminated = False

            def poll(self):
                if self.terminated:
                    return -15
                return None if (time.monotonic() - self._started) < 0.5 else 0

            def terminate(self):
                self.terminated = True

            def wait(self, timeout=2):
                return self.returncode

            def kill(self):
                self.terminated = True

        fake_ctx_mgr = MagicMock()
        fake_ctx_mgr.__enter__.side_effect = lambda: FakePlayProc()
        fake_ctx_mgr.__exit__.return_value = False

        # Trigger barge-in shortly after playback begins
        def trigger_barge():
            time.sleep(0.12)
            voice_assistant.stop_speak()

        dummy_reserve = MagicMock()
        dummy_reserve.__enter__.return_value = (MagicMock(title="Kokoro"), "CPU", "local")
        dummy_reserve.__exit__.return_value = False

        t = threading.Thread(target=trigger_barge)
        t.start()
        with (
            patch.object(voice_assistant.workloads, "reserve", return_value=dummy_reserve),
            patch.object(inference, "speech_output", side_effect=fake_synth),
            patch.object(inference, "owned_process", return_value=fake_ctx_mgr),
        ):
            res = voice_assistant.stream_speak(
                "First complete sentence spoken aloud here. Second complete sentence spoken aloud here. Third sentence."
            )
        t.join(timeout=2)
        self.assertTrue(res["played"])
        self.assertTrue(res["interrupted"])
        self.assertLess(res["spokenSentences"], res["totalSentences"])
        self.assertGreaterEqual(len(synth_calls), 2)

    def test_transcribe_segments_and_summary(self):
        with tempfile.TemporaryDirectory(dir=str(Path.home())) as tmp:
            audio = Path(tmp) / "meeting.wav"
            voice_assistant.write_pcm_wav(audio, _pcm_frame(1000, samples=1600), rate=16000)

            def fake_run(cmd, **kwargs):
                out_pat = Path(cmd[-1])
                for i in range(2):
                    voice_assistant.write_pcm_wav(
                        out_pat.parent / f"seg-{i:03d}.wav", _pcm_frame(1000, samples=1600), rate=16000
                    )
                res = MagicMock()
                res.returncode = 0
                return res

            dummy_reserve = MagicMock()
            dummy_reserve.__enter__.return_value = (MagicMock(title="Whisper"), "CPU", "local")
            dummy_reserve.__exit__.return_value = False

            import conversation

            with (
                patch.object(voice_assistant.shutil, "which", return_value="/usr/bin/ffmpeg"),
                patch.object(voice_assistant.subprocess, "run", side_effect=fake_run),
                patch.object(voice_assistant.workloads, "reserve", return_value=dummy_reserve),
                patch.object(inference, "run", side_effect=[dict(text="Kickoff agreed."), dict(text="Ship v11 Friday.")]),
                patch.object(conversation, "reply", return_value=dict(text="**Summary**\nAgreed to ship v11 Friday.")),
            ):
                out = voice_assistant.transcribe_segments(str(audio), segment_seconds=30, summarize=True)

            self.assertEqual(out["segmentCount"], 2)
            self.assertIn("[00:00–00:30] Kickoff agreed.", out["transcript"])
            self.assertIn("[00:30–01:00] Ship v11 Friday.", out["transcript"])
            self.assertIn("ship v11 Friday", out["summary"])


if __name__ == "__main__":
    unittest.main()
