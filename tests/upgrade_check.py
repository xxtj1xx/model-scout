"""Rehearse v3.0.0 → candidate → v3.0.0 in a disposable HOME. No model/API starts."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import argparse
import tempfile

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
import release

PROBE="""import inventory,json
from pathlib import Path
models=inventory.discover(locations=[],include_local=False)
print(json.dumps(dict(
    version=json.loads(Path('manifest.json').read_text())['version'],
    models=sorted((m.key,m.kind,m.size,m.complete) for m in models.values()),
)))
"""


def inspect(home,plugin,script):
    env=dict(HOME=str(home),PATH="/usr/bin:/bin",XDG_STATE_HOME=str(home/".local/state"),
             XDG_CACHE_HOME=str(home/".cache"),LANG="C.UTF-8")
    result=subprocess.run([sys.executable,"-B","-c",script],cwd=plugin,env=env,text=True,
                          stdout=subprocess.PIPE,timeout=45,check=True)
    return json.loads(result.stdout)


def main():
    release.validate()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path, help="Trusted v3.0.0 checkout")
    old = parser.parse_args().baseline.resolve()
    manifest = json.loads((old / "manifest.json").read_text())
    if manifest["id"] != release.PLUGIN or manifest["version"] != "3.0.0":
        raise ValueError("Expected Model Scout 3.0.0")
    with tempfile.TemporaryDirectory(prefix="scout-upgrade-") as tmp:
        home=Path(tmp)
        target=home/".config/omarchy/plugins"/release.PLUGIN
        shutil.copytree(old, target, ignore=shutil.ignore_patterns(".git", "data", "__pycache__"))
        key = "0123456789abcdef"
        data = target / "data"
        folder = data / key
        folder.mkdir(parents=True)
        payload = b"GGUF" + b"0123456789" * 48000
        weights = folder / "model.gguf"
        weights.write_bytes(payload)
        record = dict(repo="example/Model", revision="c"*40, engine="chat", label="Q4_K_M",
                      recipe="", weights=len(payload), port=31337, file=weights.name,
                      projector=None, ctx=4096, kv=1024**3,
                      files=[[weights.name, len(payload), hashlib.sha256(payload).hexdigest()]])
        library = data / "library.json"
        library.write_text(json.dumps({key: record}))
        copied = {path: path.read_bytes() for path in (library, weights)}
        before=inspect(home,target,PROBE)
        assert len(before["models"]) == 1 and before["models"][0][-1], before
        backup=home/"previous"
        target.rename(backup)
        target.mkdir()
        (backup/"data").rename(target/"data")
        for name in release.FILES:
            (target/name).parent.mkdir(parents=True,exist_ok=True)
            shutil.copyfile(ROOT/name,target/name)
        after=inspect(home,target,PROBE)
        checks=inspect(home,target,"""import doctor, json, desk, projects, work_queue, patch_lab
assert not projects.listing() and not work_queue.listing() and not patch_lab.recent()
report=doctor.run_doctor(live=False)
print(json.dumps({x['id']:x['status'] for x in report['checks']}))
""")
        assert all(path.read_bytes()==initial for path,initial in copied.items())
        (target/"data").rename(backup/"data")
        target.rename(home/"candidate")
        backup.rename(target)
        restored=inspect(home,target,PROBE)
        assert before==restored
        previous=before.pop("version")
        current=after.pop("version")
        assert before==after
        assert all(path.read_bytes()==initial for path,initial in copied.items())
        assert "fail" not in checks.values()
        print(f"Rehearsed {previous} → {current} → {previous}")
        print("Managed model and library unchanged through upgrade and rollback")
        print("Isolated Doctor",checks)


if __name__=="__main__":
    main()
