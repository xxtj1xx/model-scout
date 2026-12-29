"""Timestamped, resumable local recording jobs. Never copy the full media file."""
import json
import math
import os
from pathlib import Path
import subprocess as sp
import tempfile
import wave

import inference
import inventory
import telemetry
import voice_assistant as voice
import work_store as store
import workloads

CHUNK = 60
MAX_DURATION = 2 * 3600
MAX_BYTES = 512 * 1024**2
FORMATS = "wav,mp3,flac,ogg,mov,mp4,m4a,3gp,3g2,mj2,matroska,webm"
LOCAL = ["-v","error","-protocol_whitelist","file","-format_whitelist",FORMATS]


def _source(req):
    path=voice._validate_audio_path(req["path"],maximum=MAX_BYTES)
    if inventory.fingerprint(path)!=req["stamp"]:
        raise ValueError("Recording changed · submit a new job")
    return path


def prepare(req):
    path=voice._validate_audio_path(req.get("path"),maximum=MAX_BYTES)
    payload=dict(path=str(path),stamp=inventory.fingerprint(path),link=req.get("link") is True)
    result=sp.run(["ffprobe",*LOCAL,"-select_streams","a:0","-show_entries",
                   "stream=index,duration:format=duration","-of","json",str(path)],
                  stdin=sp.DEVNULL,stdout=sp.PIPE,stderr=sp.DEVNULL,timeout=12)
    try:
        data=json.loads(result.stdout[:32768])
        duration=float(data["streams"][0].get("duration") or data["format"]["duration"])
    except (ValueError,TypeError,IndexError,KeyError) as exc:
        raise ValueError("No audio stream with a known duration") from exc
    if result.returncode or not math.isfinite(duration) or not 0<duration<=MAX_DURATION:
        raise ValueError("Choose a recording up to two hours")
    _source(payload)
    payload.update(duration=duration,chunk=CHUNK)
    return payload,math.ceil(duration/CHUNK)


def _extract(req,index,folder):
    source=_source(req)
    chunk=store.number(req["chunk"],10,120)
    start=chunk*store.number(index,0,MAX_DURATION//chunk-1)
    if start>=req["duration"]:
        raise ValueError("No such segment")
    target=Path(folder)/"segment.wav"
    # Seeking at the input bounds decode work even near the end of a recording.
    cmd=["ffmpeg","-nostdin",*LOCAL,"-ss",str(start),"-i",str(source),"-t",str(chunk),
         "-map","0:a:0","-vn","-sn","-dn","-ac","1","-ar",str(voice.RATE),
         "-c:a","pcm_s16le","-threads","1","-map_metadata","-1",str(target)]
    result=sp.run(cmd,stdin=sp.DEVNULL,stdout=sp.DEVNULL,stderr=sp.DEVNULL,timeout=45)
    _source(req)
    if result.returncode or not target.is_file():
        raise ValueError("Could not decode the requested audio segment")
    with wave.open(str(target),"rb") as audio:
        seconds=audio.getnframes()/voice.RATE
    if seconds<=0 or seconds>chunk+.1 or seconds+.5<min(chunk,req["duration"]-start):
        raise ValueError("Incomplete audio segment · check the recording")
    return target,start,min(req["duration"],start+seconds)


def transcribe(req,index,notify,folder):
    if req["link"] and index==0:
        store.save(folder/"source.json",req)
    with tempfile.TemporaryDirectory(prefix="scout-recording-") as tmp:
        wav,start,end=_extract(req,index,tmp)
        label=f"[{voice._fmt_ts(start)}–{voice._fmt_ts(math.ceil(end))}]"
        models=inventory.discover()
        hw=telemetry.overview()
        with workloads.reserve(models,hw,"transcribe","Auto","",preempt=False) as (model,device,_):
            notify(f"Transcribing {label} · {device}")
            answer=inference.run(model,device,hw,str(wav),notify=notify)
        text=store.text(answer.get("text",""),10000,empty=True)
        _source(req)
        return dict(index=index,start=start,end=round(end,3),label=label,text=text,
                    device=device,model=model.title,linked=req["link"])


def play(folder,index):
    if not folder or not (folder/"source.json").is_file():
        raise ValueError("No recording link retained")
    req=store.load(folder/"source.json")
    with tempfile.TemporaryDirectory(prefix="scout-play-") as tmp:
        wav,_,_=_extract(req,index,tmp)
        with inference.owned_process(["pw-play",str(wav)],dict(os.environ)) as child:
            if child.wait(timeout=CHUNK+15):
                raise ValueError("Playback unavailable")
    return dict(message="Playback complete")
