import shutil
import tempfile
import wave
from pathlib import Path
from unittest import skipUnless
from unittest.mock import patch
from contextlib import contextmanager
from types import SimpleNamespace

import recordings
import test_v4
import work_queue
import work_store


@skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"),"ffmpeg and ffprobe required")
class RecordingTests(test_v4.Isolated):
    def setUp(self):
        super().setUp()
        self.audio=self.home/"hour.wav"
        with wave.open(str(self.audio),"wb") as audio:
            audio.setnchannels(1)
            audio.setsampwidth(1)
            audio.setframerate(8000)
            # One hour of silence, entirely synthetic. No recording device is opened.
            minute=bytes([128])*8000*60
            for _ in range(60):
                audio.writeframesraw(minute)
            audio.writeframes(bytes([128])*4000)

    def test_seeking_and_restart(self):
        uid=work_queue.enqueue("recording",dict(path=str(self.audio),persist=True),start=False)
        job=work_queue.details(uid)
        self.assertEqual(job["total"],61)
        folder=work_queue.payload_dir(job)
        request=work_store.load(folder/"request.json")
        self.assertNotIn("source.json",[p.name for p in folder.iterdir()])
        @contextmanager
        def reserve(*args,**kwargs):
            yield SimpleNamespace(title="Test Whisper"),"CPU",""
        paths=[]
        def recognize(model,device,hw,path,notify):
            paths.append(Path(path))
            self.assertLess(Path(path).stat().st_size,2000000)
            return dict(text="Decision at the end")
        with patch.object(recordings.workloads,"reserve",reserve),patch.object(recordings.inference,"run",recognize):
            last=recordings.transcribe(request,60,lambda _:None,folder)
            first=recordings.transcribe(request,0,lambda _:None,folder)
        self.assertEqual(last["start"],3600)
        self.assertEqual(last["end"],3600.5)
        self.assertEqual(last["text"],"Decision at the end")
        self.assertEqual(first["end"],60)
        self.assertFalse(any(p.exists() for p in paths))
        self.assertFalse((folder/"source.json").exists())
        self.assertEqual(work_queue.listing()[0]["resumeMode"],"continue")
        self.audio.touch()
        with self.assertRaisesRegex(ValueError,"changed"):
            recordings.transcribe(request,1,lambda _:None,folder)

    def test_link_requires_opt_in(self):
        req,total=recordings.prepare(dict(path=str(self.audio),link=True))
        self.assertTrue(req["link"])
        with self.assertRaises(ValueError):
            recordings.play(self.home,0)
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError):
                recordings._extract(req,total,tmp)
