"""Project boundaries shared by indexing, sandbox copies and reviewed edits."""
import fnmatch
import hashlib
import os
import re
import stat
import subprocess
from contextlib import contextmanager
from pathlib import Path

import catalog
import jobs
import knowledge
import work_store as store

MAX_FILES = 4096
MAX_TOTAL = 96*1024**2
MAX_SOURCE = 2*1024**2
EXTS = knowledge.DOC_EXTS | {".jsx",".tsx",".vue",".swift",".lua",".rb",".cc",".hpp",".java",
                            ".kt",".css",".scss",".xml",".sql",".yml",".zig",".ex",".exs",".ini",".svelte"}
SKIP = knowledge.SKIP_DIRS | {"vendor","coverage","out","env","secrets","credentials"}
SECRET = re.compile(r"(^|[-_.])(passwd|passwords?|secrets?|tokens?|private[-_]?key|credentials?|id_rsa|id_ed25519|api[-_]?keys?)([-_.]|$)",re.I)


def workspace(raw):
    path = jobs.validate_workspace(store.text(raw,4096))
    parts = path.relative_to(Path.home().resolve()).parts
    if any(p.startswith(".") for p in parts):
        raise ValueError("Choose a project outside hidden configuration directories")
    if path in (Path.home()/"Work",Path.home()/"Documents",Path.home()/"Downloads"):
        raise ValueError("Select a specific project folder")
    return path


def patterns(values):
    if not isinstance(values,list) or len(values)>48:
        raise ValueError("Use up to 48 exclusion patterns")
    return [store.text(v,240).rstrip("/") for v in values]


def allowed(rel, exclusions, directory=False):
    if (not rel or not isinstance(rel,str) or len(rel)>2048 or rel.startswith("/") or
        any(ord(c)<32 or 0xd800<=ord(c)<=0xdfff for c in rel)):
        return False
    parts=rel.split("/")
    if len(parts)>32 or any(not s or s.startswith(".") or s in SKIP or SECRET.search(s) for s in parts):
        return False
    if not directory and Path(rel).suffix.lower() not in EXTS and parts[-1] not in ("Makefile","Dockerfile","CMakeLists.txt"):
        return False
    for pat in exclusions:
        if not pat or fnmatch.fnmatchcase(rel,pat) or any(fnmatch.fnmatchcase(part,pat) for part in parts):
            return False
        if rel.startswith(pat+"/"):
            return False
    return True


def _git(root,*args,ok=(0,),stdin=None):
    # Avoid inherited repository overrides, local filesystem monitors and optional index writes.
    env=dict(PATH="/usr/bin:/bin",LANG="C",GIT_CONFIG_NOSYSTEM="1",GIT_CONFIG_GLOBAL="/dev/null",
             GIT_OPTIONAL_LOCKS="0",GIT_TERMINAL_PROMPT="0",GIT_PAGER="cat")
    cmd=["git","-C",str(root),"-c","core.fsmonitor=false","-c","core.hooksPath=/dev/null",
         "-c","submodule.recurse=false","-c","protocol.allow=never",*args]
    p=subprocess.run(cmd,input=stdin,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,env=env,timeout=10)
    if p.returncode not in ok:
        raise ValueError("Cannot check project Git metadata")
    return p.stdout


def git_status(root, paths):
    gitdir = root/".git"
    if gitdir.is_symlink():
        raise ValueError("Unexpected linked Git directory")
    if not gitdir.exists():
        return "",set(),set()
    head = _git(root, "rev-parse","--verify","--quiet","HEAD",ok=(0,1)).decode().strip()
    tracked=set(_git(root,"ls-files","--cached","-z","--",".").decode(errors="replace").split("\0"))
    ignored=set()
    if paths:
        data = b"\0".join(p.encode() for p in paths)+b"\0"
        ignored=set(_git(root,"check-ignore","--no-index","-z","--stdin",stdin=data,ok=(0,1)).decode(errors="replace").split("\0"))
    return head,tracked,ignored


def scan(project):
    root = workspace(project["root"])
    if str(root)!=project["root"] or str(root.stat().st_ino)!=project["inode"] or str(root.stat().st_dev)!=project["volume"]:
        raise ValueError("Project folder changed · reconnect the project")
    ignored = project["exclude"]
    result = {}
    total = skipped = 0
    for base, dirs, names in os.walk(root, followlinks=False):
        here = Path(base)
        dirs[:] = [d for d in sorted(dirs) if not (here/d).is_symlink() and
                   allowed((here/d).relative_to(root).as_posix(),ignored,True)
                   and (here/d).resolve() not in (catalog.DATA.resolve(),catalog.state_dir().resolve())
                   and not (here/d/".git").exists()]
        for name in sorted(names):
            full = here/name
            rel = full.relative_to(root).as_posix()
            if not allowed(rel,ignored):
                continue
            try:
                st = full.lstat()
            except OSError:
                continue
            if (not stat.S_ISREG(st.st_mode) or st.st_nlink!=1 or
                  st.st_size>(knowledge.MAX_FILE_BYTES if rel.lower().endswith(".pdf") else MAX_SOURCE)):
                skipped+=1
                continue
            total+=st.st_size
            if len(result)>=MAX_FILES or total>MAX_TOTAL:
                raise ValueError("Project exceeds 4,096 files or 96 MiB · exclude generated folders")
            result[rel]=stamp(st)
    head, tracked, git_ignore = git_status(root,result)
    return {k:v for k,v in result.items() if k not in git_ignore},head,tracked,skipped


def stamp(st):
    return f"{st.st_dev}:{st.st_ino}:{st.st_size}:{st.st_mtime_ns}:{st.st_ctime_ns}"


def digest(data):
    return hashlib.sha256(data).hexdigest()


@contextmanager
def parent_dir(project, rel):
    if not allowed(rel,project["exclude"]):
        raise ValueError("File outside editable project scope")
    parts=rel.split("/")
    flags=os.O_RDONLY|os.O_NOFOLLOW|os.O_DIRECTORY
    fd=os.open(project["root"],flags)
    try:
        st=os.fstat(fd)
        if str(st.st_dev)!=project["volume"] or str(st.st_ino)!=project["inode"]:
            raise ValueError("Project folder changed")
        for part in parts[:-1]:
            child=os.open(part,flags,dir_fd=fd)
            os.close(fd)
            fd=child
        yield fd,parts[-1]
    finally:
        os.close(fd)


def read(project,rel,expected=None):
    with parent_dir(project,rel) as (fd,name):
        raw=os.open(name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=fd)
        with os.fdopen(raw,"rb") as src:
            st=os.fstat(raw)
            cap=knowledge.MAX_FILE_BYTES if rel.lower().endswith(".pdf") else MAX_SOURCE
            if not stat.S_ISREG(st.st_mode) or st.st_nlink!=1 or st.st_size>cap or (expected and stamp(st)!=expected):
                raise ValueError("File changed or is outside the project limits")
            data=src.read(cap+1)
            if len(data)!=st.st_size or stamp(os.fstat(raw))!=stamp(st):
                raise ValueError("File changed during read")
            return data,st
