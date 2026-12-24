"""Synthetic closed sheet through native preflight, without launching an editor."""

from contextlib import chdir
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from copperpact.board_flow import execute
from copperpact.workspace import fingerprint
from tests.test_board_chain import profile, save, sheet
from tests.test_board_native import record


def closed_sheet():
    job, obs, records = sheet()
    for geometry in obs["parts"][1]["geometry"]:
        geometry[1] = "ELLIPSE"
    for kind, pad in records:
        if kind == "PAD" and pad["hole"]:
            pad["defaultPad"]["padType"] = "ELLIPSE"
            pad.update(locked=False, groupId=0, netName="", specialPad=[], relativeAngle=0,
                       topSolderExpansion=None, bottomSolderExpansion=None,
                       topPasteExpansion=None, bottomPasteExpansion=None)
    root = save(Path("runs/drawing-posts"), job, obs, records)
    circuit = root / "Circuit"
    index = dict(boards={"unit": {}}, schematics={"sheet-set": {}}, sheets={"sheet": {}},
                 pcbs={"layout": {"board": "unit"}})
    (circuit / "Circuit.eprj3").write_text(json.dumps(dict(profile=index)), encoding="utf8")
    empty = record("DOCHEAD", None, dict(docType="PCB", uuid="layout"))
    empty += record("META", "info", dict(board="unit"))
    (circuit / "layout.epcb2").write_text(empty, encoding="utf8")
    report = root / "report.json"
    evidence = json.loads(report.read_text("utf8"))
    evidence["project_sha256"] = fingerprint(root)
    report.write_text(json.dumps(evidence), encoding="utf8")
    return root


class ThroughHolePreview(unittest.TestCase):
    def setUp(self):
        self.enterContext(chdir(self.enterContext(TemporaryDirectory())))
        self.enterContext(patch("subprocess.Popen", side_effect=AssertionError("host")))
        self.enterContext(patch("copperpact.board_native.apply", side_effect=AssertionError("write")))
        self.folder = closed_sheet()
        self.sha = fingerprint(self.folder)
        self.original = dict(profile(), placement={"J7": dict(fixed=[4500, 7500]),
                                                    "J9": dict(fixed=[21500, 7500])},
                             silk=dict(width=150, gap=150, mask=40))
        pair = dict(ref="J9", footprint="d"*32, pins=["1", "2"], pitch=2540,
                    old_drill=762, old_land=1524, drill=900, land=1900,
                    lead=[400, 400], drawing="synthetic drawing rev B")
        self.revised = dict(deepcopy(self.original), pth=dict(
            project_sha256=self.sha, process="jlc-green-1oz", groups=[pair],
            tolerance=dict(minus=85, plus=135, position=80, loss=35, minimum=260)))

    def tearDown(self):
        self.assertEqual(fingerprint(self.folder), self.sha)
        self.assertEqual(list(Path("runs").iterdir()), [self.folder])

    def test_unmodified_silk_preview(self):
        result = execute(self.folder, self.original, native=True)
        self.assertNotIn("pth", result["footprint_silk"])
        self.assertEqual([(p["pin"], p["at"], p["drill"], p["size"])
                          for p in result["board"]["pads"] if p["ref"] == "J9"],
                         [("1", [20230, 7500], 762, [1524, 1524]),
                          ("2", [22770, 7500], 762, [1524, 1524])])

    def test_revision_replans_from_the_original(self):
        original = execute(self.folder, self.original, native=True)
        request = deepcopy(self.revised)
        result = execute(self.folder, request, native=True)
        self.assertEqual(request, self.revised)
        self.assertEqual(result["mode"], "preview")
        self.assertIs(result["release_allowed"], False)
        self.assertEqual(result["source"], original["source"])
        self.assertNotEqual(result["board_sha256"], original["board_sha256"])
        self.assertTrue(result["cam_check"]["consistent"])
        self.assertEqual(result["cam_check"]["board_sha256"], result["board_sha256"])
        expected = deepcopy(original["board"]["pads"])
        for pad in expected:
            if pad["ref"] == "J9":
                pad.update(drill=900, size=[1900, 1900])
        self.assertEqual(result["board"]["pads"], expected)
        ink = result["footprint_silk"]
        raw = (self.folder / "Circuit" / "P1.esch2").read_bytes()
        self.assertEqual(ink["pth"]["before_sha256"], sha256(raw).hexdigest())
        self.assertEqual(ink["pth"]["after_sha256"], ink["before_sha256"])
        self.assertNotEqual(ink["project_sha256"], self.sha)
        changes = ink["pth"]["changes"]
        # 1,035 maximum hole, radial offset ceil(sqrt(2)*80) = 114.
        self.assertEqual(sorted((p["ref"], p["pin"], p["mask"], p["lower"], p["upper"],
                                 p["offset"], p["remaining"]) for p in changes),
                         [("J9", pin, 1980, 815, 1035, 114, 283) for pin in ("1", "2")])

    def test_revision_needs_native_silk_and_exact_source(self):
        with self.assertRaises(ValueError):
            execute(self.folder, self.revised, native=False)
        without_silk = deepcopy(self.revised)
        del without_silk["silk"]
        with self.assertRaises(ValueError):
            execute(self.folder, without_silk, native=True)
        for change in (dict(old_land=1523), dict(old_drill=763), dict(pitch=2541),
                       dict(footprint="f"*32), dict(land=1600)):
            request = deepcopy(self.revised)
            request["pth"]["groups"][0].update(change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                execute(self.folder, request, native=True)

    def test_stale_confirmation_stops_before_creating_any_copy(self):
        original = execute(self.folder, self.original, native=True)
        with self.assertRaisesRegex(ValueError, "确认已过期"):
            execute(self.folder, self.revised, original["approval"], native=True)
        result = execute(self.folder, self.revised, native=True)
        # This changes neither the copper nor the hole. Approval must still expire.
        self.revised["pth"]["tolerance"]["loss"] += 1
        with self.assertRaisesRegex(ValueError, "确认已过期"):
            execute(self.folder, self.revised, result["approval"], native=True)
