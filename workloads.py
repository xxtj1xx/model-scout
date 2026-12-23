"""Coordinate local sessions across panel reloads and simultaneous CLI requests."""

import fcntl
import json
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


@contextmanager
def reserve(models, hw, goal, device, key):
    """Admit one task per device and budget concurrent cold starts as a group."""
    with ExitStack() as stack:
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
            adjusted = dict(hw, sensors=dict(hw["sensors"], available=available), busy=tuple(active))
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
            json.dump(dict(host=cost["host"], available=hw["sensors"]["available"]), device_lock)
            device_lock.flush()
        yield model, chosen, why
