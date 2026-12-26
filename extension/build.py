"""Build a small deterministic EasyEDA extension from an explicit allowlist."""

import json
from pathlib import Path
import zipfile

ROOT = Path(__file__).resolve().parents[1]
FILES = {
    "extension.json": "extension/extension.json",
    "dist/index.js": "extension/index.js",
    "iframe/index.html": "copperpact/assistant.html",
    "images/mark.svg": "docs/assets/mark.svg",
    "LICENSE": "LICENSE",
    "NOTICE": "NOTICE",
}


def build(output, *, release=None, installer=None):
    config = json.loads((ROOT / FILES["extension.json"]).read_text("utf8"))
    output.mkdir(parents=True, exist_ok=True)
    path = output / f"{config['name']}_v{config['version']}.eext"
    with zipfile.ZipFile(path, "w") as bundle:
        for name, src in FILES.items():
            entry = zipfile.ZipInfo(name)
            entry.create_system = 0
            text = (ROOT / src).read_text("utf8")
            if name == "iframe/index.html" and release:
                if release["version"] != config["version"] or release["offline"] != bool(installer):
                    raise ValueError("安装包与插件不匹配")
                marker = "/*WINDOWS_RELEASE*/ null"
                if text.count(marker) != 1:
                    raise ValueError("安装信息位置不唯一")
                text = text.replace(marker, json.dumps(release, sort_keys=True))
            bundle.writestr(entry, text.encode("utf8"), zipfile.ZIP_DEFLATED)
        if installer:
            bundle.write(installer, "engine/" + installer.name)
    return path


if __name__ == "__main__":
    print(build(ROOT / "dist"))
