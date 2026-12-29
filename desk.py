"""Bounded, line-delimited JSON interface for the Model Scout control panel."""

import http.client
import json
import os
import subprocess
import sys
import time
from urllib.error import URLError

import catalog
import activity
import experiments
import hardware
import inference
import inventory
import maintenance
import personal
import routing
import scout
import telemetry
import transfers
import vitals
import insights
import adapters
import advisor
import agent_loop
import bridge
import capability_broker
import copilot_desk
import council
import desktop_io
import doctor
import fleet
import fleet_cluster
import graph_rag
import jobs
import knowledge
import mcp_bridge
import memory_vault
import observability
import packs
import pipelines
import profiles_mgr
import studio
import swarm_local
import training_lab
import voice_assistant
import runtime_health
import calibration
import work_queue
import projects
import patch_lab
import model_trials
import model_files
import checkup
import trending

WORK_DESK = {
    "model-trials": model_trials.dispatch,
    "review": patch_lab.dispatch,
    "projects": projects.dispatch,
    "work-queue": work_queue.dispatch,
    "runtime": runtime_health.dispatch,
    "calibrate": calibration.dispatch,
    "checkup": checkup.dispatch,
}


def dashboard(refresh=False):
    projects.resume_watch()
    models = inventory.discover()
    hw = telemetry.overview(display=True, refresh=refresh)
    history = routing.history()
    preferences = personal.profile(models)
    routes = routing.options(models, hw, history)
    outside = model_files.running(models.values())
    for key in outside:
        for route in routes[key]:
            route["blocked"] = "Already running in another app"
    lib = scout.library()
    items = []
    for m in models.values():
        entry = lib["items"].get(m.key, {})
        items.append(
            dict(
                m.public(), imported=bool(entry.get("imported")),
                routes=routes[m.key],
                running=entry.get("running", False),
                outside=outside.get(m.key),
                tested=checkup.verdict(routes[m.key]),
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
    picks=routing.suggestions(models,hw,routes,preferences)
    free=routing.ideal(hw)
    best=routing.suggestions(models,free,routing.options(models,free,history),preferences)
    try:
        recent=patch_lab.recent()
    except (OSError,ValueError):
        recent=None
    return dict(
        recent=recent,activity=activity.snapshot(),hw=hw,
        models=items,
        usage=inventory.usage(models.values()),
        lib=lib,
        personal=preferences,
        defaultOptions={
            goal: [
                m.key
                for m in models.values()
                if m.complete and routes[m.key] and routing.match_goal(m, goal)
            ]
            for goal in personal.TASKS
        },
        voteGoals=personal.VOTE_TASKS,
        picks=picks, best=best, alternatives=insights.alternatives(models,routes,picks),
        benchmarks=history[::-1],
        regressions=insights.regressions(history,hw),
        knowledge=knowledge.listing(),
        fleet=fleet.summary(),
        cluster=fleet_cluster.summary(),
        pipelines=pipelines.listing(),
        studio=studio.summary(),
        adapters=adapters.listing(),
        jobs=jobs.listing(),
        advisor=advisor.summary(),
        memory=memory_vault.listing(),
        mcp=mcp_bridge.client_config(),
        observability=observability.summary(),
        profiles=profiles_mgr.listing(),
        packs=packs.listing(),
        voice=voice_assistant.summary(),
        copilot=copilot_desk.summary(),
        training=training_lab.listing(),
        broker=capability_broker.listing(),
        api=bridge.status(),tuning=vitals.preferences(),
        trend=vitals.trend() if vitals.preferences()["keepSensors"] else [],
        prefs=maintenance.settings(),
        updates=maintenance.updates(),
        removed=maintenance.removed(),
        orphans=maintenance.orphan_parts(),
        downloads=transfers.snapshot(),
        fixes=maintenance.runtime_fixes(hw),
    )


def browse(query="", mode="", target="Auto"):
    native=telemetry.native()
    hw = trending.machine(target,native)
    refs=insights.reference(hw,native)
    external = inventory.by_hash(inventory.external_entries())

    def send(obj):
        trending.apply(obj.get("rows",()))
        catalog.emit(insights.annotate(hardware.present(obj, hw, external),hw,refs))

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


def request_spec(op, *args):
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
    return spec


def transfer(op, *args):
    if op == "control":
        if args[1] == "resume":
            online()
        transfers.control(*args)
        if args[1] in ("resume", "cancel"):
            start_worker()
        return "Download list updated"
    online()
    spec = request_spec(op, *args)
    transfers.enqueue(spec)
    start_worker()
    return "Queued in Downloads"


def verification_progress():
    last = 0.0

    def progress(done, total):
        nonlocal last
        if time.monotonic() - last > 0.5:
            catalog.emit(dict(progress=f"Verifying · {done / max(1, total):.0%}"))
            last = time.monotonic()

    return progress


def conversation_text(text):
    text=text.decode("utf-8").strip()
    if len(text)>2800 or "\0" in text:raise ValueError("Select up to 2,800 characters of text")
    return text

def command(op, *args):
    if op == "dashboard":
        return dashboard(refresh=args == ("refresh",))
    if op == "sensors":
        reading=vitals.live(args==("detail",))
        if args==("detail",):
            reading["activity"]=activity.snapshot()
        return reading
    if op=="trending":return dict(trending=trending.listing(args==("refresh",)))
    if op=="tuning":return vitals.change(*args)
    if op=="api":return bridge.control(*args)
    if op=="voice-finish":
        (catalog.state_dir()/"voice.finish").touch(mode=0o600)
        return "Transcribing recording"
    if op=="voice-barge":
        voice_assistant.stop_speak()
        return "Stopped speech playback"
    if op=="job-cancel":
        jobs.dispatch({"action":"cancel","id":args[0]})
        return "Cancelling job"
    if op=="selection":
        text=subprocess.check_output(["wl-paste","--primary","--no-newline","--type","text"],timeout=4,stderr=subprocess.DEVNULL)
        if not text.strip() or len(text)>12000:raise ValueError("Select up to 2,800 characters in a Wayland app")
        return dict(result=dict(text=conversation_text(text)))
    if op == "preview":
        if args[0] not in ("download", "npu", "upgrade"):
            raise ValueError("Invalid transfer selection")
        return dict(preview=transfers.preview(request_spec(*args), verification_progress()))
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
    if op in ("favorite", "default", "vote", "reset-votes"):
        return personal.choice(op, *args)
    if op=="doctor":
        return dict(result=doctor.run_doctor(live=args==("live",)))
    if op in WORK_DESK:
        raw = sys.stdin.buffer.read(3 * 1024**2 + 1)
        if len(raw) > 3 * 1024**2:
            raise ValueError("Request too large")
        req = json.loads(raw or b"{}")
        if not isinstance(req, dict):
            raise ValueError("Expected a JSON object")
        return dict(result=WORK_DESK[op](req, lambda msg: catalog.emit(dict(progress=msg))))
    if op in ("run","prompts","conversation","arena","storage","knowledge","graph","fleet","cluster","pipelines","studio","adapters","jobs","advisor","memory","agent","mcp","desktop","council","swarm","broker","observability","profiles","packs","voice","copilot","training"):
        data = json.loads(sys.stdin.buffer.read(3*1024**2))
        if not isinstance(data, dict):
            raise ValueError("Invalid playground input")
        def notify(message):catalog.emit(dict(progress=message))
        if op=="graph":
            return dict(result=graph_rag.dispatch(data,notify))
        if op=="swarm":
            return dict(result=swarm_local.dispatch(data,notify,lambda s:catalog.emit(dict(delta=s))))
        if op=="broker":
            return dict(result=capability_broker.dispatch(data,notify))
        if op=="training":
            return dict(result=training_lab.dispatch(data,notify))
        if op=="cluster":
            return dict(result=fleet_cluster.dispatch(data,notify))
        if op=="copilot":
            return dict(result=copilot_desk.dispatch(data,notify))
        if op=="voice":
            return dict(result=voice_assistant.dispatch(data,notify))
        if op=="profiles":
            return dict(result=profiles_mgr.dispatch(data,notify))
        if op=="packs":
            return dict(result=packs.dispatch(data,notify))
        if op=="doctor":
            return dict(result=doctor.dispatch(data,notify))
        if op=="council":
            return dict(result=council.dispatch(data,notify,lambda s:catalog.emit(dict(delta=s))))
        if op=="observability":
            return dict(result=observability.dispatch(data,notify))
        if op=="memory":
            return dict(result=memory_vault.dispatch(data,notify))
        if op=="agent":
            return dict(result=agent_loop.dispatch(data,notify,lambda s:catalog.emit(dict(delta=s))))
        if op=="mcp":
            return dict(result=mcp_bridge.client_config())
        if op=="desktop":
            return dict(result=desktop_io.dispatch(data,notify))
        if op=="adapters":
            return dict(result=adapters.dispatch(data,notify))
        if op=="jobs":
            return dict(result=jobs.dispatch(data,notify))
        if op=="advisor":
            return dict(result=advisor.dispatch(data,notify))
        if op=="knowledge":
            return dict(result=knowledge.dispatch(data,notify))
        if op=="fleet":
            return dict(result=fleet.dispatch(data,notify))
        if op=="pipelines":
            return dict(result=pipelines.dispatch(data,notify,lambda s:catalog.emit(dict(delta=s))))
        if op=="studio":
            return dict(result=studio.dispatch(data,notify))
        if op=="conversation":
            import conversation
            return dict(result=conversation.dispatch(data,notify,lambda s:catalog.emit(dict(delta=s))))
        if op=="arena":
            import arena
            return dict(result=arena.dispatch(data,notify))
        if op=="storage":
            import storage
            return dict(result=storage.dispatch(data,notify))
        if op == "prompts":
            return dict(result=personal.templates(data))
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
        model = inventory.discover().get(args[0])
        if not model:
            raise ValueError("Model no longer available")
        return inventory.verify(model, verification_progress())
    if op in ("remove", "restore", "purge", "clear_part"):
        return getattr(maintenance, op)(*args)
    if op == "export":
        return maintenance.export_report()
    if op == "csv":
        return experiments.export_csv()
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
