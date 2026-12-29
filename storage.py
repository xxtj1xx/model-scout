"""Local imports, checked volume changes, and explicit duplicate consolidation."""
from collections import defaultdict
from contextlib import ExitStack
import hashlib
import os
from pathlib import Path
import secrets
import shutil
import socket
import tempfile

import catalog
import inventory
import local_models
import maintenance
import scout
import volumes
import workloads

def check_idle(key):
    if maintenance.transfer_pending():raise ValueError("Finish pending transfers first")
    if inventory.UID.fullmatch(key) and scout.server_active(key):raise ValueError("Stop the model server first")

def original(key):
    if inventory.UID.fullmatch(key):return catalog.DATA/key
    if key.startswith("npu-") and key[4:] in local_models.bundles():
        return catalog.DATA/"npu"/local_models.bundles()[key[4:]]["repo"].split("/")[1]
    raise ValueError("Select a Scout-managed model")

def ensure_space(directory,size):
    if shutil.disk_usage(directory).free<size+catalog.GIB:raise ValueError("Free space needed for a verified copy plus 1 GiB")

def digest(path,notify):
    stamp=inventory.fingerprint(path)
    h=hashlib.sha256()
    total=path.stat().st_size
    done=0
    with path.open("rb") as f:
        while block:=f.read(4*1024**2):
            h.update(block)
            done+=len(block)
            if done%(128*1024**2)==0:notify(f"Checking {path.name} · {done/total:.0%}")
    if stamp!=inventory.fingerprint(path):raise ValueError("Source changed · inspect again")
    return h.hexdigest()

def copy_part(src,dst,expected,notify):
    before=inventory.fingerprint(src)
    with src.open("rb") as source,dst.open("xb") as dest:
        os.fchmod(dest.fileno(),0o600)
        total=src.stat().st_size
        copied=0
        while chunk:=source.read(4*1024**2):
            dest.write(chunk)
            copied+=len(chunk)
            if copied%(128*1024**2)==0:notify(f"Copying {src.name} · {copied/total:.0%}")
        dest.flush()
        os.fsync(dest.fileno())
    if digest(dst,notify)!=expected or inventory.fingerprint(src)!=before:
        raise ValueError("Copy verification failed · originals kept")

def stamps(parts):
    return [(str(p.path),inventory.fingerprint(p.path)) for p in parts]

def destination(key,text):
    if not text:return original(key)
    directory=Path(text).expanduser()
    if (not directory.is_absolute() or not directory.is_dir() or directory.resolve()!=directory
        or directory.is_relative_to(catalog.DATA.resolve()) or ":" in str(directory)
        or directory.name==".model-scout"):
        raise ValueError("Choose an existing absolute directory outside the plugin data folder")
    target=directory/".model-scout"/key
    if target.parent.is_symlink():raise ValueError("Unexpected volume directory")
    return target

def relocate(req,notify):
    key=req.get("key","")
    with maintenance.exclusive(),workloads.model_lock(key):
        if volumes.moved(key):
            volumes.location(key,strict=True)
        model=inventory.discover().get(key)
        if not model or not model.managed or not model.complete:raise ValueError("Choose a complete Scout model")
        check_idle(key)
        src=maintenance.owned_folder(key)
        dst=destination(key,req.get("destination","").strip())
        if dst==src:raise ValueError("Already at this location")
        if dst.is_relative_to(src):raise ValueError("Select a destination outside the model directory")
        if dst.exists() or dst.is_symlink() or volumes.marker(dst).exists():raise ValueError("Destination already exists")
        files=[[p.path.name,p.size,p.digest] for p in model.parts]
        maintenance.validate_folder(src,files)
        previous=stamps(model.parts)
        base=dst.parent if dst==original(key) else dst.parent.parent
        ensure_space(base,model.size)
        token=inventory.key_for([key,previous,str(dst),base.stat().st_dev,base.stat().st_ino])
        if req.get("action")=="move-plan":
            return dict(token=token,bytes=model.size,title=model.title,target=inventory.display_path(dst))
        if token!=req.get("token"):raise ValueError("Move selection changed · review again")
        dst.parent.mkdir(mode=0o700,exist_ok=True,parents=True)
        if dst.parent.is_symlink() or dst.parent.resolve()!=dst.parent:raise ValueError("Unexpected target path")
        if dst.parent.stat().st_uid!=os.getuid() or dst.parent.stat().st_mode&0o022:
            raise ValueError("Choose a private storage directory")
        with tempfile.TemporaryDirectory(dir=dst.parent,prefix=".move-") as tmp:
            for part in model.parts:copy_part(part.path,Path(tmp)/part.path.name,part.digest,notify)
            if previous!=stamps(model.parts):raise ValueError("Source changed during move")
            maintenance.validate_folder(src,files)
            check_idle(key)
            if dst.exists() or dst.is_symlink():raise ValueError("Destination changed")
            Path(tmp).rename(dst)
            try:volumes.switch(key,src,dst,original(key))
            except BaseException:
                dst.rename(tmp)
                raise
        # The verified destination and its locator both exist before releasing any source bytes.
        if previous!=stamps(model.parts):raise ValueError("Copy switched · source changed and was kept")
        for part in model.parts:part.path.unlink()
        src.rmdir()
        if src!=original(key):volumes.marker(src).unlink(missing_ok=True)
        return dict(message="Moved and verified · "+model.title,key=key)

def import_sources(text,projector):
    src=Path(text).expanduser()
    paths=[src]
    match=inventory.SPLIT.search(src.name)
    if match:
        count=int(match[2])
        if not 1<=count<=256:raise ValueError("Unexpected GGUF shard count")
        paths=[src.with_name(src.name[:match.start()]+f"-{i:05}-of-{count:05}."+match[3]) for i in range(1,count+1)]
    if projector:paths.append(Path(projector).expanduser())
    if len(paths)>256 or len({x.name for x in paths})!=len(paths):raise ValueError("Choose distinct files")
    for p in paths:
        if (not p.is_absolute() or p.suffix.lower()!=".gguf" or not inventory.normal(p)
            or p.resolve().is_relative_to(catalog.DATA.resolve()) or p.name.startswith(".") or not p.name.isprintable()):
            raise ValueError("Choose complete local GGUF files outside Scout data")
        with p.open("rb") as f:
            header=f.read(24)
            if len(header)!=24 or header[:4]!=b"GGUF" or int.from_bytes(header[4:8],"little") not in (2,3):
                raise ValueError("Invalid or unsupported GGUF header")
    if inventory.file_kind(src.stem,"GGUF")!="text" or "mmproj" in src.stem.lower():
        raise ValueError("Choose chat weights first and an optional vision projector separately")
    return paths

def import_files(req,notify):
    paths=import_sources(req.get("source",""),req.get("projector",""))
    stamp=[(str(p),inventory.fingerprint(p)) for p in paths]
    token=inventory.key_for(stamp)
    total=sum(p.stat().st_size for p in paths)
    if req["action"]=="import-plan":
        return dict(title=paths[0].name,bytes=total,token=token,count=len(paths))
    if req.get("token")!=token:raise ValueError("Files changed · review again")
    with maintenance.exclusive():
        if maintenance.transfer_pending():raise ValueError("Finish pending transfers first")
        files=[[p.name,p.stat().st_size,digest(p,notify)] for p in paths]
        existing=scout.matching_install(scout.installed(),files,"")
        if existing:
            inventory.verify(inventory.discover()[existing])
            return dict(message="Already installed",key=existing)
        kind="vision" if req.get("projector") else "chat"
        external=inventory.external_match(files,kind)
        if external:return dict(message="Already available in "+external.source,key=external.key)
        uid=inventory.key_for(["local",files])
        dest=catalog.DATA/uid
        if dest.exists() or dest.is_symlink() or volumes.moved(uid) or (maintenance.receipt_root()/(uid+".json")).exists():
            raise ValueError("Check Library and Recently removed for the earlier copy")
        ensure_space(catalog.DATA,total)
        with tempfile.TemporaryDirectory(dir=catalog.CACHE,prefix=".import-") as tmp:
            for p,(_,_,h) in zip(paths,files):copy_part(p,Path(tmp)/p.name,h,notify)
            with socket.socket() as sock:
                sock.bind(("127.0.0.1",0))
                port=sock.getsockname()[1]
            if any(v.get("port")==port for v in scout.installed().values()):raise ValueError("Port conflict · retry")
            if not (catalog.DATA/"key").exists():
                with (catalog.DATA/"key").open("x") as stream:
                    os.fchmod(stream.fileno(),0o600)
                    stream.write(secrets.token_hex(32))
            entries=inventory.small_json(scout.LIB) if scout.LIB.exists() else {}
            if entries is None or uid in entries:raise ValueError("Library index unavailable or original model missing")
            name=paths[0].stem
            quant=inventory.QUANT.search(name)
            entries[uid]=dict(id=scout.PREFIX+uid,engine=kind,repo="Local/"+name,revision="local",recipe="",
                file=paths[0].name,projector=paths[-1].name if kind=="vision" else None,files=files,
                port=port,weights=total,kv=2*catalog.GIB,ctx=4096,label=quant[1] if quant else "GGUF",imported=True)
            Path(tmp).rename(dest)
            try:catalog.save(scout.LIB,entries)
            except BaseException:
                dest.rename(tmp)
                raise
        return dict(message="Imported a verified copy · original preserved",key=uid)

def duplicates(notify):
    groups=defaultdict(dict)
    models=inventory.discover()
    for model in models.values():
        if not model.complete:continue
        for part in model.parts+model.alias_parts:
            st=part.path.stat()
            inode=(st.st_dev,st.st_ino)
            owned=model.managed and part in model.parts and part.path.parent==maintenance.owned_folder(model.key)
            groups[part.size].setdefault(inode,(model.key,part,owned,st.st_nlink))
    rows=[]
    plan=[]
    total=0
    for size,candidates in groups.items():
        if len(candidates)<2:continue
        matches=defaultdict(list)
        for identity,(key,p,owned,links) in candidates.items():
            notify("Checking same-size files · "+p.path.name)
            actual=digest(p.path,notify)
            if p.digest and actual!=p.digest:continue
            matches[actual].append((identity,key,p,owned,links))
        for sha,parts in matches.items():
            if len(parts)<2:continue
            by_volume={}
            savings=0
            names=[]
            for identity,key,p,owned,links in sorted(parts,key=lambda row:-row[4]):
                names.append(models[key].title+" / "+inventory.display_path(p.path))
                if not owned:continue
                first=by_volume.setdefault(identity[0],(p,key))
                if first[0]!=p and links==1 and first[1]!=key:
                    plan.append((first[1],key,first[0].path,p.path,inventory.fingerprint(first[0].path),inventory.fingerprint(p.path),sha))
                    savings+=size
            rows.append(dict(names=names,bytes=size,savings=savings))
            total+=savings
    return dict(groups=rows,savings=total,token=inventory.key_for(plan)),plan

def consolidate(req,notify):
    with maintenance.exclusive():
        report,plan=duplicates(notify)
        if req["action"]=="scan":return report
        if not plan or report["token"]!=req.get("token"):raise ValueError("Duplicates changed · scan again")
        with ExitStack() as stack:
            for key in sorted({key for entry in plan for key in entry[:2]}):
                stack.enter_context(workloads.model_lock(key))
                check_idle(key)
            for _,_,a,b,sa,sb,sha in plan:
                if inventory.fingerprint(a)!=sa or inventory.fingerprint(b)!=sb:
                    raise ValueError("Files changed · scan again")
            for _,_,a,b,_,sb,sha in plan:
                temp=b.with_name(".link-"+secrets.token_hex(8))
                os.link(a,temp,follow_symlinks=False)
                try:
                    if inventory.fingerprint(b)!=sb or not inventory.normal(temp) or digest(temp,notify)!=sha:
                        raise ValueError("Files changed · scan again")
                    temp.replace(b)
                finally:temp.unlink(missing_ok=True)
        return dict(message="Verified duplicates now share storage",released=report["savings"])

def dispatch(req,notify):
    action=req.get("action")
    for k in ("key","source","projector","destination"):
        v=req.get(k,"")
        if not isinstance(v,str) or len(v)>4096 or "\0" in v:raise ValueError("Invalid storage selection")
    if action in ("move-plan","move"):return relocate(req,notify)
    if action in ("import-plan","import"):return import_files(req,notify)
    if action in ("scan","optimize"):return consolidate(req,notify)
    raise ValueError("Unknown storage request")
