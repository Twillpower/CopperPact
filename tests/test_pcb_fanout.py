"""Low-level fan-out checks with independently specified coordinates."""
from copy import deepcopy
from unittest import TestCase

from copperpact.contract import digest
from copperpact.pcb_fanout import fanout, verify_fanout


def board(net="bus", label="terminal", clearance=100):
    return dict(unit="um", board=[0, 0, 8000, 5000], edge=100, gap=100,
                min_width=120, step=125,
                via=dict(diameter=400, drill=200, ring=90, clearance=clearance, pitch=800),
                pads=[dict(id=label, net=net, at=[2500, 2000],
                           box=[2300, 1750, 2700, 2250], through=False)],
                keepouts=[], lines=[], vias=[],
                zones=[dict(net=net, level=2,
                            points=[[200, 200], [7800, 200], [7800, 4800], [200, 4800]])],
                requests=[dict(pad=label, width=150, limit=1500, share=1100)])


def old_hole(net, x, y):
    return dict(net=net, center=[x, y], diameter=400, drill=200)


def trace(a, b, layer=1, net="bus"):
    return dict(net=net, layer=layer, start=a, end=b, width=150)


class Fanout(TestCase):
    def test_short_exit_rename_and_clearance(self):
        for net, label, gap in [("bus", "terminal", 100), ("other", "load", 175)]:
            with self.subTest(net=net):
                s = board(net, label, gap)
                before = deepcopy(s)
                out = fanout(s)
                self.assertEqual(out["access"], [label])
                self.assertFalse(out["release_allowed"])
                self.assertEqual(out["additions"], [
                    dict(pad=label, net=net, width=150,
                         points=[[2500, 2000], [2100-gap, 2000]],
                         via=dict(diameter=400, drill=200))])
                self.assertEqual(verify_fanout(s, out["additions"]), out)
                self.assertEqual(before, s)

    def test_propagate_both_sides_without_implicit_plane_short(self):
        s = board()
        s["zones"][0]["points"] = [[4000, 400], [6000, 400], [6000, 4000], [4000, 4000]]
        s["vias"] = [old_hole("bus", 3500, 2000), old_hole("bus", 5000, 2000)]
        s["lines"] = [trace([3500, 2000], [5000, 2000], 2), trace([2500, 2000], [3500, 2000])]
        self.assertEqual(fanout(s)["access"], ["terminal"])
        self.assertEqual(fanout(s)["additions"], [])
        s["lines"].pop(0)
        self.assertEqual(fanout(s)["blocked"], ["terminal"])
        s["lines"].append(trace([3500, 2000], [5000, 2000], 2, "separate"))
        self.assertEqual(fanout(s)["blocked"], ["terminal"])

    def test_reuse_plated_pad_or_existing_hole(self):
        for kind in ("pad", "via"):
            s = board()
            if kind == "pad":
                s["pads"].append(dict(id="exit", net="bus", through=True, at=[3400, 2000],
                                      box=[3200, 1800, 3600, 2200]))
            else:
                s["vias"].append(old_hole("bus", 3400, 2000))
            line, = fanout(s)["additions"]
            self.assertIsNone(line["via"])
            self.assertEqual(line["points"], [[2500, 2000], [3400, 2000]])
            self.assertEqual(verify_fanout(s, [line])["access"], ["terminal"])
            s["requests"][0]["share"] = 890
            with self.assertRaises(ValueError):
                verify_fanout(s, [line])

    def test_avoid_keepout_opposite_copper_all_pads_and_pitch(self):
        s = board()
        route = fanout(s)["additions"]
        obstacles = [
            dict(keepouts=[[1990, 1950, 2010, 2050]]),
            dict(lines=[trace([2000, 1400], [2000, 2600], 2, "hidden")]),
            dict(vias=[old_hole("foreign", 1250, 2000)]),
            dict(pads=s["pads"] + [dict(id="plain", net="bus", through=False,
                                         at=[1750, 2000], box=[1600, 1900, 1900, 2100])])]
        for obstacle in obstacles:
            updated = dict(s, **obstacle)
            with self.subTest(obstacle=obstacle):
                with self.assertRaises(ValueError):
                    verify_fanout(updated, route)
                self.assertNotEqual(fanout(updated)["additions"], route)
        s["keepouts"] = [[1000, 500, 4000, 3500]]
        self.assertEqual(fanout(s)["blocked"], ["terminal"])

    def test_bad_geometry_and_edits(self):
        s = board()
        q, = fanout(s)["additions"]
        for patch in [dict(width=151), dict(pad="other"), dict(net="other"),
                      dict(points=[[2500, 2000], [2200, 2000]]),
                      dict(points=[[2500, 2000], [2001, 2111]]),
                      dict(via=None), dict(via=dict(diameter=400, drill=240))]:
            with self.subTest(patch=patch), self.assertRaises(ValueError):
                verify_fanout(s, [dict(q, **patch)])
        z = s["zones"][0]
        for invalid in [dict(unit="mm"), dict(requests=s["requests"]*2),
                        dict(zones=[z, dict(z, net="second")]),
                        dict(zones=[dict(z, points=[[500, 500], [600, 600], [500, 700], [500, 900]])]),
                        dict(via=dict(s["via"], drill=340)),
                        dict(pads=[dict(s["pads"][0], through=1)]),
                        dict(lines=[trace([1900, 2000], [2250, 2000], 9)])]:
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                fanout(dict(s, **invalid))

    def test_nonconvex_zone_and_denied_backtrack(self):
        s = board()
        s["zones"][0]["points"] = [[500, 500], [7400, 500], [7400, 4600],
                                  [2900, 4600], [2900, 1400], [500, 1400]]
        out = fanout(s)
        row, = out["additions"]
        self.assertEqual(row["points"][-1], [3250, 2000])
        s["lines"].append(trace([2500, 2000], [2850, 2000]))
        with self.assertRaises(ValueError):
            verify_fanout(s, [row])

    def test_adjacent_requested_pads_share_one_hole_in_order(self):
        s = board()
        s["pads"].append(dict(id="partner", net="bus", at=[3400, 2000],
                              box=[3200, 1750, 3600, 2250], through=False))
        s["requests"].append(dict(s["requests"][0], pad="partner"))
        additions = fanout(s)["additions"]
        first, second = additions
        self.assertEqual(second["points"], [[3400, 2000], [2500, 2000]])
        self.assertIsNone(second["via"])
        self.assertEqual(verify_fanout(s, additions)["access"], ["terminal", "partner"])
        with self.assertRaises(ValueError):
            verify_fanout(s, [second, first])
        with self.assertRaises(ValueError):
            verify_fanout(s, [first, first])

    def test_partial_through_pad_at_zone_edge_is_not_a_plane_entry(self):
        s = board()
        s["pads"][0]["through"] = True
        s["zones"][0]["points"] = [[2250, 200], [7800, 200], [7800, 4800], [2250, 4800]]
        self.assertEqual(verify_fanout(s, [])["blocked"], ["terminal"])
        s["zones"][0]["points"][0][0] = 2200
        s["zones"][0]["points"][-1][0] = 2200
        self.assertEqual(verify_fanout(s, [])["access"], ["terminal"])

    def test_local_requires_short_physical_return_preserves_old_copper(self):
        s = board()
        s.update(lines=[trace([2500, 2000], [2500, 3700]), trace([2500, 3700], [3500, 3700]),
                        trace([3500, 3700], [3500, 2000])], vias=[old_hole("bus", 3500, 2000)])
        self.assertFalse(fanout(s)["additions"])
        s["requests"][0]["local"] = True
        before = deepcopy(s)
        self.assertEqual(verify_fanout(s, [])["blocked"], ["terminal"])
        out = fanout(s)
        self.assertEqual(out["additions"][0]["points"], [[2500, 2000], [3500, 2000]])
        self.assertEqual(verify_fanout(s, out["additions"]), out)
        self.assertEqual(s, before)
        s["requests"][0]["share"] = 400
        row, = fanout(s)["additions"]
        self.assertEqual(row["via"]["diameter"], 400)
        with self.assertRaises(ValueError):
            verify_fanout(s, out["additions"])
        s["lines"].append(trace([2500, 2000], [3500, 2000]))
        self.assertEqual(fanout(s)["additions"], [])
        with self.assertRaises(ValueError):
            verify_fanout(s, [row])
        s["requests"][0]["local"] = 1
        with self.assertRaises(ValueError):
            fanout(s)

    def test_local_cannot_use_a_remote_tap_or_cross_keepout(self):
        s = board("supply", "device")
        s["requests"][0]["local"] = True
        s.update(lines=[trace([2500, 2000], [6000, 2000], net="supply")],
                 vias=[old_hole("supply", 6000, 2000)], keepouts=[[800, 500, 4200, 3600]])
        self.assertEqual(fanout(s)["blocked"], ["device"])

    def test_authorized_inline_tap(self):
        s = board()
        s["lines"] = [trace([6000, 2000], [2500, 2000])]
        s["vias"] = [old_hole("bus", 6000, 2000)]
        key = digest(s["lines"][0])
        job = s["requests"][0]
        job.update(local=True, tap_lines=[key])
        before = deepcopy(s)
        out = fanout(s)
        row, = out["additions"]
        self.assertEqual(row["points"], [[2500, 2000], [3000, 2000]])
        self.assertEqual(row["on_line"], key)
        self.assertEqual(verify_fanout(s, [row]), out)
        self.assertEqual(s, before)
        for end in ([2999, 2000], [3000, 2500], [4200, 2000]):
            with self.assertRaises(ValueError):
                verify_fanout(s, [dict(row, points=[[2500, 2000], end])])
        job.pop("tap_lines")
        self.assertNotIn("on_line", fanout(s)["additions"][0])
        with self.assertRaises(ValueError):
            verify_fanout(s, [row])
        job["tap_lines"] = [key]
        s["lines"][0]["width"] += 1
        with self.assertRaises(ValueError):
            fanout(s)

    def test_inline_limit_includes_prior_bend_and_forbids_disconnected_taps(self):
        s = board()
        s["lines"] = [trace([2500, 2000], [2500, 2500]), trace([2500, 2500], [5500, 2500])]
        job = s["requests"][0]
        job.update(local=True, tap_lines=[digest(s["lines"][1])])
        row, = fanout(s)["additions"]
        self.assertEqual(row["points"], [[2500, 2500], [3000, 2500]])
        job["limit"] = job["share"] = 999
        with self.assertRaises(ValueError):
            verify_fanout(s, [row])
        job["limit"] = 1500
        s["lines"].pop(0)
        with self.assertRaises(ValueError):
            verify_fanout(s, [row])
        self.assertNotIn("on_line", fanout(s)["additions"][0])
