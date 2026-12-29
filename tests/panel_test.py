"""Exercise the actual QML pages with deterministic device, catalog and process fixtures."""

import argparse
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GB = 1024**3


def fixture():
    rows = []
    picks = []
    for n, repo in enumerate(
        [
            "Qwen/Qwen2.5-Coder-7B-Instruct-GGUF",
            "HuggingFace/SmolVLM2-2.2B-GGUF",
            "BlackForest/FLUX.2-Klein",
            "ACE-Step/ACE-Step-1.5",
            "open/whisper",
        ]
    ):
        q = dict(
            files=[["model.gguf", 4 * GB, "a" * 64]],
            label="Q4_K_M" if n < 2 else "Pipeline",
            size=4 * GB,
            rank=0,
            host=6 * GB,
            device=0,
            remaining=4 * GB,
            blocked="" if n < 4 else "No runtime",
        )
        row = dict(
            group=n,
            repo=repo,
            recipe="" if n < 2 else "recipe",
            sha="c" * 40,
            license="apache-2.0",
            task="generate",
            public=True,
            date="2026-12-01",
            basis="F16",
            kv=2 * GB,
            downloads=43120,
            likes=315,
            quants=[
                q,
                dict(
                    q,
                    files=[["large.gguf", 6 * GB, "b" * 64]],
                    size=6 * GB,
                    label="Q8_0",
                    rank=2,
                    blocked="Over budget",
                ),
            ],
        )
        rows.append(row)
        picks.append(
            dict(
                q,
                repo=repo,
                recipe=row["recipe"],
                sha=row["sha"],
                index=0,
                name=repo,
                why="At least 15% headroom · 43,120 downloads · 315 likes",
            )
            if n < 4
            else dict(empty="No compatible runtime")
        )
    rows.insert(1, dict(rows[0], repo="bartowski/Granite-3B-GGUF"))
    models = []
    for i, (title, kind, devices, source) in enumerate(
        [
            ("Qwen3 4B", "npu", ["NPU"], "Pi"),
            ("Orchid 8B", "text", ["GPU", "CPU"], "Scout"),
            ("SmolVLM2-2.2B-Instruct", "vision", ["GPU", "CPU"], "Pi"),
            ("Kokoro 82M", "speech", ["CPU"], "Pi"),
            ("Whisper Large v3 Turbo", "transcribe", ["CPU"], "Pi"),
            ("Qwen2.5 Coder 7B", "text", ["GPU", "CPU"], "Ollama"),
            ("Qwen3 Embedding", "embedding", [], "Hugging Face"),
        ]
    ):
        key = ["npu-4", "0123456789abcdef", "smol", "kokoro", "whisper", "code", "embedding"][i]
        models.append(
            dict(
                key=key,
                uid=key if i == 1 else "",
                title=title,
                kind=kind,
                source=source,
                aliases=[],
                quant="INT4" if not i else "Q4_K_M" if i in (1, 2, 5) else "",
                format="OpenVINO" if not i else "GGUF",
                size=(i + 2) * GB,
                hashes=[[GB, "d" * 64]],
                location="~/Models/" + title,
                files=1,
                engine="chat",
                managed=i == 1,
                complete=True,
                running=False,
                verified=i == 1,
                port=11439,
                signature="test",
                routes=[dict(device=d, blocked="", host=8 * GB, measured=None) for d in devices],
            )
        )
    goal = dict(
        key="npu-4", device="NPU", why="NPU preferred for low power · 25.9 tok/s measured", host=10 * GB
    )
    gpu = dict(key="smol", device="GPU", why="61.3 tok/s measured", host=4 * GB)
    sensors = dict(
        cpu="Intel Core Ultra 7 356H",
        cpuTemp=55,
        cpuLoad=12.8,
        gpuLoad=41.6,
        gpuActivity="GT awake",
        gpuMHz=1100,
        npuLoad=0,
        npuMHz=0,
        threads=16,
        battery=83,
        watts=12.4,
        total=32 * GB,
        available=22 * GB,
        status="Discharging",
    )
    hw = dict(
        sensors=sensors,
        free=sensors["available"],
        total=sensors["total"],
        backend="Vulkan",
        unified=True,
        disk=450 * GB,
        gpu="intel-xe-b0a0",
        gpuRam=23 * GB,
        gpuFree=17 * GB,
        runtimes=["chat", "vision", "sdcpp", "acestep"],
        native=dict(cpu=True, gpu="Vulkan0", vision=True, version="12359"),
        local=dict(
            device=dict(ready=True, whisper=True, name="Intel AI Boost · OpenVINO"),
            models=[
                dict(key=v, title="Qwen3 " + v + "B · INT4", ram=r, size=n, local=r == 10, fits=True)
                for v, r, n in [("4", 10, 2286320358), ("1.7", 7, 1208321205), ("0.6", 5, 454748065)]
            ]
            + [
                dict(
                    key="whisper-tiny",
                    title="Whisper Tiny · INT8",
                    kind="transcribe",
                    size=48792323,
                    ready=True,
                    ram=4,
                    fits=True,
                    local=False,
                )
            ],
            speech=[dict(title=m["title"], key=m["key"], fits=True, local=True) for m in models[3:5]],
        ),
    )
    benchmarks = [
        dict(
            title=title,
            tps=speed,
            ttft=ttft,
            seconds=2,
            rss=mem,
            load=load,
            watts=power,
            temperature=temp,
            gpuBuffers=gpu_ram,
            current=True,
            at=1798000600 - 30 * i,
            checks=3,
            correct=2,
            exact=0,
            quant=quant,
            device=device,
            key=title,
        )
        for i, (title, device, quant, speed, ttft, mem, load, power, temp, gpu_ram) in enumerate(
            [
                ("SmolVLM2-2.2B", "GPU", "Q4_K_M", 61.29, 127, 113491968, 0.76, 15.8, 57, 1930659103),
                ("SmolVLM2-2.2B", "CPU", "Q4_K_M", 48.72, 355, 2770571264, 0.91, 25.4, 67, None),
                ("Qwen3 4B", "NPU", "INT4", 25.86, 1432, 2963648512, 1.96, 11.1, 58, None),
            ]
        )
    ]
    downloads = [
        dict(
            id="1" * 16,
            title="Granite 3B · Q4_K_M",
            state="paused",
            done=GB,
            total=2 * GB,
            speed=0,
            eta=None,
            message="Paused",
        )
    ]
    for row in rows:
        if row["group"]<2:
            row.update(recommended=0,advice="Q4_K_M · fits with headroom")
            row["quants"][0].update(contextHint=8192,speedHint=dict(tps=31.8,device="GPU",samples=2))
            row["quants"][1]["smaller"]=0
    for r in benchmarks:
        r.update(mode="Balanced",system="6.18.2",runtime="12359",setup="abc12345")
    hw.update(threads=4,limit=85,mode="Balanced")
    stamp=1798000600
    sensors.update(at=stamp,consumers=[dict(name=name,percent=v) for name,v in
        [("foot",12.4),("quickshell",3.8),("pipewire",2.4),("firefox",1.2),("python3",0.6)]])
    board = dict(
        trend=[dict(at=stamp-10*(30-i),cpuTemp=n,watts=round(n*.2,1),cpuLoad=i*1.1)
            for i,n in enumerate([55,57,58,60,66,64,67,70,63,68,59,58,56,54,52,54,60,58,57,62,64,65,59,57,58,59,61,57,55,56])],
        api=dict(active=False,pi=True),
        tuning=dict(learn=False,keepSensors=True,bar=True,context=4096,kvCache="f16",speculative=False,memoryEnabled=False,smartRouting=False,observability=False),
        regressions=[],
        knowledge=[],
        fleet=dict(peers=[],servePeers=False,fleetAuto=False),
        pipelines=[dict(id="builtin-polish",title="Polish & Action Items",builtin=True,showInBar=True,steps=[dict(kind="prompt",persona="Editor",template="{{input}}",device="Auto",collection="",maxTokens=512)])],
        studio=dict(ocrReady=True,clipReady=True,speechReady=True,media=[]),
        adapters=dict(adapters=[],bindings={},datasets=[]),
        jobs=[],
        advisor=dict(candidates=[],suites=["coding","reasoning"]),
        memory=dict(enabled=False,count=0,items=[]),
        mcp=dict(mcpServers={}),
        observability=dict(enabled=False,totalRuns=0,totalTokens=0,warmRate=0,errorRate=0,estimatedWh=0,models=[]),
        profiles=dict(active="",profiles=[dict(id="coding-workstation",name="Coding Workstation",builtin=True)]),
        packs=[dict(id="rust-systems-pack",title="Rust & Systems Audit Pack",description="Audit",builtin=True,installed=False)],
        hw=hw,
        models=models,
        usage=dict(managed=3 * GB, shared=0, external=12 * GB),
        lib=dict(items={}),
        picks={
            "Auto": dict(balanced=goal, fastest=gpu, speech=dict(goal, key="kokoro"), vision=gpu),
            "NPU": dict(npu=goal),
            "GPU": dict(balanced=gpu),
            "CPU": {},
        },
        personal=dict(favorites=[], defaults={}, ratings={}, votes=0),
        defaultOptions=dict(balanced=["npu-4", "smol", "code"], npu=["npu-4"], speech=["kokoro"]),
        voteGoals=["balanced", "coding", "reasoning", "summarize", "vision", "private"],
        benchmarks=benchmarks,
        prefs=dict(autoUpdates=False, online=True),
        updates=dict(at=0, errors=0, rows=[]),
        removed=[],
        orphans=[],
        downloads=downloads,
        fixes=[],
    )
    return dict(board=board, catalog=dict(rows=rows, picks=picks, key="popular", time=1798000300))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--screens", type=Path)
    parser.add_argument("--case", action="append", default=[])
    parser.add_argument("--compact", action="store_true")
    parser.add_argument("--light", action="store_true")
    parser.add_argument("--size", type=int, nargs=2, metavar=("WIDTH", "HEIGHT"), help="Try the size of a tile")
    args = parser.parse_args()
    if args.screens:
        args.screens.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory() as tmp:
        d = Path(tmp)
        shutil.copytree(ROOT / "tests/panel", d, dirs_exist_ok=True)
        shutil.copytree(ROOT / "ui", d, dirs_exist_ok=True)
        panel = d / "ScoutPanel.qml"
        text = panel.read_text()
        aliases = dict(
            panel="card",
            input="search",
            hub="catalog",
            scan="dashboard",
            control="controller",
            view="list",
            collectionView="collection",
            benchView="bench",
            playView="play",
            queueView="downloadsView",
            sampler="sample",
            trendTest="trends",
            queueTest="queue",
            serverTest="library",
            settingsView="hardwareView",
            alertBox="confirmBody",
            defaultTest="defaultPicker",
            shelfTest="shelf",
            homeTest="home",
            arenaTest="arena",
            managerTest="manager",
            studioTest="studio",
            workTest="work",
            chatTest="chat",
        )
        text = text.replace(
            "    id: root\n",
            "    id: root\n" + "".join(f"    property alias {k}: {v}\n" for k, v in aliases.items()),
        )
        panel.write_text(text)
        for name, aliases in {
            "ChatView": {"workerTest":"worker","draftTest":"draft","pickerTest":"picker","selectionTest":"selection","customTest":"custom"},
            "ArenaView": {"workerTest":"runner","selectorTest":"selector","graphTest":"chart"},
            "StorageView": {"workerTest":"worker","targetTest":"target","sourceTest":"source","projectorTest":"projector"},
            "ReviewView": {"micTest":"mic","requestTest":"request","goalTest":"goal"},
            "TrialsView": {"requestTest":"worker"},
            "FlowView": {"requestTest":"worker","inputTest":"input","templateTest":"templateBox","nameTest":"name"},
            "WorkView": {"flowTest":"flows","trialsTest":"trials","reviewTest":"reviewView","projectsViewTest":"projectsView","jobsViewTest":"jobsView","tuneTest":"tune","runtimeTest":"runtime"},
            "ProjectsView": {"requestTest":"request","queryTest":"query"},
            "QueueView": {"requestTest":"request","promptsTest":"prompts"},
            "TuneView": {"requestTest":"request"},
            "RuntimeView": {"requestTest":"request"},
            "StudioView": {"workerTest":"worker","selTest":"sel"},
            "HomeView": {"traceTest":"trace"},
            "PlaygroundView": {
                "promptBox": "prompt",
                "workerTest": "worker",
                "optionA": "pickerA",
                "optionB": "pickerB",
                "resultA": "first",
                "resultB": "second",
                "picture": "image",
            },
            "BenchView": {"workerTest": "runner", "testerTest": "tester", "pickerTest": "choice", "repeatTest": "repeatPicker"},
        }.items():
            p = d / (name + ".qml")
            p.write_text(
                p.read_text().replace(
                    "    id:view\n",
                    "    id:view\n"
                    + "".join(f"    property alias {k}: {v}\n" for k, v in aliases.items()),
                    1,
                )
            )
        p = d / "PromptShelf.qml"
        p.write_text(
            p.read_text().replace(
                "    id:shelf\n",
                "    id:shelf\n    property alias workerTest: worker\n    property alias nameBox: name\n",
                1,
            )
        )
        panel = d / "LibraryView.qml"
        panel.write_text(
            panel.read_text().replace(
                "    id: view\n",
                "    id: view\n    property alias filterBox: filter\n    property alias detailView: detail\n",
                1,
            )
        )
        # Stub signal delivery because the test process never starts a child.
        p = d / "RunProcess.qml"
        p.write_text(p.read_text().replace("worker.signal(15)", "worker.finish()"))
        p = d / "qs/Commons/Color.qml"
        theme = (
            ("#f5f7fd", "#20263d", "#315eae", "#984322")
            if args.light
            else ("#1a1b26", "#c0caf5", "#7aa2f7", "#ff9e64")
        )
        p.write_text(
            p.read_text()
            .replace("#222222", theme[0])
            .replace("#eeeeee", theme[1])
            .replace("#91cc72", theme[2])
            .replace("#ffa07a", theme[3])
        )
        (d / "Fixture.js").write_text(
            "var testData="
            + json.dumps(fixture())
            + "\nvar screenshots="
            + json.dumps(str(args.screens.resolve()) if args.screens else "")
            + "\nvar size="
            + json.dumps(args.size or ([752, 614] if args.compact else [1110, 910]))
        )
        runner = shutil.which("qmltestrunner") or "/usr/lib/qt6/bin/qmltestrunner"
        env = dict(
            os.environ,
            QT_QPA_PLATFORM="offscreen",
            QT_QUICK_BACKEND="software",
            QML_DISABLE_DISK_CACHE="1",
            QT_QUICK_CONTROLS_STYLE="Basic",
        )
        cmd = [runner, "-import", tmp, "-input", tmp, "-maxwarnings", "80", *["ScoutPanel::test_"+case for case in args.case]]
        result = subprocess.run(cmd, env=env, timeout=120)
        raise SystemExit(result.returncode)


if __name__ == "__main__":
    main()
