"""Opt-in offline wheel smoke test. Build dependencies must already be installed."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile


class InstalledTests(unittest.TestCase):
    def test_extension_package(self):
        from extension.build import build, ROOT

        with tempfile.TemporaryDirectory() as tmp:
            first = build(Path(tmp) / "a")
            other = build(Path(tmp) / "b")
            self.assertEqual(first.read_bytes(), other.read_bytes())
            with zipfile.ZipFile(first) as bundle:
                self.assertCountEqual(bundle.namelist(), [
                    "extension.json", "dist/index.js", "iframe/index.html",
                    "images/mark.svg", "LICENSE", "NOTICE",
                ])
                manifest = json.loads(bundle.read("extension.json"))
                self.assertEqual(first.name, f"{manifest['name']}_v{manifest['version']}.eext")
                script = bundle.read(manifest["entry"].removeprefix("./") + ".js").decode()
                for location in ("home", "sch", "pcb"):
                    item, = manifest["headerMenus"][location][0]["menuItems"]
                    self.assertEqual(item["registerFn"], "openAssistant")
                    self.assertIn("function " + item["registerFn"] + "(", script)
                self.assertIn('"/iframe/index.html"', script)
                self.assertNotIn("control.html", script)
                self.assertEqual(bundle.read("iframe/index.html").decode(),
                                 (ROOT / "copperpact/assistant.html").read_text("utf8"))

    def test_wheel_without_assets(self):
        # Keep pip's nested wheel cache below Windows' legacy path length limit.
        base = Path(self.enterContext(tempfile.TemporaryDirectory(dir=Path.cwd())))
        env = dict(os.environ, TEMP=str(base), TMP=str(base), TMPDIR=str(base))
        source, target, work = (base / name for name in ("source", "installed", "work"))
        work.mkdir()
        root = Path(__file__).resolve().parents[1]
        shutil.copytree(root / "copperpact", source / "copperpact",
                        ignore=shutil.ignore_patterns("__pycache__"))
        for name in ("pyproject.toml", "README.md", "LICENSE", "NOTICE"):
            shutil.copy(root / name, source)
        for action, options in [("wheel", ["--no-build-isolation", "--wheel-dir", str(base), str(source)]),
                                ("install", ["--target", str(target)])]:
            if action == "install":
                wheel, = base.glob("*.whl")
                with zipfile.ZipFile(wheel) as z:
                    self.assertIn("copperpact/sheet.js", z.namelist())
                    self.assertIn("copperpact/board_native.js", z.namelist())
                    self.assertIn("copperpact/assistant.html", z.namelist())
                    self.assertIn("copperpact/agent_server.py", z.namelist())
                    for module in ("checkpoint","stage_proof","eda_stdio","desktop_layout",
                                   "board_checkpoint","board_visual","live_dialog"):
                        self.assertIn("copperpact/"+module+".py",z.namelist())
                    self.assertTrue(all(p.startswith("copperpact/") or ".dist-info/" in p
                                        for p in z.namelist()))
                options.append(str(wheel))
            cmd = [sys.executable, "-B", "-X", "utf8", "-m", "pip", "--isolated",
                   "--disable-pip-version-check", action, "--no-deps", "--no-index", "--no-cache-dir"]
            p = subprocess.run(cmd + options, cwd=work, capture_output=True, timeout=90, env=env)
            self.assertEqual(p.returncode, 0, p.stderr)

        def run(code, *args):
            # The isolated child has no current directory, site-packages or source tree on sys.path.
            bootstrap = "import sys; sys.path.insert(0,sys.argv.pop(1)); from copperpact.cli import main; sys.exit(main())"
            p = subprocess.run([sys.executable, "-B", "-I", "-S", "-X", "utf8", "-c",
                                bootstrap, str(target), *args], cwd=work, capture_output=True,
                               encoding="utf8", timeout=20)
            self.assertEqual(p.returncode, code, p.stdout + p.stderr)
            return p

        run(0, "--help")
        smoke = """
import sys
sys.path.insert(0, sys.argv[1])
from copperpact.agent_server import Conversation, files
from copperpact.checkpoint import listing
from copperpact.stage_proof import prove
from copperpact.eda_stdio import connect
assert all(callable(f) for f in (listing,prove,connect))
from copperpact.board_flow import execute
from copperpact.board_native import apply
from copperpact.board_pth import derive
from copperpact.board_index import projected
from copperpact.board_windows import windows
assert all(callable(f) for f in (execute, apply, derive, projected, windows))
assert files("copperpact").joinpath("board_native.js").is_file()
chat = Conversation()
chat.advance(dict(action='send', revision=chat.revision, model='local', text='UART 转 RS485'))
assert chat.stage == 'input' and '速率' in chat.history[-1]['text']
from copperpact.project_dialog import ProjectDialog
project = ProjectDialog(Conversation(), 'projects')
project.advance(dict(action='project_create', revision=project.state()['revision'], name='离线测试'))
project.advance(dict(action='send', revision=project.state()['revision'], text='两输入或门', model='local'))
workspace = project.state()['workspace']
assert workspace['questions'] and workspace['current']['knowledge'][0]['text'] == '两输入或门'
reopened = ProjectDialog(Conversation(), 'projects')
assert reopened.state()['workspace']['current'] is None
assert reopened.state()['workspace']['projects'][0]['id'] == workspace['current']['id']
from copperpact.autodesign import propose_design
from copperpact.chat_revision import movement
from copperpact.gates import intent
from copperpact.intent import request
from copperpact.power_dialog import recognize
from copperpact.power_flow import connectors
from copperpact.regulator import feedback
from copperpact.topologies import compare
from copperpact.converter_research import discover
from copperpact.spice import measurements
from copperpact.board_guide import defaults, _parse
assert _parse("48 × 22 mm，X43 靠右", ["X43"], None)["size"] == [48000,22000]
assert defaults()["width"] > 0
assert callable(discover) and callable(measurements)
assert compare(dict(in_mv=2800,out_mv=4500,load_ma=120,available_ma=350,
                    tolerance_pct=4,ripple_mv=13,efficiency_pct=83))["Boost"]["possible"]
assert recognize("一块可调稳压模块") and len(connectors()) == 2 and callable(feedback)
assert movement('将 R3 向上平移 150 mil') == ('R3', 0, 15)
assert intent(request(['与非门，电源 5 V，输入同电平，可用电流 6 mA，4800 bps，高阻输入']))['truth'] == '1110'
turn = 'USB 转 UART，USB 供电，电源 5 V，可用电流 55 mA，自动方向，非隔离，38400 bps'
result, profile, study = propose_design(request([turn], proposal=dict(
    questions=[], facts=[dict(kind="function", source_turn=1, quote=turn)])))
assert result['circuit'] and study['capacity_ma'] == 55 and len(profile['connectors']) == 2
assert b'CopperPact' in files('copperpact').joinpath('assistant.html').read_bytes()
"""
        subprocess.run([sys.executable, "-B", "-I", "-S", "-X", "utf8", "-c", smoke, str(target)],
                       cwd=work, timeout=20, check=True)
        run(0, "power", "--voltage", "9V", "--current", "1A", "--limit", "9W")
        first = run(3, "wish", "做一块 USB 转 RS485 通信板", "--json", "--save")
        saved = first.stderr.strip()
        self.assertEqual(json.loads(run(3, "preview", saved, "--json").stdout), json.loads(first.stdout))
        run(1, "wish", "负载功率上限 24W，20V 持续 2A")
        job = {"schema": "copperpact.planning.v1",
               "request": {"schema": "copperpact.request.v2", "project_id": "blank", "name": "other",
                           "turns": ["USB 转 UART，USB 供电，非隔离，自动方向，9600 bps"]},
               "parameters": {"mv": 5000, "logic_mv": 5000, "available_ma": 90,
                              "allocations_ma": {"bridge": 35}, "resources": {}}}
        (work / "job.json").write_text(json.dumps(job), encoding="utf8")
        planned = run(5, "plan", "job.json", "--json", "--save")
        self.assertEqual(json.loads(planned.stdout)["modules"], ["bridge"])
        saved_plan = planned.stderr.strip()
        self.assertEqual(json.loads(run(5, "preview", saved_plan, "--json").stdout), json.loads(planned.stdout))
        diff = run(5, "compare", saved_plan, saved_plan, "--json")
        self.assertEqual(json.loads(diff.stdout)["nets"], {})
        # Use a new topology with no modules, coordinates, or example files.
        doc = dict(schema="copperpact.sheet.v2", project_id="plain", name="Pair", source="mock",
                   parts={"x":["P1","C1"], "y":["P2","C1"]},
                   nets={"test":["x.1","y.1"]}, nc=[])
        lib = dict(schema="copperpact.bindings.v1", source="mock",
                   parts={"C1":dict(name="point", roles=["1"], device="1"*32, footprint="2"*32)})
        expected = dict(schema="copperpact.expected.v1", project_id="plain", source="hand",
                        pins={"P1":["C1","TEST"], "P2":["C1","TEST"]})
        for filename, data in [("sheet",doc), ("lib",lib), ("expected",expected)]:
            (work / filename).write_text(json.dumps(data), encoding="utf8")
        preview = run(5,"draw","sheet","--library","lib","--expected","expected","--json")
        self.assertEqual(len(json.loads(preview.stdout)["page"]["frames"]), 1)
        # Exercise packaged code lookup from a neutral directory without a client.
        bootstrap = """
import sys
sys.path.insert(0, sys.argv.pop(1))
from copperpact.drawing import files
from copperpact.revision import translate
assert 'sch_SourcePin' in files('copperpact').joinpath('sheet.js').read_text('utf8')
obs = dict(parts=[dict(ref="P8", primitive="sense", at=[80,110], points=[[90,110]], pins=["IN"])],
           wires=[dict(id="sample", line=[120,110,90,110], net="IN")])
after, moves = translate(obs, {"P8":[85,110]})
assert after["wires"] == [dict(id="sample", line=[120,110,95,110], net="IN")]
assert moves[0]["wires"][0]["old"] == [120,110,90,110]
"""
        subprocess.run([sys.executable, "-I", "-B", "-S", "-c", bootstrap, str(target)],
                       cwd=work, env=env, check=True, timeout=20)
        run(6, "design", "not-opened")
        run(6, "schematic", "not-opened")
