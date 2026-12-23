"""Independent geometric expectations for coupled traces without a library or EDA."""

from copy import deepcopy
import json
from math import sqrt
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from copperpact import board_pair


def design(names=("up", "down"), start=(3000, 5000), end=(3700, 4300)):
    pads = []
    for name, y, v in zip(names, start, end):
        for x, j, layer in ((1000, y, 0), (9000, v, 1)):
            pads.append([str(len(pads)), name, layer, x, j, x-200, j-100, x+200, j+100])
    item = dict(nets=list(names), gap=400, parallel=1000, skew=0)
    return pads, dict(width=200, clearance=150, pairs=[item])


def expected(names=("up", "down")):
    # 8 mm longitudinal span. The left pad plus half the width uses 300 µm.
    # One 700 µm fan-in leaves the final 6700 µm clear of both launch regions.
    return [[names[0], 1, 200, 1000, 3000, 1300, 3000],
            [names[0], 1, 200, 1300, 3000, 2000, 3700],
            [names[0], 1, 200, 2000, 3700, 9000, 3700],
            [names[1], 1, 200, 1000, 5000, 1300, 5000],
            [names[1], 1, 200, 1300, 5000, 2000, 4300],
            [names[1], 1, 200, 2000, 4300, 9000, 4300]]


class DifferentialPair(unittest.TestCase):
    def test_rename_order_and_parallel_limit(self):
        for names in (("up", "down"), ("sense", "feed")):
            pads, rules = design(names)
            rules["pairs"][0]["parallel"] = 6700
            pads.reverse()
            before = deepcopy((pads, rules))
            lines = board_pair.propose(pads, rules)
            self.assertEqual(lines, expected(names))
            check, = board_pair.verify(pads, rules, lines, [])
            self.assertEqual(check["corridor"], [2000, 3700, 8700, 4300])
            self.assertEqual((check["axis"], check["parallel"], check["skew"]), ("x", 6700, 0))
            self.assertEqual(check["lengths"], [round(7300+700*sqrt(2), 6)]*2)
            check["nets"].reverse()
            self.assertEqual((pads, rules), before)
            rules["pairs"][0]["parallel"] += 1
            with self.assertRaises(ValueError):
                board_pair.propose(pads, rules)
            with self.assertRaisesRegex(ValueError, "平行段"):
                board_pair.verify(pads, rules, lines, [])

    def test_transpose_and_reverse_net_order(self):
        pads, rules = design()
        vertical = [[k, n, s, y, x, b, l, t, r] for k, n, s, x, y, l, b, r, t in pads]
        rules["pairs"][0]["nets"].reverse()
        lines = board_pair.propose(vertical, rules)
        check, = board_pair.verify(vertical, rules, lines, [])
        self.assertEqual((check["axis"], check["corridor"]), ("y", [3700, 2000, 4300, 8700]))
        self.assertCountEqual(lines, [[n, side, w, y, x, v, u] for n, side, w, x, y, u, v in expected()])

    def test_spacing_and_width_change_the_geometry(self):
        pads, rules = design()
        rules["pairs"][0]["gap"] = 500
        with self.assertRaises(ValueError):
            board_pair.verify(pads, rules, expected(), [])
        lines = board_pair.propose(pads, rules)
        check, = board_pair.verify(pads, rules, lines, [])
        self.assertEqual(check["corridor"], [1950, 3650, 8650, 4350])
        rules["widths"] = {"up": 220, "down": 220}
        wider = board_pair.propose(pads, rules)
        self.assertTrue(all(row[2] == 220 for row in wider))
        check, = board_pair.verify(pads, rules, wider, [])
        # Right end = pad centre - pad half-length - trace radius - fan-in.
        self.assertEqual(check["corridor"], [1950, 3640, 9000-200-110-60, 4360])

    def test_asymmetric_transition_and_fractional_skew(self):
        pads, rules = design(end=(3900, 4300))
        rules["pairs"][0]["skew"] = 83
        lines = board_pair.propose(pads, rules)
        check, = board_pair.verify(pads, rules, lines, [])
        self.assertEqual(check["skew"], round(200*(sqrt(2)-1), 6))
        rules["pairs"][0]["skew"] = 82
        with self.assertRaisesRegex(ValueError, "线长差"):
            board_pair.verify(pads, rules, lines, [])

    def test_unordered_collinear_splits_and_reversed_paths(self):
        pads, rules = design()
        lines = expected()
        lines[1:2] = [["up", 1, 200, 1300, 3000, 1500, 3200],
                      ["up", 1, 200, 1500, 3200, 2000, 3700]]
        lines[-1:] = [["down", 1, 200, 2000, 4300, 5000, 4300],
                      ["down", 1, 200, 5000, 4300, 9000, 4300]]
        reversed_lines = [[n, s, w, u, v, x, y] for n, s, w, x, y, u, v in reversed(lines)]
        check, = board_pair.verify(pads, rules, reversed_lines, [])
        self.assertEqual(check["parallel"], 6700)
        self.assertEqual(check["skew"], 0)

    def test_missing_duplicate_branch_layer_width_via(self):
        pads, rules = design()
        lines = expected()
        with self.assertRaises(ValueError):
            board_pair.verify(pads, rules, lines, [["down", 2400, 4300, 500, 220]])
        for change in (
            lambda a: a.pop(0),
            lambda a: a.append(a[1]),
            lambda a: a.append(["up", 1, 200, 3000, 3700, 3700, 3000]),
            lambda a: a[0].__setitem__(1, 2),
            lambda a: a[1].__setitem__(2, 201),
            lambda a: a[-1].__setitem__(-1, 4299),
            lambda a: a[1].__setitem__(3, 1301),
        ):
            altered = deepcopy(lines)
            change(altered)
            with self.subTest(change=change), self.assertRaises(ValueError):
                board_pair.verify(pads, rules, altered, [])

    def test_diagonal_gap_is_not_the_axis_projection(self):
        pads, rules = design(start=(3000, 3600))
        lines = [[n, 1, 200, x, y+dy, u, v+dy] for n, dy in (("up", 0), ("down", 600))
                 for _, _, _, x, y, u, v in expected()[:3]]
        # Parallel diagonals have a 424.26 µm normal centre distance.
        rules["clearance"] = 224
        board_pair.verify(pads, rules, lines, [])
        rules["clearance"] = 225
        with self.assertRaisesRegex(ValueError, "净距"):
            board_pair.verify(pads, rules, lines, [])

    def test_reject_crossed_missing_duplicate_or_bottom_terminal(self):
        for pads, rules in (design(end=(4300, 3700)), design(start=(3200, 3200))):
            with self.assertRaises(ValueError):
                board_pair.propose(pads, rules)
        pads, rules = design()
        for bad in (pads[1:], pads + [pads[0]], [[*pads[0][:2], 2, *pads[0][3:]], *pads[1:]]):
            with self.assertRaises(ValueError):
                board_pair.propose(bad, rules)

    def test_contract_and_preserving_optional_behaviour(self):
        pads, rules = design()
        self.assertEqual(board_pair.propose(pads, {}), [])
        self.assertEqual(board_pair.verify(pads, {}, [], []), [])
        errors = [{"skew": -1}, {"skew": True}, {"gap": 149}, {"parallel": 0},
                  {"nets": ["up", "up"]}, {"nets": ["up", "missing"]}, {"z": 1}]
        for patch in errors:
            bad = deepcopy(rules)
            bad["pairs"][0].update(patch)
            with self.subTest(patch=patch), self.assertRaises(ValueError):
                board_pair.propose(pads, bad)
        for bad in (dict(rules, pairs=[]), dict(rules, pairs=rules["pairs"]*2),
                    dict(rules, widths={"up": 250}), dict(rules, width=True),
                    dict(rules, clearance=0), dict(rules, widths=[])):
            with self.assertRaises(ValueError):
                board_pair.propose(pads, bad)

    def test_multiple_pairs_and_one_missing_segment(self):
        pads, rules = design()
        extra, options = design(("east", "west"), start=(7000, 7600), end=(7000, 7600))
        for row in extra:
            row[0] = "other-"+row[0]
        rules["pairs"].extend(options["pairs"])
        pads += extra
        paths = board_pair.propose(pads, rules)
        first, second = board_pair.verify(pads, rules, paths, [])
        self.assertEqual(first["parallel"], 6700)
        self.assertEqual(second["corridor"], [1300, 7000, 8700, 7600])
        with self.assertRaises(ValueError):
            board_pair.verify(pads, rules, paths[:-1], [])

    def test_reject_malformed_copper_and_transition_inside_pad(self):
        pads, rules = design()
        for lines, holes in ((expected()+[[]], []), (expected(), [[]])):
            with self.assertRaises(ValueError):
                board_pair.verify(pads, rules, lines, holes)
        lines = expected()
        # Slide the same 45° fan-in toward the launch, preserving its length.
        lines[0][5] = lines[1][3] = 1200
        lines[1][5] = lines[2][3] = 1900
        with self.assertRaisesRegex(ValueError, "出口"):
            board_pair.verify(pads, rules, lines, [])

    def test_isolated_without_samples(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            shutil.copytree(Path(board_pair.__file__).parent, root / "copperpact",
                            ignore=shutil.ignore_patterns("__pycache__"))
            script = ("import json,sys; from copperpact.board_pair import propose; "
                      "print(json.dumps(propose(*json.load(sys.stdin))))")
            check = subprocess.run([sys.executable, "-B", "-E", "-S", "-c", script], cwd=root,
                                   capture_output=True, input=json.dumps(design()), encoding="utf8",
                                   timeout=20)
            self.assertEqual(check.returncode, 0, check.stderr)
            self.assertEqual(json.loads(check.stdout), expected())
