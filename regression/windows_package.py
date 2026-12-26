"""Inspect both archives and test their actual inline scripts without executing the EXE."""

import json
from pathlib import Path
import subprocess
from zipfile import ZipFile

root = Path(__file__).resolve().parents[1]
version = json.loads((root / "extension/extension.json").read_text("utf8"))["version"]
installer = root / "dist" / f"CopperPact-Setup-{version}-win-x64.exe"
for kind in ("offline", "online"):
    path = installer.parent / kind / f"copperpact_v{version}.eext"
    with ZipFile(path) as archive:
        assert archive.testzip() is None
        assert json.loads(archive.read("extension.json"))["version"] == version
        name = "engine/" + installer.name
        if kind == "offline":
            assert archive.read(name) == installer.read_bytes()
        else:
            assert name not in archive.namelist()
        subprocess.run(["node", "regression/windows_engine.mjs", str(installer)],
                       input=archive.read("iframe/index.html"), cwd=root, check=True)
