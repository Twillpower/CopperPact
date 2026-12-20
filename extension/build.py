"""Build a small deterministic EasyEDA extension from an explicit allowlist."""

import json
from pathlib import Path
import zipfile

ROOT = Path(__file__).resolve().parents[1]
FILES = {
    "extension.json": "extension/extension.json",
    "dist/index.js": "extension/index.js",
    "iframe/index.html": "copperpact/assistant.html",
    "iframe/control.html": "copperpact/assistant.html",
    "images/mark.svg": "docs/assets/mark.svg",
    "LICENSE": "LICENSE",
    "NOTICE": "NOTICE",
}


def build(output):
    config = json.loads((ROOT / FILES["extension.json"]).read_text("utf8"))
    output.mkdir(exist_ok=True)
    path = output / f"{config['name']}_v{config['version']}.eext"
    with zipfile.ZipFile(path, "w") as bundle:
        for name, src in FILES.items():
            entry = zipfile.ZipInfo(name)
            entry.create_system = 0
            text = (ROOT / src).read_text("utf8")
            if name == "iframe/control.html":
                text = text.replace('<html lang="zh-CN">', '<html lang="zh-CN" data-control>', 1)
            bundle.writestr(entry, text.encode("utf8"), zipfile.ZIP_DEFLATED)
    return path


if __name__ == "__main__":
    print(build(ROOT / "dist"))
