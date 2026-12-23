"""Independent board lines and hand-authored metric Gerber instructions."""

from copy import deepcopy
from io import BytesIO
import unittest
from zipfile import ZipFile

from copperpact.board_layers import verify_layers
from copperpact.board_process import _measure, profile


def layer(name, lines):
    data = [f"G04 Layer: {name}*", "%FSLAX45Y45*%", "%MOMM*%", "%ADD10C,0.2*%",
            "%ADD11C,0.3*%", "%ADD12C,0.19999*%", "G75*"]
    for tool, x, y, u, v in lines:
        data.extend([f"G54D{tool}*", f"G01X{x}Y{y}D02*", f"G01X{u}Y{v}D01*"])
    return "\n".join([*data, "M02*"]).encode("ascii")


def gerber(top, bottom=(), solder=()):
    out = BytesIO()
    with ZipFile(out, "w") as z:
        z.writestr("out.GTL", layer("TopLayer", top))
        z.writestr("out.GBL", layer("BottomLayer", bottom))
        z.writestr("out.GTS", layer("TopSolderMaskLayer", solder))
    return out.getvalue()


def board(*lines):
    return dict(unit="um", board=[0, 0, 9000, 8000], rules={"mask": 51},
                pads=[], vias=[], lines=list(lines))


# The branch stays independent even if the trunk has a joint in its middle.
TRUNK = ["link", 1, 200, 1000, 2500, 5000, 2500]
LEFT = (10, 100000, 250000, 300000, 250000)
RIGHT = (10, 500000, 250000, 300000, 250000)


class SplitCopper(unittest.TestCase):
    def test_branch_top_and_bottom_with_different_networks(self):
        plan = board(TRUNK, ["link", 1, 300, 3000, 2500, 3000, 5400],
                     ["other", 2, 200, 5000, 2500, 2750, 2500],
                     ["other", 2, 200, 1000, 2500, 2750, 2500])
        branch = (11, 300000, 540000, 300000, 250000)
        bottom = [(10, 500000, 250000, 100000, 250000)]
        raw = gerber([RIGHT, branch, LEFT], bottom)
        copy = deepcopy(plan)
        result = verify_layers(plan, raw)
        self.assertEqual(result["layers"]["GTL"]["tracks"], 3)
        self.assertEqual(result["layers"]["GBL"]["tracks"], 1)
        self.assertEqual(plan, copy)
        self.assertFalse(result["release_allowed"])
        measures, _, _ = _measure(plan, raw, profile("jlc-green-1oz"))
        self.assertNotIn("clearance", measures)
        with self.assertRaises(ValueError):
            verify_layers(plan, gerber([RIGHT, LEFT], bottom))
        with self.assertRaises(ValueError):
            verify_layers(plan, gerber([RIGHT, LEFT], bottom+[branch]))

    def test_different_split_points_vertical_and_diagonal(self):
        plan = board(["left", 1, 200, 3100, 5100, 2100, 4100],
                     ["left", 1, 200, 2100, 4100, 1000, 3000],
                     ["bus", 1, 300, 6100, 6100, 7100, 5100],
                     ["right", 1, 200, 7500, 6500, 7500, 2500])
        raw = gerber([(10, 310000, 510000, 150025, 350025),
                      (10, 100000, 300000, 150025, 350025),
                      (11, 660000, 560000, 610000, 610000),
                      (11, 660000, 560000, 710000, 510000),
                      (10, 750000, 250000, 750000, 520000),
                      (10, 750000, 650000, 750000, 520000)])
        self.assertEqual(verify_layers(plan, raw)["layers"]["GTL"]["tracks"], 6)

    def test_measured_original_points_and_width_after_repartition(self):
        plan = board(TRUNK, ["return", 1, 200, 4000, 2850, 5000, 2850],
                     ["return", 1, 200, 4000, 2850, 3000, 2850])
        raw = gerber([RIGHT, LEFT, (12, 300000, 284976, 500000, 284976)])
        verify_layers(plan, raw)
        measures, _, _ = _measure(plan, raw, profile("jlc-green-1oz"))
        self.assertAlmostEqual(measures["line_error"][0], .01)
        self.assertAlmostEqual(measures["clearance"][0], 149.765)
        self.assertIn("GTL return #2", measures["clearance"][1])
        self.assertIn("GTL link #0", measures["clearance"][1])

    def test_collinear_disjoint_networks(self):
        plan = board(TRUNK, ["third", 1, 200, 5500, 2500, 7500, 2500])
        raw = gerber([RIGHT, (10, 750000, 250000, 550000, 250000), LEFT])
        verify_layers(plan, raw)
        self.assertAlmostEqual(_measure(plan, raw, profile("jlc-green-1oz"))[0]["clearance"][0], 300)
        with self.assertRaises(ValueError):
            verify_layers(plan, gerber([(10, 100000, 250000, 750000, 250000)]))

    def test_gaps_overlaps_bends_moves_wrong_width_or_layer(self):
        for bad in ([], [LEFT], [LEFT, RIGHT, RIGHT], [LEFT, RIGHT, (10, 100000, 250000, 200000, 250000)],
                    [LEFT, (10, 300001, 250000, 500000, 250000)],
                    [LEFT, (10, 299999, 250000, 500000, 250000)],
                    [LEFT, (10, 300000, 250001, 500000, 250000)],
                    [(10, 100000, 250000, 300000, 250001), (10, 300000, 250001, 500000, 250000)],
                    [LEFT, (11, *RIGHT[1:])], [LEFT, (12, *RIGHT[1:])],
                    [LEFT, (10, 500100, 250000, 300000, 250000)],
                    [LEFT, (10, 300000, 250000, 300001, 250000), RIGHT]):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                verify_layers(board(TRUNK), gerber(bad))
        with self.assertRaises(ValueError):
            verify_layers(board(TRUNK), gerber([], [RIGHT, LEFT]))
        with self.assertRaises(ValueError):
            verify_layers(board(TRUNK), gerber([RIGHT, LEFT], solder=[LEFT]))

    def test_cannot_assign_one_track_across_width_or_net_changes(self):
        first = ["ground", 1, 200, 1000, 2500, 3000, 2500]
        whole = gerber([(10, 100000, 250000, 500000, 250000)])
        for second in (["other", 1, 200, 3000, 2500, 5000, 2500],
                       ["ground", 1, 300, 3000, 2500, 5000, 2500],
                       ["ground", 1, 200, 2999, 2500, 5000, 2500],
                       ["other", 1, 200, 2000, 2500, 5000, 2500],
                       ["ground", 1, 200, 3001, 2500, 5000, 2500]):
            plan = board(first, second)
            with self.subTest(second=second), self.assertRaises(ValueError):
                verify_layers(plan, whole)
            with self.assertRaises(ValueError):
                _measure(plan, whole, profile("jlc-green-1oz"))
        for owner in ("ground", "other"):
            duplicate = board(TRUNK, [owner, *TRUNK[1:]])
            twice = [(10, 100000, 250000, 500000, 250000)] * 2
            with self.assertRaises(ValueError):
                verify_layers(duplicate, gerber(twice))

    def test_preserved_width_boundary_and_invalid_layer(self):
        plan = board(["power", 1, 200, 1000, 2500, 3000, 2500],
                     ["power", 1, 300, 3000, 2500, 5000, 2500])
        raw = gerber([LEFT, (11, 500000, 250000, 400000, 250000),
                       (11, 300000, 250000, 400000, 250000)])
        self.assertTrue(verify_layers(plan, raw)["copper_match"])
        plan["lines"].append(["hidden", 3, 100, 1200, 1400, 1600, 1400])
        with self.assertRaises(ValueError):
            verify_layers(plan, raw)

    def test_resegmentation_cannot_bypass_process_size_limit(self):
        plan = board(TRUNK)
        pieces = [(10, x, 250000, x+100, 250000) for x in range(100000, 500000, 100)]
        raw = gerber(pieces)
        self.assertEqual(verify_layers(plan, raw)["layers"]["GTL"]["tracks"], 4000)
        with self.assertRaisesRegex(ValueError, "规模超限"):
            _measure(plan, raw, profile("jlc-green-1oz"))
