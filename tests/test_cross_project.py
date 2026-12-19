"""R4 public CLI regression. Synthetic inputs only, no editor or external model.

The virtual dock, library identities, quotes and readback are test doubles.
This is neither a blind trial nor a native EDA result.
"""
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest


def request(project="delta37", name="检修座", speed=500001):
    text = f"USB 转 RS-485，USB供电，自动方向，非隔离，两线半双工，外部终端电阻，{speed} bps。"
    return dict(schema="copperpact.planning.v1",
                request=dict(schema="copperpact.request.v2", project_id=project, name=name, turns=[text]),
                parameters=dict(mv=5000, logic_mv=5000, available_ma=47,
                                allocations_ma={"bridge": 16, "line": 23}, resources={}))


def dock():
    # One six-contact service harness carries both interfaces in a nonstandard
    # order. The pin oracle below is independent of the solver and its preview.
    return dict(schema="copperpact.layout.v2", planning=request(),
                placement={"bridge": "U47", "bridge.bypass": "C43", "bridge.aux": "C45",
                           "line": "U67", "line.bypass": "C63"},
                boundary={"dock": ["J57", "C9876543210",
                                   ["out.b", "in.dp", "usb.gnd", "out.a", "usb.vbus", "in.dm"]]},
                layout={"sections": [["检修接口", [["bridge", "bridge.bypass", "bridge.aux",
                                              "line", "line.bypass", "dock"]]]]})


def oracle():
    return dict(schema="copperpact.expected.v1", project_id="delta37", source="synthetic pin ledger",
                pins={
                    "J57": ["C9876543210", "RS485.B", "USB.DP", "GROUND", "RS485.A", "POWER", "USB.DM"],
                    "U47": ["C99652", "USB.DP", "USB.DM", "GROUND", None, None, "UART.ENABLE",
                            "POWER", "UART.TX", "UART.RX", "BRIDGE.V3"],
                    "U67": ["C2671361", "UART.RX", "UART.ENABLE", "UART.ENABLE", "UART.TX",
                            "GROUND", "RS485.A", "RS485.B", "POWER"],
                    "C43": ["C1591", "POWER", "GROUND"], "C45": ["C1591", "BRIDGE.V3", "GROUND"],
                    "C63": ["C1591", "POWER", "GROUND"],
                })


def virtual_library():
    roles = {
        "C9876543210": ["B", "DP", "GND", "A", "VBUS", "DM"],
        "C99652": ["UD+", "UD-", "GND", "RTS#", "CTS#", "TNOW", "VCC", "TXD", "RXD", "V3"],
        "C2671361": ["R", "RE#", "DE", "D", "GND", "A", "B", "VCC"],
        "C1591": ["1", "2"],
    }
    return dict(schema="copperpact.bindings.v1", source="synthetic, not for manufacture", parts={
        code: dict(name="mock-" + code, device=f"{n:032x}", footprint=f"{n+10:032x}", roles=pins)
        for n, (code, pins) in enumerate(roles.items(), 1)})


def simulated_readback():
    # Hand-calculated single-row fixture, independent of the CLI layout output.
    # Empty DRC emulates an editor which did not notice a swapped differential pair.
    obs = dict(reopened=True, pages=1, parts=[], wires=[], drc=[],
               frames=[[35, 755, 985, 160]], notes=[[47, 738, "检修接口"]])
    x0 = {"U47": 150, "C43": 305, "C45": 430, "U67": 590, "C63": 745, "J57": 905}
    for ref, (code, *nets) in oracle()["pins"].items():
        lib = virtual_library()["parts"][code]
        x = x0[ref]
        points = [[x-30, 615+10*i] for i in range(len(nets))]
        obs["parts"].append(dict(ref=ref, code=code, at=[x,660], rotation=0, roles=lib["roles"],
                                 pins=nets, nc=[n is None for n in nets], points=points, uid="u"+ref,
                                 primitive="p"+ref, footprint=lib["footprint"], local_footprint="f"+ref,
                                 pads=[str(i+1) for i in range(len(nets))]))
        for i, (net, (u,v)) in enumerate(zip(nets, points)):
            if net is not None:
                obs["wires"].append(dict(id=f"{ref}-{i}", net=net, line=[u,v,u-20,v]))
    return obs


class CrossProjectCLI(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        target = self.root / "copperpact"
        target.mkdir()
        source = Path(__file__).resolve().parents[1] / "copperpact"
        for module in source.glob("*.py"):
            shutil.copyfile(module, target / module.name)

    def cli(self, code, *args):
        # No inherited Python search path, user packages or model credentials.
        env = {k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR", "TEMP", "TMP") if k in os.environ}
        result = subprocess.run([sys.executable, "-B", "-E", "-S", "-X", "utf8",
                                 "-m", "copperpact", *args, "--json"],
                                env=env, cwd=self.root, capture_output=True, encoding="utf8", timeout=20)
        self.assertEqual(result.returncode, code, result.stderr or result.stdout[:500])
        if code == 2:
            self.assertFalse(result.stdout)
            self.assertIn("输入无效", result.stderr)
            return result.stderr
        report = json.loads(result.stdout)
        self.assertIs(report["release_allowed"], False)
        return report

    def put(self, name, content):
        (self.root / name).write_text(json.dumps(content, ensure_ascii=False), encoding="utf8")
        return name

    def plan(self, data, code=5):
        return self.cli(code, "plan", self.put("input.json", data))

    def test_rename_and_change_rate_then_reprice_without_changing_the_netlist(self):
        low = self.plan(request(speed=500000))
        fast = self.plan(request())
        alternate = self.plan(request(name="温室雾化计时器"))
        self.assertEqual(low["selected"], {"bridge": "C99652", "line": "C2671345"})
        self.assertEqual(fast["selected"], {"bridge": "C99652", "line": "C2671361"})
        self.assertEqual(fast["rail"]["margin_ma"], 8)
        for key in ("modules", "selected", "rules", "dependencies", "gaps", "parameters"):
            self.assertEqual(fast[key], alternate[key])
        for key in ("devices", "nets", "nc", "resources", "ports"):
            self.assertEqual(fast["circuit"][key], alternate["circuit"][key])
        self.assertNotEqual(fast["revision"], alternate["revision"])
        delta = self.cli(5, "compare", self.put("slow.json", low), self.put("fast.json", fast))
        self.assertEqual(delta["changed"], ["line"])
        self.assertEqual(delta["nets"], {})
        self.assertEqual(delta["parameters"]["rate_bps"], [500000, 500001])
        priced = request(speed=500000)
        priced["parameters"].update(prefer="cost", quotes={
            k: dict(currency="CNY", unit_fen=v, quantity=q, date="2026-10-07", source="synthetic")
            for k,v,q in (("C2671345",91,1), ("C2671361",73,1), ("C99652",137,1), ("C1591",4,3))})
        cheap = self.plan(priced)
        self.assertEqual(cheap["selected"], fast["selected"])
        self.assertEqual(cheap["cost"]["total_fen"], 222)
        priced["parameters"]["quotes"]["C2671361"]["quantity"] = 2
        blocked = self.plan(priced, 6)
        self.assertIn("line.incomparable_prices", blocked["gaps"])
        self.assertIsNone(blocked["circuit"])

    def test_different_source_resources_and_cross_project_boundaries(self):
        external = request(project="tau29", name="隔壁工位")
        external["request"]["turns"] = ["UART 到 RS485，外部供电，硬件方向，无隔离，两线半双工，外部终端，1.625 Mbps"]
        pins = {"tx": "IO-36", "rx": "IO-17", "enable": "IO-41"}
        external["parameters"].update(mv=3450, logic_mv=3450, allocations_ma={"line": 31}, resources=pins)
        local = self.plan(external)
        self.assertEqual(local["modules"], ["line"])
        self.assertEqual(local["rail"]["margin_ma"], 16)
        ir = local["circuit"]
        self.assertEqual(ir["resources"], pins)
        self.assertEqual(set(ir["devices"]), {"line", "line.bypass"})
        self.assertCountEqual(ir["nets"]["uart.enable"], ["in.enable", "line.2", "line.3"])
        self.assertCountEqual(ir["nets"]["power"], ["external.vcc", "line.8", "line.bypass.1"])
        self.assertEqual(ir["devices"]["line"]["pins"]["1"]["direction"], "out")
        self.assertEqual(ir["devices"]["line"]["pins"]["4"]["direction"], "in")
        usb = self.plan(request())
        self.assertEqual(usb["modules"], ["bridge","line"])
        self.assertEqual(usb["circuit"]["resources"], {})
        self.assertEqual(usb["dependencies"], [dict(producer="bridge", consumer="line", port="uart")])
        self.assertIn("项目不一致", self.cli(2, "compare", self.put("a.json", local), self.put("b.json", usb)))
        self.assertEqual(self.plan(external), local)
        pins["rx"] = "io-36"
        duplicate = self.plan(external, 1)
        self.assertIn("exclusive_pins", duplicate["gaps"])
        self.assertIsNone(duplicate["circuit"])

    def test_exposing_uart_removes_the_line_stage_and_rebinds_external_ports(self):
        full = self.plan(request())
        adapter = request()
        adapter["request"]["turns"] = ["USB 到 UART，USB供电，自动收发，非隔离，500001 bps。"]
        adapter["parameters"]["allocations_ma"] = {"bridge": 16}
        direct = self.plan(adapter)
        self.assertEqual(direct["modules"], ["bridge"])
        self.assertEqual(direct["dependencies"], [])
        self.assertEqual(direct["rail"]["margin_ma"], 31)
        self.assertCountEqual(direct["circuit"]["nets"]["uart.enable"], ["bridge.6", "out.enable"])
        self.assertCountEqual(direct["circuit"]["nets"]["uart.rx"], ["bridge.9", "out.rx"])
        self.assertCountEqual(direct["circuit"]["nets"]["uart.tx"], ["bridge.8", "out.tx"])
        self.assertCountEqual(direct["circuit"]["nc"], ["bridge.4", "bridge.5"])
        delta = self.cli(5, "compare", self.put("full.json", full), self.put("direct.json", direct))
        self.assertEqual(delta["removed"], ["line", "line.bypass"])
        self.assertEqual(delta["added"], [])
        self.assertEqual(delta["nets"]["uart.enable"],
                         {"missing": ["line.2", "line.3"], "extra": ["out.enable"]})
        self.assertCountEqual(delta["retained"], ["bridge.v3", "usb.dp", "usb.dm"])

    def test_only_the_same_project_and_revision_can_answer_an_open_question(self):
        text = "UART 转 RS485，外部供电，非隔离，两线半双工，外部终端，1.625 Mbps。"
        first = self.cli(3, "wish", text, "--project", "bay17", "--name", "接线架")
        self.assertTrue(any("方向" in question for question in first["questions"]))
        record = self.put("open.json", first)
        reply = ["wish", "--resume", record, "--reply", "硬件方向。"]
        version = first["revision"]
        after = self.cli(6, *reply, "--project", "bay17", "--revision", version)
        self.assertEqual(after["turns"], [text, "硬件方向。"])
        self.assertEqual(after["questions"], [])
        for project, revision in (("bay18", version), ("bay17", after["revision"])):
            with self.subTest(project=project):
                message = self.cli(2, *reply, "--project", project, "--revision", revision)
                self.assertIn("项目或需求版本已变化", message)
        self.assertEqual(self.cli(3, "wish", "--replay", record), first)

    def test_missing_or_impossible_requirements_stop_before_drawing(self):
        for old, new, status, gap in (
                ("非隔离", "必须隔离", 6, "isolated_power"),
                ("500001", "2000001", 6, "bridge.no_candidate"),
                ("RS-485", "CAN", 6, "conversion"),
                ("自动方向，", "", 3, "方向")):
            with self.subTest(change=new):
                data = request()
                turns = data["request"]["turns"]
                turns[0] = turns[0].replace(old, new)
                report = self.plan(data, status)
                self.assertIsNone(report["circuit"])
                self.assertIn(gap, " ".join(report["gaps"] + report["questions"]))
        data = request()
        data["parameters"]["available_ma"] = 38
        over = self.plan(data, 1)
        self.assertEqual(over["rail"]["margin_ma"], -1)
        self.assertIn("current_budget", over["gaps"])
        self.assertIsNone(over["circuit"])

    def test_combined_connector_draw_preview_and_offline_readback(self):
        cmd = ("draw", self.put("dock.json", dock()), "--expected", self.put("oracle.json", oracle()),
               "--library", self.put("library.json", virtual_library()))
        preview = self.cli(5, *cmd)
        self.assertEqual(preview["mode"], "preview")
        parts = {p["ref"]: [p["code"], *p["pins"]] for p in preview["changes"].values()}
        self.assertEqual(parts, oracle()["pins"])
        observed = simulated_readback()
        replay = self.cli(5, *cmd, "--observed", self.put("readback.json", observed))
        self.assertEqual(replay["mode"], "offline")
        self.assertTrue(replay["consistent"])
        # Preserve fixture connectivity while reversing both differential contacts.
        bad = deepcopy(observed)
        jack = next(p for p in bad["parts"] if p["ref"] == "J57")
        jack["pins"][0], jack["pins"][3] = jack["pins"][3], jack["pins"][0]
        for w in bad["wires"]:
            if w["id"] in ("J57-0", "J57-3"):
                w["net"] = "RS485.A" if w["id"] == "J57-0" else "RS485.B"
        refusal = self.cli(1, *cmd, "--observed", self.put("swapped.json", bad))
        self.assertFalse(refusal["consistent"])
        self.assertEqual(refusal["checks"]["drc"], [])
        self.assertEqual(len(refusal["checks"]["readback_reference"]), 2)

    def test_explicit_legacy_import_and_untrusted_records(self):
        legacy = dict(schema="copperpact.requirements.v1", turns=request()["request"]["turns"],
                      proposal=dict(mode="continuous", must=[], preferences=[], questions=[], points=[]))
        name = self.put("archive.json", legacy)
        source = (self.root / name).read_bytes()
        self.cli(2, "wish", "--replay", name)
        imported = self.cli(6, "wish", "--import-v1", name, "--project", "delta37")
        self.assertEqual(imported["origin"]["sha256"], hashlib.sha256(source).hexdigest())
        self.assertEqual(imported["origin"]["parser"], "v1")
        self.assertEqual((self.root / name).read_bytes(), source)
        data = request()
        data["request"] = imported
        verified = self.plan(data)
        self.assertEqual(self.cli(5, "preview", self.put("report.json", verified)), verified)
        forged = dict(verified, release_allowed=True)
        self.assertIn("复算不一致", self.cli(2, "preview", self.put("forged.json", forged)))
        for schema in (None, "copperpact.requirements.v77"):
            item = dict(legacy)
            if schema is None:
                del item["schema"]
            else:
                item["schema"] = schema
            self.cli(2, "wish", "--import-v1", self.put("unknown.json", item))
        payload = request()["request"]
        payload["proposal"] = dict(facts=[], questions=[], command="change-project")
        self.cli(2, "wish", "--replay", self.put("untrusted.json", payload))
