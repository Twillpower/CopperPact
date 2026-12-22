"""Synthetic inputs with independently described legibility and placement checks."""

from copy import deepcopy
from io import BytesIO
import json
from math import dist, hypot
import re
from string import ascii_uppercase, digits
import unittest
from zipfile import ZipFile

from copperpact.board_legend import legend
from copperpact.board_silk import inspect_silk


def fixture(ref="AB37", extra=False):
    parts = [dict(ref=ref, box=[5000, 5000, 8000, 7000])]
    if extra:
        parts.append(dict(ref="Q2", box=[9000, 5500, 12000, 7500]))
    board = dict(unit="um", board=[0, 0, 17000, 12000], parts=parts, pads=[])
    flashes = []
    for part in parts:
        x, y = part["box"][:2]
        for i, offset in enumerate((900, 2100)):
            at = [x+offset, y+1000]
            board["pads"].append(dict(ref=part["ref"], at=at, size=[800, 1000],
                                      drill=0, shape="rect", pin=str(i+1)))
            flashes.append(f"G01X{at[0]*100}Y{at[1]*100}D03*")

    def record(layer, aperture="C,0.1", artwork=""):
        return (f"G04 Layer: {layer}Layer*\n%FSLAX45Y45*%\n%MOMM*%\n"
                f"%ADD10{aperture}*%\nG75*\nG54D10*\n{artwork}\nM02*\n").encode("ascii")

    return board, dict(GTO=record("TopSilkscreen", artwork="G01X0Y0D02*\nG01X400Y0D01*"),
                       GBO=record("BottomSilkscreen"),
                       GTS=record("TopSolderMask", "R,0.9X1.1", "\n".join(flashes)),
                       GBS=record("BottomSolderMask"),
                       GKO=record("BoardOutline", artwork="G01X0Y0D02*\nG01X1700000Y0D01*\n"
                                  "G01X1700000Y1200000D01*\nG01X0Y1200000D01*\nG01X0Y0D01*"))


def packed(layers):
    out = BytesIO()
    with ZipFile(out, "w") as z:
        for ext, data in layers.items():
            z.writestr("board."+ext, data)
    return out.getvalue()


class Candidate(unittest.TestCase):
    def test_full_coverage_readback_and_unchanged_source(self):
        board, layers = fixture(extra=True)
        raw = packed(layers)
        original = deepcopy(board)
        gto, report = legend(board, raw)
        self.assertEqual((gto, report), legend(board, raw))
        self.assertEqual(board, original)
        self.assertEqual(report, json.loads(json.dumps(report, allow_nan=False)))
        self.assertEqual(report["status"], "review_required")
        self.assertFalse(report["release_allowed"])
        self.assertTrue(inspect_silk(board, raw)["min_edge_gap_um"] < 0)
        result = inspect_silk(board, packed(dict(layers, GTO=gto)))
        self.assertTrue(result["complete"])
        self.assertEqual(result["issues"], [])
        self.assertEqual(result["min_width_um"], 180)
        self.assertGreaterEqual(result["min_edge_gap_um"], 180)
        self.assertGreaterEqual(result["min_mask_gap_um"], 180)
        self.assertEqual(result["layers"]["GTO"]["flashes"], 2)
        self.assertEqual([d["ref"] for d in report["labels"]], ["AB37", "Q2"])
        obstacles = [part["box"] for part in board["parts"]]
        for label in report["labels"]:
            self.assertEqual(label["rotation"], 0)
            self.assertEqual(label["box_um"][3]-label["box_um"][1], 1430)
            x, y = label["marker_um"]
            self.assertIn(f"G01X{x*100}Y{y*100}D03*".encode(), gto)
            r = label["marker_diameter_um"]//2
            for box in (label["box_um"], [x-r, y-r, x+r, y+r]):
                for l, b, u, t in obstacles:
                    dx = max(l-box[2], box[0]-u, 0)
                    dy = max(b-box[3], box[1]-t, 0)
                    self.assertGreaterEqual(hypot(dx, dy), 180)
                obstacles.append(box)
            distances = sorted((dist(d["at"], (x, y)), d["ref"], d["pin"]) for d in board["pads"])
            self.assertEqual(distances[0][1:], (label["ref"], "1"))
            self.assertLess(distances[0][0], distances[1][0])

    def test_rename_all_lettering_unique_at_same_origin(self):
        paths = set()
        for char in ascii_uppercase+digits:
            board, layers = fixture(char+"7")
            gto, report = legend(board, packed(layers), height=1400, width=175, clearance=240)
            entry = report["labels"][0]
            self.assertEqual(entry["ref"], char+"7")
            self.assertEqual(entry["width_um"], 175)
            self.assertEqual(entry["height_um"], 1400)
            self.assertEqual(report["measured"]["min_width_um"], 175)
            # Measure the ink path, ignoring comments and the pin marker.
            points = re.findall(rb"X([0-9]+)Y([0-9]+)D0([12])", gto)
            xs, ys = zip(*[(int(x)/100, int(y)/100) for x, y, _ in points])
            self.assertEqual(max(ys)-min(ys), 1400)
            self.assertTrue(all(entry["box_um"][0] <= x <= entry["box_um"][2] for x in xs))
            paths.add(tuple(points))
        self.assertEqual(len(paths), 36)

    def test_pin_assignment_keepout_and_actual_opening_size(self):
        board, layers = fixture()
        _, initial = legend(board, packed(layers))
        first = initial["labels"][0]
        board["pads"][0]["pin"], board["pads"][1]["pin"] = "2", "1"
        board["keepouts"] = [first["box_um"]]
        _, shifted = legend(board, packed(layers))
        second = shifted["labels"][0]
        self.assertNotEqual(first["box_um"], second["box_um"])
        self.assertNotEqual(first["marker_um"], second["marker_um"])
        self.assertEqual(second["pin1_um"], [7100, 6000])
        layers["GTS"] = layers["GTS"].replace(b"0.9X1.1", b"0.9X3.0")
        gto, _ = legend(board, packed(layers))
        result = inspect_silk(board, packed(dict(layers, GTO=gto)))
        self.assertGreaterEqual(result["min_mask_gap_um"], 180)

    def test_block_bad_source_unsupported_refs_and_no_space(self):
        board, layers = fixture()
        raw = packed(layers)
        for kwargs in (dict(height=100, width=50), dict(width=0), dict(clearance=0),
                       dict(height=15000), dict(width=True)):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                legend(board, raw, **kwargs)
        for ref in ("", "lower", "R*2", "R\n1"):
            invalid, layers = fixture(ref)
            with self.assertRaises(ValueError):
                legend(invalid, packed(layers))
        with self.assertRaises(ValueError):
            legend(board, raw[:-100])
        with self.assertRaises(ValueError):
            legend(board, packed(dict(layers, GTS=layers["GTS"].replace(b"X590000", b"X600000"))))
        for mutation in ("missing", "duplicate", "blocked", "bottom"):
            invalid = deepcopy(board)
            if mutation == "missing":
                invalid["pads"][0]["pin"] = "5"
            elif mutation == "duplicate":
                invalid["pads"][1]["pin"] = "1"
            elif mutation == "blocked":
                invalid["parts"][0]["box"] = invalid["board"]
            else:
                invalid["parts"][0]["side"] = "Bottom"
            with self.subTest(mutation=mutation), self.assertRaises(ValueError):
                legend(invalid, raw)
