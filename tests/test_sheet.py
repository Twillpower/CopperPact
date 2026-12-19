from copy import deepcopy
import unittest

from copperpact.sheet import prepare, design_check, leads, verify


def fixture():
    design = dict(schema="copperpact.sheet.v1", name="任意", project_id="alpha", source="manual",
                  parts={"first": ["J7", 115, 180, "C1"], "other": ["J9", 240, 180, "C1"]},
                  nets={"a": ["first.1", "other.2"], "b": ["first.2", "other.1"]}, nc=[])
    library = dict(schema="copperpact.bindings.v1", source="mock",
                   parts={"C1": dict(name="pair", device="a"*32, footprint="b"*32, roles=["1", "2"])})
    oracle = dict(schema="copperpact.expected.v1", project_id="alpha", source="hand",
                  pins={"J7": ["C1", "A", "B"], "J9": ["C1", "B", "A"]})
    return design, oracle, library


def readback():
    def row(ref, x, pins):
        return dict(ref=ref, at=[x, 660], rotation=0, primitive="p"+ref, uid="u"+ref, code="C1",
                    roles=["1", "2"], pins=pins, points=[[x,650],[x,670]], nc=[False, False], footprint="b"*32,
                    pads=["1", "2"], local_footprint="local")
    wires = [dict(id=str(i), net=net, line=[x,y,x+15,y])
             for i,(net,x,y) in enumerate([("A",115,650),("B",115,670),("B",240,650),("A",240,670)])]
    return dict(pages=1, reopened=True, drc=[], wires=wires,
                frames=[[35,755,290,160]], notes=[[47,738,'功能组 1']],
                parts=[row("J7", 115, ["A", "B"]), row("J9", 240, ["B", "A"])])


class SheetTests(unittest.TestCase):
    def test_minimal(self):
        job = prepare(*fixture())
        self.assertFalse(design_check(job))
        report = verify(job, readback())
        self.assertTrue(report["consistent"])
        self.assertFalse(report["release_allowed"])

    def test_faults(self):
        job, observed = prepare(*fixture()), readback()
        observed["parts"][1]["pins"].reverse()
        observed["wires"][2]["net"], observed["wires"][3]["net"] = "A", "B"
        report = verify(job, observed)
        diff = dict(ref="J9", pin=1, expected="B", actual="A")
        self.assertIn(diff, report["checks"]["drawing"])
        self.assertFalse(report["checks"]["design_reference"])
        job["parts"]["other"]["pins"].reverse()
        report = verify(job, observed)
        self.assertFalse(report["consistent"])
        self.assertEqual(report["checks"]["drawing"], [])
        self.assertIn(diff, report["checks"]["readback_reference"])
        self.assertIn(diff, report["checks"]["design_reference"])

    def test_wire_name_and_power_flag(self):
        job, obs = prepare(*fixture()), readback()
        wire = obs["wires"][0]
        del wire["net"]
        with self.assertRaisesRegex(ValueError, "缺少引线网络"):
            leads(obs)
        for name in (None, False, "", "B"):
            wire["net"] = name
            with self.subTest(name=name), self.assertRaises(ValueError):
                verify(job, obs)
        wire["net"] = ""
        job["page"]["rails"]["A"] = "Power"
        self.assertTrue(verify(job, obs)["consistent"])
        self.assertEqual(leads(obs)["0"], "J7")

    def test_shared_wire_reordered_segments(self):
        job, obs = prepare(*fixture()), readback()
        obs["wires"].pop()  # Replace the two A stubs with a single path.
        wire = obs["wires"][0]
        wire["line"] = [175,670,175,650, 240,670,175,670, 115,650,175,650]
        self.assertTrue(verify(job, obs)["consistent"])
        self.assertIsNone(leads(obs)["0"])
        wire["net"] = ""
        job["page"]["rails"]["A"] = "AnalogGround"
        with self.assertRaisesRegex(ValueError, "网名缺失"):
            verify(job, obs)
        wire["net"] = "A"
        obs["parts"][1]["points"][1] = [115,650]
        with self.assertRaisesRegex(ValueError, "同一引线端点"):
            verify(job, obs)

    def test_broken_paths(self):
        job, obs = prepare(*fixture()), readback()
        for line in ([115,650,115,650], [115,650,120,655], [115,650,float("inf"),650],
                     [115,650,130,650, 135,650,135,655],
                     [115,650,130,650, 130,650,125,650],
                     [115,650,130,650, 180,640,180,645, 180,645,180,640]):
            obs["wires"][0]["line"] = line
            with self.subTest(line=line), self.assertRaises(ValueError):
                verify(job, obs)

    def test_incomplete(self):
        job = prepare(*fixture())
        for change in (dict(pages=0), dict(drc=None), dict(reopened=False)):
            with self.assertRaises(ValueError):
                verify(job, dict(readback(), **change))
        for change in (dict(footprint="c"*32), dict(pads=["2","1"]), dict(uid="uJ7"),
                       dict(nc=[False,True]), dict(at=[100,100]), dict(code="C2")):
            observed = readback()
            observed["parts"][1].update(change)
            self.assertFalse(verify(job, observed)["consistent"])
        self.assertFalse(verify(job, dict(readback(), drc=["warning"]))["consistent"])

    def test_incomplete_input(self):
        design, oracle, library = fixture()
        for change in (dict(nc=["first.1"]), dict(nets={"a": ["first.1","other.2"]}),
                       dict(project_id="other"), dict(schema="bogus"), dict(command="ignored")):
            with self.assertRaises(ValueError):
                prepare(dict(design, **change), oracle, library)
        for value in ("J7", "J9;return", None):
            broken = deepcopy(design)
            broken["parts"]["other"][0] = value
            with self.assertRaises(ValueError):
                prepare(broken, oracle, library)
