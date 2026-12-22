"""Independent small-board expectations without catalogue data or EDA access."""

from copy import deepcopy
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from copperpact import board_plan


def part(ref, net, at, size=(300, 400), drill=0):
    w, h = size
    return dict(ref=ref, code="item", mpn="sample", uid="id-"+ref, footprint="flat",
                group="connect", box=[-((w+1)//2), -((h+1)//2), (w+1)//2, (h+1)//2],
                pads=[dict(pin="1", net=net, at=[0, 0], size=list(size), drill=drill)],
                fixed=at)


def design(net="main", first="left", last="right"):
    bridge = dict(diameter=600, drill=300, ring=140, clearance=170)
    rules = dict(edge=400, gap=300, grid=200, clearance=170, width=220,
                 step=200, limit=12000, mask=40, bridge=bridge)
    return dict(unit="um", board=[0, 0, 12000, 8000], rules=rules, keepouts=[],
                parts=[part(first, net, [1400, 4000]), part(last, net, [10600, 4000])])


def crossing():
    spec = design()
    spec["parts"].append(part("obstacle", None, [6000, 4000], (300, 7200)))
    return spec


class BoardPlan(unittest.TestCase):
    def test_renaming_width_and_detached_result(self):
        for spec in (design(), design("new", "west", "east")):
            net = spec["parts"][0]["pads"][0]["net"]
            for width in (150, 221):
                spec["rules"]["width"] = width
                initial = deepcopy(spec)
                board = board_plan.plan(spec)
                self.assertEqual(board["lines"], [[net, 1, width, 1400, 4000, 10600, 4000]])
                self.assertEqual(board["parts"][0]["box"], [1250, 3800, 1550, 4200])
                self.assertEqual(board["parts"][1]["rotation"], 0)
                self.assertEqual(board["pads"][0]["at"], [1400, 4000])
                self.assertTrue(board_plan.verify(spec, board))
                board["rules"]["width"] += 1
                board["parts"][0]["fixed"][0] = 0
                board["pads"][1]["at"][0] = 0
                self.assertEqual(spec, initial)

    def test_pair_of_vias_and_both_layer_barrier(self):
        spec = crossing()
        board = board_plan.plan(spec)
        self.assertEqual(len(board["vias"]), 2)
        self.assertEqual({line[1] for line in board["lines"]}, {1, 2})
        self.assertLess(min(v[1] for v in board["vias"]), 6000)
        self.assertGreater(max(v[1] for v in board["vias"]), 6000)
        with self.assertRaises(ValueError):
            board_plan.verify(spec, dict(board, vias=board["vias"][:1]))
        spec["rules"]["bridge"] = None
        with self.assertRaisesRegex(ValueError, "未布通"):
            board_plan.plan(spec)
        spec = design()
        spec["keepouts"] = [[5800, 0, 6200, 8000]]
        with self.assertRaisesRegex(ValueError, "未布通"):
            board_plan.plan(spec)

    def test_reject_via_intruding_on_the_pad_and_mask_overlap(self):
        spec = crossing()
        board = board_plan.plan(spec)
        near = min(row[1] for row in board["vias"])
        # A 300 µm via drill would fit this slot but its 600 µm land cannot.
        for via in board["vias"]:
            if via[1] == near:
                via[1] = 1900
        for row in board["lines"]:
            for i in (3, 5):
                if row[i] == near:
                    row[i] = 1900
        with self.assertRaisesRegex(ValueError, "via_pad"):
            board_plan.verify(spec, board)
        spec = design()
        spec["parts"][1]["fixed"] = [2000, 4000]
        spec["rules"]["mask"] = 150
        with self.assertRaisesRegex(ValueError, "阻焊桥"):
            board_plan.plan(spec)

    def test_non_grid_plated_terminals_and_free_branch(self):
        spec = design()
        spec["parts"][0] = part("port", "main", [1459, 3913], (1111, 933), 500)
        spec["parts"][0]["pads"][0]["shape"] = "rect"
        spec["parts"].append(part("extra", "main", [6500, 1600], (1101, 1101), 600))
        p = spec["parts"][2]
        p["target"] = p.pop("fixed")
        board = board_plan.plan(spec)
        self.assertEqual([p["assembly"] for p in board["parts"]], ["pth", "smd", "pth"])
        self.assertEqual([p["shape"] for p in board["pads"]], ["rect", "rect", "circle"])
        self.assertEqual(board["pads"][0]["at"], [1459, 3913])
        self.assertTrue(all(x % 200 == 0 for x in board["pads"][2]["at"]))
        self.assertTrue(board_plan.verify(spec, board))

    def test_cross_net_collision_and_missing_net(self):
        spec = design()
        spec["parts"] += [part("north", "axis", [6000, 6800]),
                          part("south", "axis", [6000, 1200])]
        spec["parts"][0].update(package="small", manufacturer="test maker")
        board = board_plan.plan(spec)
        self.assertEqual(board["parts"][0]["package"], "small")
        self.assertEqual(board["parts"][0]["manufacturer"], "test maker")
        self.assertEqual({row[0] for row in board["lines"]}, {"axis", "main"})
        straight = [["main", 1, 220, 1400, 4000, 10600, 4000],
                    ["axis", 1, 220, 6000, 1200, 6000, 6800]]
        with self.assertRaisesRegex(ValueError, "clearance"):
            board_plan.verify(spec, dict(board, lines=straight, vias=[]))
        with self.assertRaisesRegex(ValueError, "未接"):
            board_plan.verify(spec, dict(board, lines=straight[:1], vias=[]))

    def test_relative_pad_offsets_and_merged_tree(self):
        spec = design()
        left = spec["parts"][0]
        left.update(box=[-1000, -400, 1000, 400], fixed=[3000, 4000])
        left["pads"][0].update(at=[-800, 0])
        left["pads"].append(dict(left["pads"][0], pin="other", at=[800, 0]))
        spec["rules"].update(bridge=None, limit=6800)
        board = board_plan.plan(spec)
        self.assertEqual(board["parts"][0]["box"], [2000, 3600, 4000, 4400])
        self.assertEqual(board["pads"][0]["at"], [2200, 4000])
        self.assertEqual(board["pads"][1]["at"], [3800, 4000])
        # One merged track is longer than the limit, each pad pair fits.
        self.assertEqual(board["lines"], [["main", 1, 220, 2200, 4000, 10600, 4000]])
        self.assertTrue(board_plan.verify(spec, board))

    def test_invalid_identity_and_geometry(self):
        for mutate in (
            lambda s: s["parts"][1].update(uid="id-left"),
            lambda s: s["parts"][0]["pads"].append(deepcopy(s["parts"][0]["pads"][0])),
            lambda s: s["parts"][0]["pads"][0].update(net="missing"),
            lambda s: s["parts"][0]["pads"][0].update(drill=250, shape="rect"),
            lambda s: s["parts"][0]["pads"][0].update(shape="circle"),
            lambda s: s["parts"][0].update(manufacturer="  "),
            lambda s: s["parts"][0].update(package=None),
            lambda s: s["parts"][0]["pads"][0].update(at=[10, 10]),
            lambda s: s["parts"][0].update(fixed=[100, 100]),
            lambda s: s["parts"][1].update(fixed=[1400, 4000]),
            lambda s: s["rules"]["bridge"].update(drill=330),
            lambda s: s["rules"].update(width=True),
            lambda s: s["rules"].update(limit=9199),
            lambda s: s.update(unit="mm"),
        ):
            spec = design()
            mutate(spec)
            before = deepcopy(spec)
            with self.subTest(mutate=mutate), self.assertRaises(ValueError):
                board_plan.plan(spec)
            self.assertEqual(spec, before)

    def test_readback_tampering_and_length_cap(self):
        spec = design()
        spec["rules"]["limit"] = 9200
        board = board_plan.plan(spec)
        for mutate in (
            lambda b: b["parts"][0]["at"].__setitem__(0, 1600),
            lambda b: b["pads"][0].update(net="another"),
            lambda b: b["pads"][0].update(size=[301, 400]),
            lambda b: b["lines"].clear(),
            lambda b: b["lines"][0].__setitem__(2, 221),
            lambda b: b["lines"][0].__setitem__(5, 10599),
            lambda b: b["lines"].append(b["lines"][0]),
            lambda b: b.update(lines=[["main", 1, 220, 1400, 4000, 2000, 4600],
                                      ["main", 1, 220, 2000, 4600, 10000, 4600],
                                      ["main", 1, 220, 10000, 4600, 10600, 4000]]),
        ):
            bad = deepcopy(board)
            mutate(bad)
            with self.subTest(mutate=mutate), self.assertRaises(ValueError):
                board_plan.verify(spec, bad)

    def test_isolated_copy_no_examples(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            shutil.copytree(Path(board_plan.__file__).parent, root / "copperpact",
                            ignore=shutil.ignore_patterns("__pycache__"))
            script = ("import json,sys; from copperpact.board_plan import plan; "
                      "print(json.dumps(plan(json.load(sys.stdin))))")
            p = subprocess.run([sys.executable, "-B", "-S", "-E", "-c", script],
                               cwd=root, capture_output=True, encoding="utf8", timeout=20,
                               input=json.dumps(crossing()))
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertEqual(json.loads(p.stdout), board_plan.plan(crossing()))


class CopperConnectivity(unittest.TestCase):
    def test_merged_segment_with_branch_and_plated_pin(self):
        # A plated middle pin joins the merged top segment to a bottom branch.
        pads = [["1", "bus", 1, 1000, 1000], ["2", "bus", 1, 7000, 1000],
                ["3", "bus", 0, 4000, 1000], ["4", "bus", 0, 4000, 5000]]
        lines = [["bus", 1, 200, 1000, 1000, 7000, 1000],
                 ["bus", 2, 200, 4000, 1000, 4000, 5000]]
        board_plan._connected(pads, lines, [])
        with self.assertRaisesRegex(ValueError, "孤立"):
            board_plan._connected(pads, lines + [["bus", 1, 200, 200, 300, 400, 300]], [])
        pads[2][2] = 1
        with self.assertRaisesRegex(ValueError, "未接"):
            board_plan._connected(pads, lines, [])

    def test_layer_change_requires_the_actual_hole_and_tracks_on_both_sides(self):
        pads = [["a", "path", 1, 500, 500], ["b", "path", 1, 6500, 6500]]
        lines = [["path", 1, 150, 500, 500, 1500, 1500],
                 ["path", 2, 150, 1500, 1500, 5500, 5500],
                 ["path", 1, 150, 5500, 5500, 6500, 6500]]
        holes = [["path", 1500, 1500, 600, 300], ["path", 5500, 5500, 600, 300]]
        board_plan._connected(pads, lines, holes)
        with self.assertRaisesRegex(ValueError, "未接"):
            board_plan._connected(pads, lines, holes[1:])
        with self.assertRaisesRegex(ValueError, "过孔"):
            board_plan._connected(pads, lines[1:], holes)
