"""Probe and launch the digest-pinned Omarchy GPU runtimes."""
import hashlib
import http.client
import json
from pathlib import Path
import re
import shutil
import subprocess as sp
import tomllib

from catalog import DATA, recipes

RUNTIMES = Path("/usr/share/omarchy-local-ai/runtimes")
# Verified against the executable layers of the two pinned Omarchy images.
# They use the exact same Arch / Mesa base layer as the local Vulkan image.
BASE = "30fa9a62980e2125993624e4e93fbb01b354b3c2062a2e52c97cc715c360a38f"
ENGINES = {
    "sdcpp": ("0d99e014ba5eb237bbdd44835e0f518cb5c405ee959b020c70671ea909b7aa24",
              "7f00bb8ab23828a5b6a7a95b7b060d361fbfbba8948b0ec62a2345663a4345d8"),
    "acestep": ("79222f2126708456e49f9c29795693084f6a7c9fbb78acd7475eb8e6f2906de9",
                "b057fef41aada947b4c5ae406c21ecbf92ae65f6a3deaa1bc90987ea108e903f"),
}


def output(*args):
    try:
        return sp.check_output(args, stderr=sp.DEVNULL, text=True, timeout=12).strip()
    except (OSError, sp.SubprocessError):
        return ""


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def specs():
    for path in sorted(RUNTIMES.glob("*.toml")):
        try:
            spec = tomllib.loads(path.read_text())
            if (spec.get("command") and spec["command"][0] in ("llama-server","sd-server","ace-server")
                    and not spec.get("pair") and "@sha256:" in spec.get("image","")
                    and spec.get("inputs",{}).get("key",{}).get("env")):
                yield path.stem, spec
        except (OSError,ValueError,TypeError,KeyError):
            continue


def compatible(spec, gpu):
    if gpu.get("nodes",1)!=1 or not gpu.get("vendor"):
        return False
    try:
        import agent_local
        return not agent_local.runtime_is_cpu(spec) and agent_local.runtime_supports(spec,gpu)
    except (ImportError,AttributeError,KeyError,TypeError,ValueError):
        # Older installations without the Python helper: never assume a CUDA target.
        return (not spec.get("compute_caps") and gpu.get("vendor")!="cpu" and
                any(tag in spec.get("gpus",[]) for tag in (gpu["vendor"],gpu.get("family"))))


def device_args(spec, gpu):
    run = spec.get("run",{})
    flags = []
    for device in run.get("devices",[]):
        if device=="render":
            node = gpu.get("render_node","")
            if not re.fullmatch(r"/dev/dri/renderD\d+",node):
                return []
        elif device=="cdi-nvidia":
            selector = gpu.get("nvidia_uuid") or str(gpu.get("nvidia_index",""))
            if not selector and not gpu.get("unified"):
                return []
            node = "nvidia.com/gpu="+(selector or "all")
        elif device=="kfd":
            node = "/dev/kfd"
        else:
            return []
        flags.extend(["--device",node])
    if not flags:
        return []
    if run.get("group_add")=="keep-groups":
        flags.append("--group-add=keep-groups")
    if run.get("tmpfs")=="/tmp":
        flags.extend(["--tmpfs","/tmp:rw,nosuid,nodev,noexec"])
    return flags


def probe(stem, gpu, spec=None):
    spec = spec or dict(specs()).get(stem)
    if not spec or not compatible(spec,gpu) or not shutil.which("podman"):
        return
    devices = device_args(spec,gpu)
    if not devices:
        return
    image = spec["image"]
    cmd = list(spec["command"])
    kind = {"llama-server":"chat","sd-server":"sdcpp","ace-server":"acestep"}[cmd[0]]
    args = ["podman","run","--pull=never","--rm","--read-only","--cap-drop=all",
            "--security-opt=no-new-privileges","-e","MESA_SHADER_CACHE_DISABLE=true"] + devices
    if not output("podman","image","inspect","--format","{{.Id}}",image):
        if stem not in ENGINES:
            return
        pinned,binary = ENGINES[stem]
        directory = DATA/"engines"
        server = directory/cmd[0]
        if not image.endswith("@sha256:"+pinned) or not server.is_file() or digest(server)!=binary:
            return
        image = next((s["image"] for _,s in specs() if s["image"].endswith("@sha256:"+BASE)
                      and compatible(s,gpu)),None)
        if not image:
            return
        args.extend(["-v",f"{directory}:/engines:ro"])
        cmd[0] = "/engines/"+cmd[0]
    base = args + ["--network","none",image,cmd[0]]
    backend = ("CUDA" if "cdi-nvidia" in spec["run"]["devices"] else
               "ROCm" if "kfd" in spec["run"]["devices"] else "Vulkan")
    flags = ["--models","/tmp","--device",backend+"0"] if kind=="acestep" else ["--list-devices"]
    result = sp.run(base+flags,capture_output=True,text=True,timeout=15)
    log = result.stdout + "\n" + result.stderr
    pattern = {"Vulkan":"Vulkan","CUDA":"CUDA","ROCm":"(?:ROCm|HIP|CUDA)"}[backend]
    device = re.search(r"\b"+pattern+r"\d+\b",log,re.I)
    if kind=="acestep":
        if ("no GGUF models found" not in log or not
                (device or re.search(r"Found [1-9]\d* "+pattern+" devices?",log,re.I))):
            return
    elif result.returncode or not device:
        return
    vision = kind=="chat" and "--mmproj " in output(*base,"--help")
    return dict(stem=stem,kind=kind,backend=backend,args=args,image=image,cmd=cmd,port=spec["port"],
                inputs=spec["inputs"],key=spec["inputs"]["key"]["env"],vision=vision)


def detect(gpu):
    found = {}
    for stem,spec in specs():
        try:
            engine = probe(stem,gpu,spec)
            if not engine:
                continue
            found.setdefault(engine["kind"],engine)
            if engine["vision"]:
                found.setdefault("vision",engine)
        except (OSError,sp.SubprocessError,KeyError,TypeError,ValueError,IndexError):
            continue
    return found


def command(engine, item, folder):
    cmd = list(engine["cmd"])
    kind = item["engine"]
    if kind in ("chat","vision"):
        # Keep the context fixed, leave layer offload adjustable on shared memory.
        if "--gpu-layers" in cmd:
            pos = cmd.index("--gpu-layers")
            del cmd[pos:pos+2]
        cmd.extend(["--model", "/models/"+item["file"], "--ctx-size", str(item["ctx"]),
                    "--parallel","1","--alias",item["id"],"--jinja"])
        if kind == "vision":
            cmd.extend(["--mmproj","/models/"+item["projector"]])
    elif kind == "sdcpp":
        for role in ("model", "text_encoder", "vae"):
            cmd.extend([engine["inputs"][role]["arg"], "/models/"+item["roles"][role]])
        recipe = dict(recipes())[item["recipe"]]
        cmd.extend(recipe["server"]["args"])
        cmd.extend(recipe["variant"][item.get("variant",0)].get("args",[]))
    elif kind == "acestep":
        cmd.extend([engine["inputs"]["model"]["arg"], "/models", "--device", engine["backend"]+"0"])
    else:
        raise ValueError("Unsupported runtime")
    return engine["args"] + ["-d","--name",item["id"],"--label","io.github.xxtj1xx.model-scout="+item["id"],"-p",f"127.0.0.1:{item['port']}:{engine['port']}",
             "-v",f"{folder}:/models:ro","-e",engine["key"],engine["image"]] + cmd


def request(port,path,key):
    client = http.client.HTTPConnection("127.0.0.1",port,timeout=3)
    try:
        client.request("GET", path, headers={"Authorization":"Bearer "+key} if key else {})
        response = client.getresponse()
        return response.status, response.read(131072)
    finally:
        client.close()


def ready(item,key):
    kind = item["engine"]
    route = {"sdcpp":"/sdcpp/v1/models/status","acestep":"/props"}.get(kind,"/v1/models")
    status, _ = request(item["port"],route,None)
    if status == 503:
        return False
    if status not in (401,403):
        raise ValueError("Server did not enforce its API key")
    status, data = request(item["port"],route,key)
    if status != 200:
        return False
    obj = json.loads(data)
    if kind == "sdcpp":
        return obj.get("state") == "ready"
    if kind == "acestep":
        return all(obj.get("models",{}).get(part) for part in ("lm","embedding","dit","vae"))
    return any(m.get("id")==item["id"] for m in obj.get("data",[]))

