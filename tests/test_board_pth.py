"""Negative and round-trip checks against independent synthetic drawing data."""
from contextlib import chdir
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from copperpact import board_pth, board_native
from copperpact.board_flow import _prepare
from copperpact.library import EdaError
from copperpact.revision import snapshot
from tests.test_board_chain import profile
from tests.test_board_pth_chain import closed_sheet


class HoleBudget(unittest.TestCase):
    def setUp(self):
        self.enterContext(chdir(self.enterContext(TemporaryDirectory())))
        self.enterContext(patch("subprocess.Popen", side_effect=AssertionError("host")))
        self.root = closed_sheet()
        _, obs, _, self.sha = snapshot(self.root)
        self.rows = obs["parts"]
        self.raw = (self.root/"Circuit"/"P1.esch2").read_bytes()
        self.request = dict(project_sha256=self.sha, process="jlc-green-1oz",
                            tolerance=dict(minus=90, plus=140, position=90, loss=40, minimum=260),
                            groups=[dict(ref="J9", pins=["1","2"], pitch=2540, footprint="d"*32,
                                         old_drill=762, old_land=1524, drill=920, land=1916,
                                         drawing="Independent drawing, revision D", lead=[480, 360])])

    def derive(self, *, raw=None, rows=None, **changes):
        return board_pth.derive(raw or self.raw, rows or self.rows, dict(self.request, **changes),
                                self.sha, profile()["rules"])

    def test_boundary_and_input_immutability(self):
        old = deepcopy(self.rows)
        data, rows, plan = self.derive()
        self.assertNotEqual(rows, old)
        self.assertEqual(self.rows, old)
        self.assertEqual(sum(a!=b for a,b in zip(data.splitlines(), self.raw.splitlines())), 2)
        for c in plan["changes"]:
            self.assertEqual((c["remaining"], c["offset"], c["nominal_lead_clearance"]), (260, 128, 230))
        self.request["groups"][0]["land"] -= 1
        with self.assertRaisesRegex(ValueError, "孔环不足"):
            self.derive()

    def test_guard_process_and_dimensions(self):
        for change in (dict(minimum=249), dict(position=74), dict(minus=79), dict(plus=129),
                       dict(loss=0), dict(loss=True), dict(minimum=260.0)):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.derive(tolerance=dict(self.request["tolerance"], **change))
        for change in (dict(pins=["1","1"]), dict(lead=[650, 600]), dict(lead=[1, True]),
                       dict(pins=["3", "1"]), dict(drawing=""), dict(extra=1)):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.derive(groups=[dict(self.request["groups"][0], **change)])
        with self.assertRaises(ValueError):
            self.derive(project_sha256="0"*64)

    def test_locked_shared_and_custom_openings(self):
        for before, after in ((b'"locked": false', b'"locked": true'),
                              (b'"topSolderExpansion": null', b'"topSolderExpansion": 1'),
                              (b'"bottomPasteExpansion": null', b'"bottomPasteExpansion": 0'),
                              (b'"groupId": 0', b'"groupId": 1')):
            self.assertIn(before, self.raw)
            with self.subTest(change=after), self.assertRaises(ValueError):
                self.derive(raw=self.raw.replace(before, after, 1))
        with self.assertRaisesRegex(ValueError, "共享"):
            self.derive(rows=[*self.rows, dict(self.rows[1], ref="P7")])

    def test_approved_rederivation_and_mask_tampering(self):
        config = dict(profile(), pth=self.request, silk=dict(width=150, gap=150, mask=40),
                      placement={"J7":dict(fixed=[4500,7500]), "J9":dict(fixed=[21500,7500])})
        _, _, board, _, _, _, result = _prepare(self.root, config, True)
        ink = result["footprint_silk"]
        _, source, files, _, revision = board_native._source(self.root, self.sha, board, pth=self.request)
        derived, current = board_native._derived(files, board, source, config["silk"], ink,
                                                 revision=revision)
        self.assertEqual(ink, current)
        sheet = derived["P1.esch2"]
        board_pth.check_archive(self.request, self.sha, board, ink, sheet)
        with self.assertRaisesRegex(ValueError, "开窗尺寸"):
            board_pth.check_archive(self.request, self.sha, board, ink,
                                    sheet.replace(b'"bottomSolderExpansion": 1.', b'"bottomSolderExpansion": 2.'))
        ink["pth"]["changes"][0]["remaining"] += 1
        with self.assertRaisesRegex(EdaError, "预览已变化"):
            board_native._derived(files, board, source, config["silk"], ink, revision=revision)
