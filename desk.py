"""Bounded, line-delimited JSON interface for the Model Scout control panel."""

import http.client
import json
import os
import subprocess
import sys
import time
from urllib.error import URLError

import catalog
import hardware
import inference
import inventory
import maintenance
import routing
import scout
import telemetry
import transfers


def dashboard():
    models = inventory.discover()
    hw = telemetry.overview()
    history = routing.history()
    routes = routing.options(models, hw, history)
    lib = scout.library()
    items = []
    for m in models.values():
        entry = lib["items"].get(m.key, {})
        items.append(
            dict(
                m.public(),
                routes=routes[m.key],
                running=entry.get("running", False),
                port=entry.get("port"),
                engine=entry.get("engine", ""),
            )
        )
    for record in history:
        model = models.get(record["key"])
        record["current"] = bool(
            model
            and model.signature == record["signature"]
            and routing.hardware_key(hw, record["device"]) == record["machine"]
        )
    for choice in hw["local"].get("models", []):
        key = "npu-" + choice["key"]
        if key in models and routes.get(key):
            required = routes[key][0]["host"]
        else:
            required = choice["ram"] * catalog.GIB
        choice["fits"] = hw["sensors"]["available"] >= required
        if key in models:
            choice["issue"] = models[key].issue
            choice["local"] = models[key].complete
    hw["local"].get("models", []).sort(key=lambda c: (c["fits"], c["local"], c["ram"]), reverse=True)
    return dict(
        hw=hw,
        models=items,
        usage=inventory.usage(models.values()),
        lib=lib,
        picks=routing.suggestions(models, hw, routes),
        benchmarks=history[::-1],
        prefs=maintenance.settings(),
        updates=maintenance.updates(),
        removed=maintenance.removed(),
        orphans=maintenance.orphan_parts(),
        downloads=transfers.snapshot(),
        fixes=maintenance.runtime_fixes(hw),
    )


def browse(query="", mode="", target="Auto"):
    hw = hardware.for_catalog(hardware.profile(), telemetry.native(), target)
    external = inventory.by_hash(inventory.external_entries())

    def send(obj):
        catalog.emit(hardware.present(obj, hw, external))

    catalog.catalog(
        query, mode == "refresh", send, offline=not maintenance.settings()["online"] or mode == "cache"
    )


def start_worker():
    subprocess.Popen(
        [sys.executable, "-B", __file__, "drain"],
        start_new_session=True,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def online():
    if not maintenance.settings()["online"]:
        raise ValueError("Offline mode is on · enable network access in Hardware")


def transfer(op, *args):
    if op == "control":
        if args[1] == "resume":
            online()
        transfers.control(*args)
        if args[1] in ("resume", "cancel"):
            start_worker()
        return "Download list updated"
    online()
    if op == "download":
        spec = transfers.cached_request(*args)
    elif op == "npu":
        spec = {"npu": args[0]}
    elif op == "repair":
        spec = maintenance.repair_spec(args[0])
    elif op == "upgrade":
        spec = maintenance.update_spec(*args)
    else:
        raise ValueError("Unknown transfer request")
    transfers.enqueue(spec)
    start_worker()
    return "Queued in Downloads"


def command(op, *args):
    if op == "dashboard":
        return dashboard()
    if op == "sensors":
        return telemetry.sample()
    if op == "queue":
        return dict(downloads=transfers.snapshot())
    if op == "library":
        return scout.library()
    if op == "browse":
        browse(*args)
        return
    if op == "drain":
        transfers.drain()
        return
    if op == "run":
        data = json.loads(sys.stdin.buffer.read(65536))
        if not isinstance(data, dict):
            raise ValueError("Invalid playground input")
        return dict(
            result=inference.execute(
                data, lambda s: catalog.emit(dict(progress=s)), lambda s: catalog.emit(dict(delta=s))
            )
        )
    if op == "preference":
        if args == ("online", "off") and any(
            j["state"] in transfers.ACTIVE + ("queued",) for j in transfers.snapshot()
        ):
            raise ValueError("Pause active transfers before switching offline")
        return maintenance.preference(*args)
    if op in ("download", "npu", "repair", "upgrade", "control"):
        return transfer(op, *args)
    if op == "verify":
        last = [0.0]

        def progress(done, total):
            if time.monotonic() - last[0] > 0.5:
                catalog.emit(dict(progress=f"Verifying · {done / max(1, total):.0%}"))
                last[0] = time.monotonic()

        model = inventory.discover().get(args[0])
        if not model:
            raise ValueError("Model no longer available")
        return inventory.verify(model, progress)
    if op in ("remove", "restore", "purge", "clear_part"):
        return getattr(maintenance, op)(*args)
    if op == "export":
        return maintenance.export_report()
    if op == "fix":
        online()
        return maintenance.repair_runtime(*args)
    if op == "updates":
        online()
        return maintenance.check_updates()
    if op in ("start", "stop"):
        if not inventory.UID.fullmatch(args[0]):
            raise ValueError("Unknown server")
        scout.action(op, *args)
        return scout.library().get("message", "Refresh Library")
    raise ValueError("Unknown operation")


if __name__ == "__main__":
    os.umask(0o077)
    try:
        result = command(*sys.argv[1:])
        if result is not None:
            catalog.emit(dict(message=result) if isinstance(result, str) else result)
    except (URLError, ConnectionError, TimeoutError, http.client.HTTPException):
        catalog.emit(dict(error="Connection failed · check connectivity and try again"))
    except (KeyError, TypeError, IndexError, json.JSONDecodeError):
        catalog.emit(dict(error="The selection changed · refresh and retry"))
    except ValueError as exc:
        catalog.emit(dict(error=str(exc)[:200]))
    except (subprocess.SubprocessError, OSError):
        catalog.emit(dict(error="Operation failed · check storage, device access and runtimes"))
    except KeyboardInterrupt:
        pass
