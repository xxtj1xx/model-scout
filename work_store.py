"""Private filesystem and SQLite primitives shared by Workbench modules."""
import fcntl
import json
import os
import re
import secrets
import sqlite3
import stat
import time
from contextlib import contextmanager
from pathlib import Path

import catalog
import inventory

ID = re.compile("[a-f0-9]{16}")


def token():
    return secrets.token_hex(8)


def ident(key):
    if not isinstance(key, str) or not ID.fullmatch(key):
        raise ValueError("Invalid work item ID")
    return key


def text(value, maximum=1024, empty=False):
    if not isinstance(value,str) or "\0" in value or len(value)>maximum or (not empty and not value.strip()):
        raise ValueError(f"Enter {'up to' if empty else '1 to'} {maximum} characters")
    value.encode("utf8")
    return value.strip()


def number(value, low, high):
    if type(value) is not int or not low<=value<=high:
        raise ValueError(f"Choose a value from {low} to {high}")
    return value


def private(path):
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    st = path.lstat()
    if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & 0o077:
        raise ValueError("Expected a private directory owned by this user")
    return path


def root():
    return private(catalog.state_dir() / "work")


def ensure_file(path):
    if path.is_symlink():
        raise ValueError("Unexpected linked work file")
    fd = os.open(path, os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW|os.O_NONBLOCK, 0o600)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or st.st_nlink!=1 or st.st_mode & 0o077:
            raise ValueError("Expected a private file owned by this user")
    finally:
        os.close(fd)
    return path


@contextmanager
def lock(name, blocking=True):
    path = ensure_file(root()/(name+".lock"))
    with path.open("rb") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB))
        except BlockingIOError:
            yield None
            return
        yield f


@contextmanager
def database(name, schema, write=False):
    path = ensure_file(root()/(name+".sqlite"))
    db = sqlite3.connect(str(path), timeout=10, isolation_level=None)
    db.row_factory = sqlite3.Row
    try:
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA secure_delete=ON")
        db.execute("PRAGMA temp_store=MEMORY")
        db.executescript(schema)
        db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        yield db
        db.commit()
    except sqlite3.Error as exc:
        db.rollback()
        raise ValueError("Workbench database unavailable · check storage and retry") from exc
    finally:
        db.close()


def load(path, maximum=8*1024**2):
    data = inventory.small_json(path, None, maximum)
    if data is None:
        raise ValueError("Work item unavailable or incomplete")
    return data


def save(path, data, maximum=8*1024**2):
    if path.is_symlink() or len(json.dumps(data, allow_nan=False)) > maximum:
        raise ValueError("Cannot safely save this work item")
    catalog.save(path, data)
