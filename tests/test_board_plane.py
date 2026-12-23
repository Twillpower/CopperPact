"""Hand-calculated copper footprints. No saved projects, assembly files or EDA dependencies."""

from copy import deepcopy
import json
import unittest

from copperpact import board_plane
from copperpact.contract import canonical


def sample(net="return"):
    # A 200 um band, 400 um edge rule and 1 um guard give axes from 501 through 5499.
    pads = [["A", net, 0, 1500, 2001, 1300, 1801, 1700, 2201],
            ["B", net, 1, 6700, 2001, 6600, 1901, 6800, 2101]]
    routing = dict(board=[8000,6000], edge=400, gap=150, pads=pads, keepouts=[],
                   via=[600,300,120,180,780])
    rules = dict(width=200, clearance=150, mask=40,
                 plane=dict(net=net, pitch=150, escape=0, margin=100))
    return routing, rules, [[net,1,200,1500,2001,6700,2001]], []


def pair():
    routing, rules, lines, vias = sample()
    rules["pairs"] = [dict(nets=["hi","lo"], gap=200, skew=0, parallel=3100)]
    for name, y in (("hi",3200), ("lo",2800)):
        for key, x in (("in",1500), ("out",6500)):
            routing["pads"].append([name+key, name, 1, x, y, x-100, y-100, x+100, y+100])
        lines.append([name,1,200,1500,y,6500,y])
    return routing, rules, lines, vias


class CopperPlane(unittest.TestCase):
    def test_extents_and_name_independence(self):
        for net in ("shield", "reference-2"):
            fixture = sample(net)
            before = deepcopy(fixture)
            rows = board_plane.propose(*fixture)
            self.assertEqual(rows, [[net,2,200,501,y,7499,y] for y in range(501,5500,150)])
            report = board_plane.verify(*fixture, rows)
            self.assertEqual(report["anchors"], [[1500,2001]])
            self.assertEqual(report["strips"], 34)
            self.assertEqual(report, json.loads(canonical(report)))
            self.assertEqual(fixture, before)
            fixture[1]["widths"] = {net:300}
            fixture[1]["plane"]["pitch"] = 240
            widened = board_plane.propose(*fixture)
            self.assertEqual(widened[0], [net,2,300,551,551,7449,551])
            self.assertEqual(board_plane.verify(*fixture, widened)["strips"], 21)
            with self.assertRaises(ValueError):
                board_plane.verify(*fixture, rows)

    def test_direction_phase_and_via_only_connection(self):
        routing, rules, lines, vias = sample()
        routing["pads"][0][2] = 1
        with self.assertRaisesRegex(ValueError, "插件孔或过孔"):
            board_plane.propose(routing, rules, lines, vias)
        vias.extend([["return",2001,y,600,300] for y in (1200,4900)])
        lines.append(["return",2,200,2001,1200,2001,4900])
        strips = board_plane.propose(routing, rules, lines, vias)
        self.assertTrue(all(x == u for _, _, _, x, y, u, v in strips))
        self.assertEqual([(y,v) for _,_,_,x,y,_,v in strips if x == 2001],
                         [(501,1200), (4900,5499)])
        audit = board_plane.verify(routing, rules, lines, vias, strips)
        self.assertEqual(audit["direction"], "vertical")
        self.assertEqual(audit["anchors"], [[2001,1200],[2001,4900]])

    def test_nearby_parallel_line_becomes_two_exact_extensions(self):
        fixture = sample("chassis")
        routing, rules, lines, vias = fixture
        lines.extend([["chassis",2,200,2042,2500,2042,1300],
                      ["chassis",2,200,2042,2500,2042,4300]])
        strips = board_plane.propose(*fixture)
        report = board_plane.verify(*fixture, strips)
        self.assertEqual(report["strips"], len(strips))
        self.assertTrue(all((x-2042)%150 == 0 for _,_,_,x,*_ in strips))
        i,j = [i for i,s in enumerate(strips) if s[3] == 2042]
        self.assertEqual(strips[i][3:], [2042,501,2042,1300])
        self.assertEqual(strips[j][3:], [2042,4300,2042,5499])
        for index, delta in ((i,-1), (i,1), (j,1), (j,-1)):
            bad = deepcopy(strips)
            bad[index][6 if index == i else 4] += delta
            with self.assertRaises(ValueError):
                board_plane.verify(*fixture, bad)
        for k in (i,j):
            with self.assertRaises(ValueError):
                board_plane.verify(*fixture, strips[:k]+strips[k+1:])
        bad = deepcopy(strips)
        bad[i][3] = bad[i][5] = 2001
        with self.assertRaises(ValueError):
            board_plane.verify(*fixture, bad)
        lines[-1][2] = 199
        with self.assertRaisesRegex(ValueError, "宽度"):
            board_plane.verify(*fixture, strips)

    def test_incompatible_axis_phases_switch_direction_or_stop(self):
        fixture = sample()
        lines = fixture[2]
        lines.extend([["return",2,200,x,900,x,5000] for x in (2150,3300)])
        strips = board_plane.propose(*fixture)
        self.assertEqual(board_plane.verify(*fixture, strips)["direction"], "horizontal")
        lines.extend([["return",2,200,2300,y,4900,y] for y in (1250,2601)])
        with self.assertRaisesRegex(ValueError, "对齐"):
            board_plane.propose(*fixture)

    def test_two_old_runs_are_each_credited_once(self):
        fixture = sample()
        lines = fixture[2]
        lines.extend([["return",2,200,x,2120,x+800,2120] for x in (2500,3900)])
        strips = board_plane.propose(*fixture)
        board_plane.verify(*fixture, strips)
        rows = [s for s in strips if s[4]==2120]
        self.assertEqual([(s[3],s[5]) for s in rows], [(501,2500),(3300,3900),(4700,7499)])
        rows[1][5] += 1
        with self.assertRaisesRegex(ValueError, "重叠"):
            board_plane.verify(*fixture, strips)

    def test_barrier_drops_island_and_selects_larger_anchored_surface(self):
        fixture = sample()
        routing = fixture[0]
        routing["keepouts"] = [[2900,0,3000,6000]]
        left = board_plane.propose(*fixture)
        self.assertTrue(all(row[5] == 2649 for row in left))
        routing["pads"][1][2] = 0
        right = board_plane.propose(*fixture)
        self.assertTrue(all(row[3] == 3251 for row in right))
        self.assertEqual(board_plane.verify(*fixture, right)["anchors"], [[6700,2001]])
        with self.assertRaisesRegex(ValueError, "孤岛"):
            board_plane.verify(*fixture, left+right)

    def test_wrong_layer_net_line_width_or_lost_overlap(self):
        fixture = sample()
        rows = board_plane.propose(*fixture)
        for i, value in ((0, "shield"), (1,1), (1,2.0), (2,199), (3,500), (6,900)):
            bad = deepcopy(rows)
            bad[0][i] = value
            with self.subTest(i=i, value=value), self.assertRaises(ValueError):
                board_plane.verify(*fixture, bad)
        for bad in (rows[:4]+rows[5:], rows+rows[:1], rows[-2:], rows[:1]):
            with self.assertRaises(ValueError):
                board_plane.verify(*fixture, bad)

    def test_bottom_obstructions_and_untouched_top_copper(self):
        for kind in ("floating", "bottom", "via", "track", "keepout", "top"):
            fixture = sample()
            routing, _, lines, vias = fixture
            clean = board_plane.propose(*fixture)
            if kind == "track":
                lines.append(["other",2,200,3900,2900,4100,3100])
            elif kind == "via":
                vias.append(["other",4000,3000,600,300])
            elif kind == "keepout":
                routing["keepouts"].append([3900,2900,4100,3100])
            else:
                side = {"floating":0, "bottom":2, "top":1}[kind]
                routing["pads"].append(["C",None,side,4000,3000,3900,2900,4100,3100])
            strips = board_plane.propose(*fixture)
            board_plane.verify(*fixture, strips)
            if kind == "top":
                self.assertEqual(strips, clean)
            else:
                self.assertGreater(len(strips), len(clean))
                with self.assertRaisesRegex(ValueError, "异网或禁区"):
                    board_plane.verify(*fixture, clean)

    def test_bad_settings_and_budget_reject_before_truncating(self):
        for key, value in (("net","absent"), ("pitch",161), ("pitch",True), ("pitch",0),
                           ("pitch",1), ("escape",-1), ("margin",0.5), ("extra",1)):
            f = sample()
            f[1]["plane"][key] = value
            with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                board_plane.propose(*f)

    def test_pair_covered_as_a_whole_with_gap_and_margins(self):
        f = pair()
        f[1]["plane"]["escape"] = 3000  # no through hole, so no exemption
        rows = board_plane.propose(*f)
        report = board_plane.verify(*f, rows)
        self.assertEqual(report["covered"], [dict(nets=["hi","lo"], box=[1300,2600,6700,3400],
                                                  lengths=[5000,5000])])
        # Remove a part of the reference between the lines. Both centre paths stay supported.
        broken = []
        for row in rows:
            y = row[4]
            if y == 3051:
                broken.extend([row[:5]+[3800,y], row[:3]+[4200]+row[4:]])
            else:
                broken.append(row)
        with self.assertRaisesRegex(ValueError, "回流包络"):
            board_plane.verify(*f, broken)
        f[3].append(["return",4000,3000,600,300])
        with self.assertRaisesRegex(ValueError, "孔位"):
            board_plane.verify(*f, rows)

    def test_diagonal_launch_and_limited_exemption(self):
        routing, rules, lines, vias = pair()
        for k in (4, 6, 8):
            routing["pads"][0][k] -= 900
            routing["pads"][1][k] -= 900
        lines[0][4] = lines[0][6] = 1101
        # 200 um axial + 600*sqrt(2) diagonal, then the two 4.2 mm parallel tracks.
        for p, delta in zip(routing["pads"][2::2], (600,-600)):
            p[2] = 0
            for j in (4,6,8):
                p[j] += delta
        for old in lines[1:]:
            n, _, _, x, y, u, _ = old
            lines.remove(old)
            z = y+(600 if n == "hi" else -600)
            lines.extend([[n,1,200,x,z,x+200,z], [n,1,200,x+200,z,x+800,y],
                          [n,1,200,x+800,y,u,y]])
        f = routing, rules, lines, vias
        rows = board_plane.propose(*f)
        with self.assertRaisesRegex(ValueError, "回流包络"):
            board_plane.verify(*f, rows)
        rules["plane"]["escape"] = 900
        report = board_plane.verify(*f, rows)
        # Entire diagonal exemption is rounded down, 494 um per axis.
        self.assertEqual(report["covered"][0]["box"], [1994,2494,6700,3506])
        self.assertEqual(report["covered"][0]["lengths"], [4349,4349])
        self.assertEqual(report, json.loads(canonical(report)))
        with self.assertRaisesRegex(ValueError, "证据"):
            board_plane.verify(*f, rows, corridors=[])

    def test_escaping_through_terminal_still_requires_entire_parallel_run(self):
        f = pair()
        for pad in f[0]["pads"][2::2]:
            pad[2] = 0
        rows = board_plane.propose(*f)
        # Through-pad exclusion extends under the start of the coupled bus.
        # Even if enough length remains, escape cannot exempt that section.
        f[1]["plane"]["escape"] = 1000
        with self.assertRaisesRegex(ValueError, "回流包络"):
            board_plane.verify(*f, rows)
        f[1]["plane"]["escape"] = 3000
        with self.assertRaisesRegex(ValueError, "保护长度"):
            board_plane.verify(*f, rows)
