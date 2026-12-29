#!/usr/bin/env python3
"""Run the release checks and build a deterministic runtime archive on demand."""

import argparse
import gzip
import hashlib
import json
import os
import re
import subprocess
import sys
import tarfile
import tempfile
from io import BytesIO
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PLUGIN = "io.github.xxtj1xx.model-scout"
FILES = (
    """
    activity.py model_files.py runtime_health.py task_replay.py
    ui/FlowView.qml ui/ReviewDiff.qml ui/RecordingView.qml recordings.py direct_cpu.py patch_lab.py sandbox_checks.py model_trials.py ui/ReviewView.qml ui/TrialsView.qml docs/PRODUCT-PLAN.md
    ui/RuntimeView.qml ui/ReviewSources.qml
    ui/WorkRequest.qml
    ui/WorkView.qml
    calibration.py
    ui/TuneView.qml
    ui/QueueView.qml
    ui/WorkInput.qml
    work_queue.py
    work_store.py
    project_files.py
    projects.py
    ui/ProjectChoice.qml
    ui/ProjectsView.qml
    LICENSE README.md CHANGELOG.md COMPATIBILITY.md ROADMAP.md preview.png
    docs/library.png docs/benchmark.png docs/npu.png docs/playground.png docs/hardware.png
    docs/prompts.png docs/review.png docs/chat.png docs/arena.png
    manifest.json model-scout.svg launcher.desktop.in ScoutButton.qml
    i18n/en.json npu-models.json npu-speech.json
    adapters.py advisor.py agent_loop.py arena.py bar_status.py bridge.py capability_broker.py conversation.py copilot_desk.py council.py desktop_io.py doctor.py embeddings.py fleet.py fleet_cluster.py graph_rag.py insights.py jobs.py knowledge.py mcp_bridge.py memory_vault.py observability.py packs.py pipelines.py profiles_mgr.py smart_router.py storage.py studio.py swarm_local.py training_lab.py vitals.py voice_assistant.py volumes.py model-scout-api.ts
    catalog.py desk.py engines.py experiments.py hardware.py inference.py inventory.py local_models.py
    maintenance.py npu_worker.py personal.py recommend.py trending.py checkup.py routing.py scout.py telemetry.py transfers.py workloads.py
    ui/ScoutPanel.qml ui/LibraryView.qml ui/PlaygroundView.qml ui/BenchView.qml
    ui/DownloadsView.qml ui/HardwareView.qml ui/Meter.qml ui/Ink.qml ui/Tap.qml
    ui/Field.qml ui/Selector.qml ui/RunPicker.qml ui/RunProcess.qml ui/Response.qml
    ui/ArenaView.qml ui/HomeView.qml ui/ChatView.qml ui/StorageView.qml ui/StudioView.qml ui/Modes.qml ui/Trend.qml
    ui/PromptShelf.qml ui/TransferReview.qml
"""
).split()


def validate(root=ROOT):
    manifest = json.loads((root / "manifest.json").read_text())
    if manifest["id"] != PLUGIN or not re.fullmatch(r"\d+\.\d+\.\d+", manifest["version"]):
        raise ValueError("Unexpected plugin ID or version")
    if len(FILES) != len(set(FILES)) or not set(manifest["entryPoints"].values()) <= set(FILES):
        raise ValueError("Entry points must be in the release file list")
    for name in FILES:
        path = root / name
        if (
            not path.is_file()
            or path.is_symlink()
            or path.resolve() != (root.resolve() / name)
            or not 0 < path.stat().st_size <= 4 * 1024**2
        ):
            raise ValueError("Missing or unexpected release file " + name)
        if name.endswith(".json"):
            json.loads(path.read_text())
        if name.endswith(".py"):
            compile(path.read_bytes(), name, "exec")
    translations = json.loads((root / "i18n/en.json").read_text())
    for name in FILES:
        if name.endswith(".qml"):
            messages = set(re.findall(r'\bt\("([^"]+)"\)', (root / name).read_text()))
            missing = messages - set(translations)
            if missing:
                raise ValueError(f"Missing translations in {name} {sorted(missing)}")
    return manifest["version"]


def run_checks():
    commands = [
        [sys.executable, "-B", "-m", "unittest", "discover"],
        [sys.executable, "-B", "tests/review_demo.py"],
        [sys.executable, "-B", "tests/panel_test.py"],
        [sys.executable, "-B", "tests/panel_test.py", "--compact", "--light"],
        [sys.executable, "-B", "lint.py"],
        ["omarchy", "plugin", "validate", str(ROOT)],
    ]
    for cmd in commands:
        print("Running", " ".join(cmd), flush=True)
        subprocess.run(cmd, cwd=ROOT, check=True, timeout=240)


def write_archive(fileobj, root=ROOT):
    with gzip.GzipFile(fileobj=fileobj, filename="", mode="wb", mtime=0, compresslevel=9) as gz:
        with tarfile.open(fileobj=gz, mode="w", format=tarfile.USTAR_FORMAT) as archive:
            for name in sorted(FILES):
                content = (root / name).read_bytes()
                info = tarfile.TarInfo(PLUGIN + "/" + name)
                info.mode = 0o644
                info.size = len(content)
                archive.addfile(info, BytesIO(content))


def check_archive(path, root=ROOT):
    with tarfile.open(path, "r:gz") as archive:
        if archive.getnames() != [PLUGIN + "/" + n for n in sorted(FILES)]:
            raise ValueError("Unexpected archive contents")
        with tempfile.TemporaryDirectory() as tmp:
            clean = Path(tmp) / PLUGIN
            for item in archive:
                if not item.isreg() or item.mode != 0o644:
                    raise ValueError("Archive contains an unexpected file type or mode")
                name = item.name.split("/", 1)[1]
                content = archive.extractfile(item).read()
                if content != (root / name).read_bytes():
                    raise ValueError("Archive differs from " + name)
                dest = clean / name
                dest.parent.mkdir(exist_ok=True, parents=True)
                dest.write_bytes(content)
            validate(clean)
            # Catch missing Python modules before installing on a user's machine.
            subprocess.run(
                [sys.executable, "-B", "-c", "import desk, npu_worker, storage, arena, bridge, embeddings, fleet, fleet_cluster, graph_rag, knowledge, pipelines, studio, adapters, jobs, advisor, agent_loop, desktop_io, mcp_bridge, memory_vault, council, swarm_local, smart_router, observability, profiles_mgr, packs, doctor, capability_broker, insights, conversation, volumes, vitals, voice_assistant, copilot_desk, training_lab"],
                check=True,
                cwd=clean,
                env={k: v for k, v in os.environ.items() if k != "PYTHONPATH"},
                timeout=20,
            )
            subprocess.run(["omarchy", "plugin", "validate", str(clean)], check=True, timeout=20)


def build(output, version):
    output = output.resolve()
    if output.is_relative_to(ROOT):
        raise ValueError("Choose an output directory outside the plugin")
    output.mkdir(parents=True, exist_ok=True)
    final = output / ("model-scout-v" + version + ".tar.gz")
    with tempfile.TemporaryDirectory(dir=output) as tmp:
        staging = Path(tmp) / final.name
        with staging.open("xb") as stream:
            write_archive(stream)
        check_archive(staging)
        again = BytesIO()
        write_archive(again)
        payload = staging.read_bytes()
        if payload != again.getvalue():
            raise ValueError("Two independent archive writes produced different output")
        checksum = hashlib.sha256(payload).hexdigest()
        note = staging.with_suffix(".gz.sha256")
        note.write_text(checksum + "  " + final.name + "\n")
        staging.replace(final)
        note.replace(output / note.name)
    print("Archive", final)
    print("SHA-256", checksum)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["check", "build", "preview"], nargs="?", default="check",
                        help="preview packages a development snapshot with archive checks only")
    parser.add_argument("--output", type=Path, default=ROOT.parent)
    args = parser.parse_args()
    version = validate()
    if args.action == "preview":
        build(args.output, version + "-preview")
        print("Development preview only · release checks still required")
        return
    run_checks()
    if args.action == "build":
        build(args.output, version)
    print(f"Model Scout {version} release checks passed")


if __name__ == "__main__":
    main()
