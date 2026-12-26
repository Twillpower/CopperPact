"""Build a matched pair without uploading, running or installing the engine."""

import hashlib
import json
from importlib.metadata import distribution
from pathlib import Path
import platform
import subprocess
import sys

from build import ROOT, build


def main():
    if sys.platform != "win32" or platform.machine().lower() not in ("amd64", "x86_64"):
        raise SystemExit("需要 Windows x64 构建机")
    version = json.loads((ROOT / "extension/extension.json").read_text("utf8"))["version"]
    name = f"CopperPact-Setup-{version}-win-x64"
    work = ROOT / ".local" / "win-build"
    work.mkdir(exist_ok=True, parents=True)
    dest = ROOT / "dist"
    data = ["assistant.html", "sheet.js", "board_native.js", "folio.js", "section.js", "maze.js"]
    assets = [(f"copperpact/{item}", "copperpact") for item in data]
    assets += [(item, ".") for item in ("extension/extension.json", "NOTICE", "LICENSE")]
    assets.append((Path(sys.base_prefix) / "LICENSE.txt", "licenses/python"))
    pyinstaller = distribution("pyinstaller")
    assets.extend((pyinstaller.locate_file(item), "licenses/pyinstaller")
                  for item in pyinstaller.files if item.name == "COPYING.txt")
    assets.extend((item, "licenses/" + item.parent.name)
                  for item in (Path(sys.base_prefix) / "tcl").glob("*/license.terms"))
    subprocess.run([
        sys.executable, "-B", "-m", "PyInstaller", "--onefile", "--windowed", "--noupx",
        "--noconfirm", "--log-level", "WARN", "--name", name, "--paths", str(ROOT),
        "--specpath", str(work), "--workpath", str(work), "--distpath", str(dest),
        *[f"--add-data={ROOT / item}:{folder}" for item, folder in assets],
        "extension/windows_engine.py"
    ], cwd=ROOT, check=True)
    installer = dest / (name + ".exe")
    # One key per build. The trusted plugin pins both key and digest. No
    # signing secret is written to disk or shipped with either artifact.
    result = subprocess.check_output(["node", "-e", """
        const {generateKeyPairSync, sign, verify} = require('node:crypto');
        const {publicKey, privateKey} = generateKeyPairSync('rsa', {modulusLength:3072});
        const data = require('node:fs').readFileSync(process.argv[1]);
        const signature = sign('sha256', data, privateKey);
        if (!verify('sha256', data, publicKey, signature)) process.exit(1);
        console.log(JSON.stringify({
            spki: publicKey.export({type:'spki',format:'der'}).toString('base64'),
            signature: signature.toString('base64')
        }));
    """, str(installer)])
    digest = hashlib.sha256(installer.read_bytes()).hexdigest()
    info = dict(json.loads(result), version=version, size=installer.stat().st_size, sha256=digest)
    print(installer, digest)
    for offline in (True, False):
        package = build(dest / ("offline" if offline else "online"),
                        release=dict(info, offline=offline), installer=installer if offline else None)
        print(package, hashlib.sha256(package.read_bytes()).hexdigest())


if __name__ == "__main__":
    main()
