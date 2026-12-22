"""Hand-derived vertices in the component frame and after reflection/rotation."""
from copy import deepcopy
from unittest import TestCase

from copperpact import board_native, board_plan
from copperpact.board_cam import export_cam, verify_cam
from tests.test_board_plan import design


def shape():
    spec = design("CLOCK", "edge-A", "edge-B")
    left = spec["parts"][0]
    left["box"] = [-480, -470, 840, 330]
    left["pads"][0].update(shape="polygon", size=[1100, 620], at=[-100, -30],
        polygon=[[-300,-400],[800,-400],[800,90],[170,90],[170,220],[-300,220],[-300,-400]])
    return spec


class PolygonPlan(TestCase):
    def test_reflection_and_offcenter_anchor(self):
        spec = shape()
        spec["parts"][0].update(side="Bottom", rotation=90)
        original = deepcopy(spec)
        board = board_plan.plan(spec)
        first = board["pads"][0]
        self.assertEqual(first["at"], [1430,4100])
        self.assertEqual(first["size"], [620,1100])
        self.assertEqual(first["polygon"], [[1800,4300],[1800,3200],[1310,3200],
                         [1310,3830],[1180,3830],[1180,4300],[1800,4300]])
        self.assertEqual(spec, original)
        self.assertTrue(board_plan.verify(spec, board))
        cam = export_cam(board)
        self.assertIn(b"G36*", cam["bottom.gbp"])
        verify_cam(board, cam)
        first["polygon"][3][1] += 1
        with self.assertRaises(ValueError):
            board_plan.verify(spec, board)

    def test_do_not_turn_concavity_into_a_rectangle(self):
        spec = shape()
        board = board_plan.plan(spec)
        self.assertEqual(board["pads"][0]["at"], [1300, 3970])
        with self.assertRaisesRegex(OSError, "仅支持离线"):
            board_native.preflight(None, None, board)
        for key, value in (("at", [280,180]), ("drill", 120), ("shape", "rect")):
            changed = deepcopy(spec)
            changed["parts"][0]["pads"][0][key] = value
            with self.assertRaises(ValueError):
                board_plan.plan(changed)
        spec["parts"][0]["box"][2] = 780
        with self.assertRaisesRegex(ValueError, "外廓"):
            board_plan.plan(spec)
