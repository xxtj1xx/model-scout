"""Explicit per-install storage locations. A detached drive never becomes a new library."""
from pathlib import Path
import re
import secrets
import catalog

def pointer(key):
    if not re.fullmatch(r"[a-f0-9]{16}|npu-[a-z0-9.-]{1,48}",key):raise ValueError("Invalid model ID")
    return catalog.state_dir()/"volumes"/(key+".json")

def moved(key):
    return bool(key and (pointer(key).exists() or pointer(key).is_symlink()))

def marker(folder):
    return folder.parent/("."+folder.name+".owner")

def location(key,default=None,*,strict=False):
    original=default if default is not None else catalog.DATA/key
    path=pointer(key)
    if not path.exists() and not path.is_symlink():return original
    try:
        cfg=catalog.read(path,{})
        folder=Path(cfg["folder"])
        flag=marker(folder)
        if (not path.is_symlink() and not path.parent.is_symlink() and folder.is_absolute()
            and folder.name==key and folder.parent.name==".model-scout" and folder.resolve()==folder
            and not flag.is_symlink() and flag.is_file() and flag.stat().st_size<=256
            and re.fullmatch(r"[0-9a-f]{32}",cfg["token"]) and flag.read_text()==cfg["token"]):
            return folder
    except (TypeError,KeyError,OSError,RuntimeError,ValueError):pass
    if strict:raise ValueError("Reconnect the model drive and rescan Library")
    return catalog.CACHE/"unavailable"/key

def switch(key,old,new,original):
    path=pointer(key)
    if path.parent.is_symlink():raise ValueError("Unexpected volume registry")
    if new==original:
        path.unlink()
    else:
        flag=marker(new)
        token=secrets.token_hex(16)
        with flag.open("x") as stream:stream.write(token)
        try:catalog.save(path,dict(folder=str(new),token=token))
        except Exception:
            flag.unlink(missing_ok=True)
            raise

def forget(key):
    if moved(key):
        folder=location(key,strict=True)
        pointer(key).unlink()
        marker(folder).unlink(missing_ok=True)
