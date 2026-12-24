"""Synthetic square pin one, round pin two and independently named SMD pads."""

from contextlib import chdir
from copy import deepcopy
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from copperpact import board_native, board_pth
from copperpact.board_flow import execute
from copperpact.library import EdaError
from copperpact.revision import snapshot
from copperpact.workspace import fingerprint
from tests.test_board_chain import profile, save
from tests.test_board_pth_chain import closed_sheet


def mixed_sheet(folder, job, obs, records):
    # Set both independent readback geometry and the native records before
    # saving the synthetic fixture and computing its original fingerprint.
    obs["parts"][1]["geometry"][0][1] = "RECT"
    for kind, body in records:
        if kind != "PAD":
            continue
        if body["hole"]:
            if body["num"] == "1":
                body["defaultPad"].update(padType="RECT", radius=0)
            body.update(topSolderExpansion=2, bottomSolderExpansion=2,
                        topPasteExpansion=0, bottomPasteExpansion=0)
        else:
            body.update(locked=False, groupId=0, netName="", specialPad=[], relativeAngle=0,
                        topSolderExpansion=None, bottomSolderExpansion=None,
                        topPasteExpansion=None, bottomPasteExpansion=None)
    return save(folder, job, obs, records)


def pads(raw):
    return {(uid, body["num"]): body for (_, uid), kind, _, body in board_native._records(raw)
            if kind == "PAD"}


class MixedPads(unittest.TestCase):
    def setUp(self):
        self.enterContext(chdir(self.enterContext(TemporaryDirectory())))
        self.enterContext(patch("subprocess.Popen", side_effect=AssertionError("host")))
        self.enterContext(patch("copperpact.board_native.apply", side_effect=AssertionError("write")))
        with patch("tests.test_board_pth_chain.save", new=mixed_sheet):
            self.root = closed_sheet()
        _, obs, _, self.sha = snapshot(self.root)
        self.rows = obs["parts"]
        self.raw = (self.root / "Circuit" / "P1.esch2").read_bytes()
        self.source = dict(square_pins=["1"], solder_nm=50800, paste_nm=0,
                           max_lead=[450, 450], span_tolerance=100)
        self.group = dict(ref="J9", footprint="d"*32, pins=["1", "2"], pitch=2540,
                          old_drill=762, old_land=1524, drill=900, land=1900,
                          lead=[400, 400], drawing="synthetic drawing rev C", source=self.source)
        self.mask = dict(ref="J7", footprint="b"*32, pins=["1", "2"])
        self.request = dict(project_sha256=self.sha, process="jlc-green-1oz",
                            tolerance=dict(minus=85, plus=135, position=80, loss=35, minimum=260),
                            groups=[self.group], masks=[self.mask])
        self.config = dict(profile(), pth=self.request, silk=dict(width=150, gap=150, mask=40),
                           placement={"J7": dict(fixed=[4500, 7500]), "J9": dict(fixed=[21500, 7500])})

    def tearDown(self):
        self.assertEqual(fingerprint(self.root), self.sha)

    def derive(self, *, rows=None, raw=None, **changes):
        return board_pth.derive(raw or self.raw, rows or self.rows, dict(self.request, **changes),
                                self.sha, self.config["rules"])

    def test_exact_footprint_changes_and_unselected_pad(self):
        raw, rows, plan = self.derive(masks=[dict(self.mask, pins=["2"])])
        before, after = pads(self.raw), pads(raw)
        self.assertEqual(before.keys(), after.keys())
        self.assertEqual(after["local", "1"], before["local", "1"])
        self.assertEqual(rows[0], self.rows[0])
        self.assertEqual(plan["masks"], [dict(ref="J7", pin="2", expansion=40)])
        self.assertEqual(after["local", "2"], dict(before["local", "2"], topSolderExpansion=1.574803))
        self.assertEqual([(c["pin"], c["shape"]) for c in plan["changes"]],
                         [("1", "rect"), ("2", "circle")])
        for pin, shape in (("1", "RECT"), ("2", "ELLIPSE")):
            original = before["plated", pin]
            self.assertEqual(original["defaultPad"]["padType"], shape)
            expected = deepcopy(original)
            expected["defaultPad"].update(width=74.80315, height=74.80315)
            expected["hole"].update(width=35.433071, height=35.433071)
            expected.update(topSolderExpansion=1.574803, bottomSolderExpansion=1.574803)
            self.assertEqual(after["plated", pin], expected)

    def test_explicit_round_pair_and_different_factory_expansion(self):
        raw = self.raw.replace(b'"padType": "RECT", "width": 60, "height": 60, "radius": 0',
                               b'"padType": "ELLIPSE", "width": 60, "height": 60')
        raw = raw.replace(b'SolderExpansion": 2', b'SolderExpansion": 1.5')
        rows = deepcopy(self.rows)
        rows[1]["geometry"][0][1] = "ELLIPSE"
        self.source.update(square_pins=[], solder_nm=38100)
        revised, _, plan = self.derive(rows=rows, raw=raw)
        self.assertEqual([c["shape"] for c in plan["changes"]], ["circle", "circle"])
        self.assertEqual(pads(revised)["plated", "1"]["defaultPad"]["padType"], "ELLIPSE")

    def test_square_and_factory_defaults_must_match(self):
        for changes in (dict(square_pins=[]), dict(square_pins=["2"]), dict(square_pins=["1", "1"]),
                        dict(square_pins=["3"]), dict(solder_nm=50799), dict(paste_nm=1),
                        dict(paste_nm=False), dict(extra=True)):
            with self.subTest(change=changes), self.assertRaises(ValueError):
                self.derive(groups=[dict(self.group, source=dict(self.source, **changes))])
        for old, new in ((b'"radius": 0', b'"radius": 1'),
                         (b'"radius": 0', b'"radius": false'),
                         (b'"radius": 0', b'"radius": null'),
                         (b'"bottomSolderExpansion": 2', b'"bottomSolderExpansion": 1'),
                         (b'"topPasteExpansion": 0', b'"topPasteExpansion": null')):
            self.assertIn(old, self.raw)
            with self.subTest(change=new), self.assertRaises(ValueError):
                self.derive(raw=self.raw.replace(old, new, 1))

    def test_lead_and_span_strict_limit(self):
        # 420 x 560 has a 700 um diagonal. At 115 um span error the
        # minimum 815 um hole would leave no assembly clearance.
        self.source.update(max_lead=[420, 560], span_tolerance=114)
        _, _, plan = self.derive()
        self.assertEqual([c["span_clearance"] for c in plan["changes"]], [1, 1])
        for changes in (dict(span_tolerance=115), dict(span_tolerance=-1),
                        dict(max_lead=[600, 600]), dict(max_lead=[390, 420]),
                        dict(max_lead=[410]), dict(max_lead=[420, True])):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.derive(groups=[dict(self.group, source=dict(self.source, **changes))])

    def test_mask_identity_ownership_and_locking(self):
        for targets in ([dict(self.mask, pins=["1", "1"])], [self.mask, self.mask],
                        [dict(self.mask, ref="J9", footprint="d"*32)],
                        [dict(self.mask, footprint="a"*32)], [dict(self.mask, expansion=12)]):
            with self.subTest(targets=targets), self.assertRaises(ValueError):
                self.derive(masks=targets)
        with self.assertRaises(ValueError):
            self.derive(rows=[*self.rows, dict(self.rows[0], ref="P43")])
        for old, new in ((b'"locked": false', b'"locked": true'),
                         (b'"topSolderExpansion": null', b'"topSolderExpansion": 0'),
                         (b'"bottomSolderExpansion": null', b'"bottomSolderExpansion": 1'),
                         (b'"topPasteExpansion": null', b'"topPasteExpansion": 0'),
                         (b'"bottomPasteExpansion": null', b'"bottomPasteExpansion": 0')):
            self.assertIn(old, self.raw)
            with self.subTest(change=new), self.assertRaises(ValueError):
                self.derive(raw=self.raw.replace(old, new, 1))

    def test_native_preview_rederivation_and_archive(self):
        result = execute(self.root, self.config, native=True)
        self.assertEqual(result["mode"], "preview")
        self.assertTrue(result["cam_check"]["consistent"])
        board, ink = result["board"], result["footprint_silk"]
        self.assertEqual([(p["shape"], p["size"], p["drill"]) for p in board["pads"]
                          if p["ref"] == "J9"], [("rect", [1900]*2, 900), ("circle", [1900]*2, 900)])
        _, source, files, _, revision = board_native._source(self.root, self.sha, board, pth=self.request)
        derived, current = board_native._derived(files, board, source, self.config["silk"], ink,
                                                 revision=revision)
        self.assertEqual(current, ink)
        sheet = derived["P1.esch2"]
        board_pth.check_archive(self.request, self.sha, board, ink, sheet)
        for old, new in ((b'"topSolderExpansion": 1.', b'"topSolderExpansion": 2.'),
                         (b'"bottomPasteExpansion": null', b'"bottomPasteExpansion": 0'),
                         (b'"topPasteExpansion": 0', b'"topPasteExpansion": 1'),
                         (b'"bottomPasteExpansion": 0', b'"bottomPasteExpansion": null'),
                         (b'"radius":0', b'"radius":false'),
                         (b'"radius":0', b'"radius":1')):
            self.assertIn(old, sheet)
            with self.subTest(change=new), self.assertRaises(ValueError):
                board_pth.check_archive(self.request, self.sha, board, ink, sheet.replace(old, new, 1))
        ink["pth"]["masks"][0]["expansion"] += 1
        with self.assertRaisesRegex(EdaError, "预览已变化"):
            board_native._derived(files, board, source, self.config["silk"], ink, revision=revision)
        self.mask["pins"] = ["1"]
        with self.assertRaisesRegex(ValueError, "确认已过期"):
            execute(self.root, self.config, result["approval"], native=True)
