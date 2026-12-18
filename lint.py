#!/usr/bin/env python3
"""Mirror the host's virtual qs module prefix for the Qt static checker."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

root = Path(__file__).resolve().parent
shell = Path(os.getenv("OMARCHY_PATH", "/usr/share/omarchy")) / "shell"
lint = shutil.which("qmllint") or "/usr/lib/qt6/bin/qmllint"
cache = root / "data" / "__pycache__"
cache.mkdir(mode=0o700, parents=True, exist_ok=True)
with tempfile.TemporaryDirectory(dir=cache) as tmp:
    for module in ("Ui","Commons"):
        shutil.copytree(shell/module, Path(tmp)/"qs"/module)
    raise SystemExit(subprocess.call([lint, "-I", shell, "-I", tmp, *sorted(root.glob("*.qml")), *sorted((root/"ui").glob("*.qml"))]))

