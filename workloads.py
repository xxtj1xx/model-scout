"""Coordinate local sessions across panel reloads and simultaneous CLI requests."""

import fcntl
import json
import os
import time
from contextlib import ExitStack, contextmanager

import catalog
import inventory
import routing


@contextmanager
def lock(name, shared=False, blocking=False):
    catalog.CACHE.mkdir(exist_ok=True, parents=True, mode=0o700)
    with (catalog.CACHE / name).open("a+") as handle:
        flag = fcntl.LOCK_SH if shared else fcntl.LOCK_EX
        try:
            fcntl.flock(handle, flag | (0 if blocking else fcntl.LOCK_NB))
        except BlockingIOError:
            yield None
            return
        yield handle


@contextmanager
def model_lock(key, *, reading=False):
    """Removal and repair require exclusive access. Two readers may share a model."""
    with lock("model-" + inventory.key_for(key) + ".lock", shared=reading) as handle:
        if handle is None:
            raise ValueError("Model in use · wait for the current operation")
        yield


def busy_devices():
    """Reservations are valid only for the lifetime of their process lock."""
    active = {}
    for device in routing.DEVICES[1:]:
        name = "inference-" + device + ".lock"
        with lock(name) as free:
            if free is None:
                record = catalog.read(catalog.CACHE / name, {})
                if not isinstance(record, dict) or not all(
                    isinstance(record.get(k), int) and record[k] >= 0 for k in ("host", "available")
                ):
                    raise ValueError("Another local session is starting · try again")
                active[device] = record
    return active


def request_api_yield():
    root = catalog.state_dir() / "api"
    lock_file = root / "service.lock"
    if root.is_symlink() or lock_file.is_symlink() or not lock_file.is_file():
        return False
    try:
        with lock_file.open("r") as handle:
            fcntl.flock(handle, fcntl.LOCK_SH | fcntl.LOCK_NB)
            return False
    except BlockingIOError:
        try:
            (root / "yield").touch(mode=0o600)
            return True
        except OSError:
            return False
    except OSError:
        return False


@contextmanager
def reserve(models, hw, goal, device, key, *, preempt=True):
    """Admit one task per device and budget concurrent cold starts as a group."""
    with ExitStack() as stack:
        yielded = False
        preempted = False
        while True:
            try:
                with lock("allocation.lock", blocking=True):
                    active = busy_devices()
                    if device in active:
                        raise ValueError(device + " already has an active test")
                    available = hw["sensors"]["available"]
                    if active:
                        # Free RAM may already reflect some or all of the other jobs' working sets.
                        # Their admission readings cap the budget until those jobs exit.
                        cap = min(x["available"] for x in active.values()) - sum(
                            x["host"] for x in active.values()
                        )
                        available = max(0, min(available, cap))
                    adjusted = dict(
                        hw, sensors=dict(hw["sensors"], available=available), busy=tuple(active)
                    )
                    model, chosen, why = routing.select(models, adjusted, goal, device, key)
                    device_lock = stack.enter_context(lock("inference-" + chosen + ".lock"))
                    if device_lock is None:
                        raise ValueError(chosen + " already has an active test")
                    stack.enter_context(model_lock(model.key, reading=True))
                    if not model.complete:
                        raise ValueError("Files changed · rescan the Library")
                    cost = routing.plan(model, chosen, adjusted, routing.history())
                    device_lock.seek(0)
                    device_lock.truncate()
                    json.dump(
                        dict(host=cost["host"], available=hw["sensors"]["available"],
                             model=model.key,profile=hw.get("mode",""),
                             background=os.getenv("MODEL_SCOUT_QUEUE_JOB","")), device_lock
                    )
                    device_lock.flush()
                break
            except ValueError as exc:
                stack.close()
                if not preempt:
                    raise
                if not os.getenv("MODEL_SCOUT_QUEUE_JOB") and not preempted and (
                        "already has an active test" in str(exc) or "No compatible" in str(exc)):
                    import work_store
                    waiting = [r.get("background","") for name,r in busy_devices().items()
                               if device in ("Auto",name) and work_store.ID.fullmatch(r.get("background",""))]
                    if waiting:
                        preempted = True
                        for uid in waiting:
                            (work_store.root()/("yield-"+uid)).touch(mode=0o600)
                        deadline = time.monotonic()+6
                        while time.monotonic()<deadline and any(x.get("background") in waiting for x in busy_devices().values()):
                            time.sleep(.1)
                        continue
                if not yielded and "already has an active test" in str(exc) and request_api_yield():
                    yielded = True
                    deadline = time.monotonic() + 2.0
                    while time.monotonic() < deadline and (catalog.state_dir() / "api/yield").exists():
                        time.sleep(0.1)
                    continue
                raise
        yield model, chosen, why
