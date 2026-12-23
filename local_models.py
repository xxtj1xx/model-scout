"""Optional OpenVINO GenAI and local speech adapters."""
import json
import os
from pathlib import Path
import subprocess as sp
import sys
import tempfile

if __name__=="__main__":
    sys.path.insert(0,str(Path(__file__).resolve().parent))
import catalog
from catalog import GIB, DATA

STACK = Path.home()/"Work/pi-model-stack"
NPU = STACK/"npu"
MODELS = catalog.read(catalog.ROOT/"npu-models.json", {})
RAM = {"0.6":5, "1.7":7, "4":10}
KOKORO = STACK/"runtimes/kokoro-venv/bin/python"
WHISPER = STACK/"runtimes/whisper.cpp/build/bin/whisper-cli"
AUDIO = STACK/"models/kokoro"
ASR = STACK/"models/whisper/ggml-large-v3-turbo.bin"


def runtime():
    python = NPU/".venv/bin/python"
    env = dict(os.environ, OPENVINO_TELEMETRY_DISABLED="1", HF_HUB_OFFLINE="1",
               OMP_NUM_THREADS="2", OPENBLAS_NUM_THREADS="1")
    if python.is_file():
        libs = list((NPU/".venv/lib").glob("python*/site-packages/openvino/libs"))
        env["LD_LIBRARY_PATH"] = ":".join(map(str,[NPU/"local/usr/lib",*libs]))
    return str(python) if python.is_file() else sys.executable, env


def probe():
    nodes = list(Path("/sys/class/accel").glob("accel*"))
    name = "No NPU detected"
    for node in nodes:
        driver = (node/"device/driver").resolve().name
        if driver in ("intel_vpu","ivpu","amdxdna"):
            name = ("AMD XDNA" if driver=="amdxdna" else "Intel NPU")+" · runtime unavailable"
    python,env = runtime()
    try:
        code = """import openvino as ov, importlib.util, json
c = ov.Core()
device = next(d for d in c.available_devices if d.split('.')[0]=='NPU')
print(json.dumps([c.get_property(device,'FULL_DEVICE_NAME'),importlib.util.find_spec('openvino_genai') is not None]))"""
        result = sp.check_output([python,"-I","-c",code],env=env,timeout=12,
                                 stderr=sp.DEVNULL,text=True)
        name,ready = json.loads(result)
        return dict(name=name+(" · OpenVINO" if ready else " · GenAI missing"),ready=ready)
    except (OSError,sp.SubprocessError,ValueError):
        return dict(name=name,ready=False)


def complete(folder,files,allow_links=False):
    try:
        return bool(files) and all((allow_links or not (folder/name).is_symlink()) and (folder/name).is_file()
            and (folder/name).stat().st_size==size for name,size,_ in files)
    except OSError:
        return False


def location(spec):
    name = spec["repo"].split("/")[1]
    for folder in (NPU/name,DATA/"npu"/name,Path.home()/".cache/huggingface/hub"/(
            "models--"+spec["repo"].replace("/","--"))/"snapshots"/spec["sha"]):
        if complete(folder,spec["files"],allow_links=True):
            return folder
    return DATA/"npu"/name


def inventory(free):
    device = probe()
    options = []
    for key,spec in MODELS.items():
        folder = location(spec)
        size = sum(f[1] for f in spec["files"])
        local = complete(folder,spec["files"],allow_links=True)
        options.append(dict(key=key,title=f"Qwen3 {key}B · INT4",size=size,local=local,
                            ram=RAM[key],fits=free>=RAM[key]*GIB))
    options.sort(key=lambda x:(x["fits"],x["local"],x["ram"]),reverse=True)
    speech = []
    for key,title,files in [
        ("kokoro","Kokoro 82M · Text to speech",[KOKORO,AUDIO/"kokoro-v1.0.onnx",AUDIO/"voices-v1.0.bin"]),
        ("whisper","Whisper Large v3 Turbo · Transcribe",[WHISPER,ASR])]:
        if all(f.is_file() for f in files):
            speech.append(dict(key=key,title=title,local=True,fits=True))
    return dict(device=device,models=options,speech=speech)


def install(key,download):
    spec = MODELS[key]
    files = spec["files"]
    folder = location(spec)
    if complete(folder,files,allow_links=True):
        return "Already downloaded · ready in NPU"
    catalog.revision_info(spec["repo"],spec["sha"])
    folder.parent.mkdir(parents=True,exist_ok=True)
    download(folder,dict(files=files,size=sum(f[1] for f in files),label="Qwen3 "+key+"B"),
             [(spec["repo"],spec["sha"])]*len(files))
    return "Installed · ready in NPU"


def generate(folder,cache):
    import openvino_genai as genai
    pipe = genai.LLMPipeline(folder,"NPU",MAX_PROMPT_LEN=4096,MIN_RESPONSE_LEN=1024,CACHE_DIR=cache)
    prompt = "<|im_start|>user\n"+sys.stdin.read()+"<|im_end|>\n<|im_start|>assistant\n<think>\n\n</think>\n\n"
    print(pipe.generate(prompt,max_new_tokens=512,do_sample=False,apply_chat_template=False))


def speak(folder,dest):
    import soundfile
    from kokoro_onnx import Kokoro
    engine = Kokoro(folder+"/kokoro-v1.0.onnx",folder+"/voices-v1.0.bin")
    samples,rate = engine.create(sys.stdin.read(),voice="af_heart",speed=1.0,lang="en-us")
    soundfile.write(dest,samples,rate)
    print("Saved "+dest)


def run(key,text,free):
    import engines
    if not text.strip() or len(text)>3000:
        raise ValueError("Enter 1–3000 characters")
    env = dict(os.environ,OMP_NUM_THREADS="2")
    if key in MODELS:
        if free<RAM[key]*GIB:
            raise ValueError("Free more RAM before starting the NPU")
        spec = MODELS[key]
        folder = location(spec)
        for name,size,digest in spec["files"]:
            path = folder/name
            if not path.is_file() or path.stat().st_size!=size or engines.digest(path)!=digest:
                raise ValueError("Missing or damaged NPU file · "+name)
        python,env = runtime()
        cache = Path.home()/".cache/model-scout/openvino"/spec["sha"]
        cache.mkdir(parents=True,exist_ok=True)
        cmd = [python,"-I","-B",__file__,"generate",str(folder),str(cache)]
    elif key=="kokoro":
        target = Path.home()/"Music"
        target.mkdir(exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=target,prefix="Scout-",suffix=".wav",delete=False) as wav:
            dest = Path(wav.name)
        cmd = [KOKORO,"-I","-B",__file__,"speak",AUDIO,dest]
    elif key=="whisper":
        source = Path(text.strip()).expanduser().resolve()
        if not source.is_file() or source.suffix.lower() not in (".wav",".mp3",".flac",".ogg"):
            raise ValueError("Enter a local WAV, MP3, FLAC or OGG path")
        cmd = [WHISPER,"-m",ASR,"-f",source,"-nt","-np","-l","auto"]
        text = ""
    else:
        raise ValueError("Unknown model")
    try:
        return sp.check_output(cmd,input=text,env=env,text=True,stderr=sp.PIPE,timeout=300).strip()
    except (OSError,sp.SubprocessError) as exc:
        if key=="kokoro":
            dest.unlink(missing_ok=True)
        raise ValueError("Local inference failed · check runtime, input and available memory") from exc


if __name__=="__main__":
    if sys.argv[1]=="generate":
        generate(*sys.argv[2:])
    elif sys.argv[1]=="speak":
        speak(*sys.argv[2:])
