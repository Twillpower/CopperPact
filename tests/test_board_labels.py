"""Check native label plans against independent rectangles and physical IDs."""

from copy import deepcopy
from itertools import combinations
from math import hypot
from unittest import TestCase

from copperpact.board_labels import placement


def sample(ref="Z8", rotation=90):
    part = dict(ref=ref, at=[9600, 10100], rotation=rotation, box=[8500, 9250, 11500, 10750])
    return dict(unit="um", board=[0, 0, 20000, 12500], parts=[part]), {ref: dict(id="local-2")}


def bounds(row):
    x, y = row[4] - 90, row[5] - 90
    return x, y, x + 1100*len(row[1]) + 180, y + 1300


def gap(a, b):
    return hypot(max(a[0], b[0]) - min(a[2], b[2]) if max(a[0], b[0]) > min(a[2], b[2]) else 0,
                 max(a[1], b[1]) - min(a[3], b[3]) if max(a[1], b[1]) > min(a[3], b[3]) else 0)


class NativeLabels(TestCase):
    def test_ref_and_pose(self):
        for ref, rotation in [("Z8", 90), ("P4", 270), ("CON-A", 0)]:
            board, items = sample(ref, rotation)
            saved = deepcopy((board, items))
            expected = 10000 - 550*len(ref)
            self.assertEqual(placement(board, items),
                             [["local-2", ref, 9600, 10100, expected, 11090, 42, 7, rotation]])
            self.assertEqual((board, items), saved)

    def test_only_side_needs_slide(self):
        board, items = sample()
        # The top strip is the only free strip. A centred label would hit a drill.
        zones = [[0, 0, 20000, 9050], [0, 9050, 8300, 10800], [11700, 9050, 20000, 10800]]
        board["keepouts"] = zones
        for obstacle in (dict(holes={"mount": [8700, 11650, 600]}),
                         dict(vias=[["RETURN", 8700, 11650, 600, 300]])):
            row, = placement(dict(board, **obstacle), items)
            self.assertEqual(row[4:6], [9300, 11090])
            self.assertEqual(bounds(row), (9210, 11000, 11590, 12300))
            for box in [*zones, [8400, 11350, 9000, 11950]]:
                self.assertGreaterEqual(gap(bounds(row), box), 200)

    def test_ownership_and_text_clearance(self):
        parts = [dict(ref="P"+str(i), rotation=180, at=[x, 5000], box=[x-700, 4200, x+700, 5800])
                 for i, x in enumerate([5000, 7000, 9000, 11000])]
        board = dict(board=[0, 0, 17000, 9800], parts=parts, unit="um")
        items = {p["ref"]: dict(id="id-"+p["ref"]) for p in reversed(parts)}
        rows = placement(board, items)
        self.assertEqual([r[1] for r in rows], [p["ref"] for p in parts])
        for p, row in zip(parts, rows):
            self.assertEqual(row[:4], ["id-"+p["ref"], p["ref"], *p["at"]])
            distances = {q["ref"]: gap(q["box"], bounds(row)) for q in parts}
            own = distances.pop(p["ref"])
            self.assertGreaterEqual(own, 200)
            self.assertLess(own, min(distances.values()))
        for a, b in combinations(rows, 2):
            self.assertGreaterEqual(gap(bounds(a), bounds(b)), 200)
        items["P2"]["id"] = items["P1"]["id"]
        with self.assertRaises(ValueError):
            placement(board, items)

    def test_reject_invalid_or_blocked(self):
        board, items = sample()
        part, = board["parts"]
        for change in (dict(unit="mil"), dict(parts=[part, part]), dict(parts=[dict(part, rotation=False)]),
                       dict(parts=[dict(part, side="Bottom")]), dict(holes={"mount": [0, 0, 100]}),
                       dict(vias=[["X", 800, 800, -1, 300]]), dict(keepouts=[[0, 0, 20000, 12500]])):
            altered = dict(board, **change)
            saved = deepcopy(altered)
            with self.assertRaises(ValueError):
                placement(altered, items)
            self.assertEqual(altered, saved)
        for bad in ({}, {"Z8": dict(id="")}, {"Z8": dict(id="local-2", ref="Z5")},
                    dict(items, extra=dict(id="other"))):
            with self.assertRaises(ValueError):
                placement(board, bad)
