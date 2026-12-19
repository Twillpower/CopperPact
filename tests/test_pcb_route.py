"""Independent hand-sized checks for geometry, priority and scope."""
from copy import deepcopy
from unittest import TestCase

from copperpact.pcb_route import route, verify_routes


def pad(key, net, x, y):
    return dict(id=key, net=net, at=[x, y], box=[x-100, y-100, x+100, y+100])


def scene(net="local", a="a", b="b", width=140):
    return dict(unit="um", board=[0, 0, 8000, 6000], edge=200, gap=100,
                min_width=100, step=200, keepouts=[],
                pads=[pad(a, net, 1000, 3000), pad(b, net, 7000, 3000)],
                requests=[dict(a=a, b=b, width=width, limit=8000)])


def crossing():
    spec = scene()
    spec["pads"].extend([pad("p", "other", 4000, 1000), pad("q", "other", 4000, 5000)])
    spec["requests"].append(dict(a="p", b="q", width=130, limit=5500))
    return spec


def bridge():
    return dict(pairs=[["p", "q"]], diameter=500, drill=260, ring=110,
                through=[], clearance=130, escape=900)


class Routing(TestCase):
    def test_direct_and_renamed_with_new_width(self):
        for spec in (scene(), scene("unrelated", "first", "last", 251)):
            snapshot = deepcopy(spec)
            result = route(spec)
            self.assertEqual(result, route(spec))
            self.assertFalse(result["release_allowed"])
            row, = result["routes"]
            self.assertEqual(row["length_um"], 6000)
            self.assertEqual(row["width"], spec["requests"][0]["width"])
            self.assertEqual(row["points"], [[1000, 3000], [7000, 3000]])
            self.assertTrue(verify_routes(spec, [row]))
            row["points"][0][0] += 1
            self.assertEqual(spec, snapshot)
            with self.assertRaises(ValueError):
                verify_routes(spec, [row])

    def test_detour_and_length_cap(self):
        spec = scene()
        spec["pads"].append(pad("floating", None, 4000, 3000))
        row, = route(spec)["routes"]
        self.assertGreater(row["length_um"], 6000)
        self.assertTrue(any(abs(y-3000) >= 270 for x, y in row["points"]))
        self.assertTrue(verify_routes(spec, [row]))
        spec["requests"][0]["limit"] = 6100
        self.assertEqual(len(route(spec)["blocked"]), 1)

    def test_diagonal_and_gap(self):
        spec = scene()
        spec["pads"] = [pad("a", "n", 1000, 1000), pad("b", "n", 5000, 5000)]
        spec["requests"][0]["limit"] = 5657
        spec["keepouts"] = [[3000, 2500, 3100, 2759]]
        row, = route(spec)["routes"]
        self.assertEqual(row["length_um"], 5657)
        spec["keepouts"][0][3] += 1  # 240 / sqrt(2) is less than the required 170.
        self.assertFalse(route(spec)["routes"])
        with self.assertRaises(ValueError):
            verify_routes(spec, [row])

    def test_priority_crossing_and_forgery(self):
        spec = crossing()
        out = route(spec)
        self.assertEqual([r["a"] for r in out["routes"]], ["a"])
        spec["requests"].reverse()
        other = route(spec)
        self.assertEqual([r["a"] for r in other["routes"]], ["p"])
        with self.assertRaises(ValueError):
            verify_routes(spec, other["routes"] + out["routes"])

    def test_bridge_requires_authorization_and_clear_back(self):
        spec = crossing()
        spec["bridge"] = bridge()
        rows = route(spec)["routes"]
        self.assertEqual(len(rows), 2)
        self.assertNotIn("via", rows[0])
        self.assertEqual(rows[1]["via"]["drill"], 260)
        self.assertTrue(verify_routes(spec, rows))
        spec["pads"].append(pad("hole", None, 4000, 2200))
        spec["pads"][-1]["box"] = [0, 2050, 8000, 2350]
        self.assertEqual(len(route(spec)["routes"]), 2)
        spec["bridge"]["through"] = ["hole"]
        self.assertEqual(len(route(spec)["routes"]), 1)
        with self.assertRaises(ValueError):
            verify_routes(spec, rows)

    def test_isolation_and_edge_are_hard_limits(self):
        spec = crossing()
        spec["bridge"] = bridge()
        spec["keepouts"] = [[0, 2300, 8000, 2500]]
        self.assertEqual(len(route(spec)["routes"]), 1)
        spec["edge"] = 950
        self.assertFalse(route(spec)["routes"])

    def test_tampering_or_invalid_input(self):
        spec = crossing()
        spec["bridge"] = bridge()
        for key, value in (("ring", 121), ("pairs", [["a", "q"]]), ("through", ["missing"])):
            modified = deepcopy(spec)
            modified["bridge"][key] = value
            with self.assertRaises(ValueError):
                route(modified)
        for key, value in (("unit", "mil"), ("gap", True), ("requests", []), ("board", [1])):
            with self.assertRaises(ValueError):
                route(dict(spec, **{key: value}))
        for change in (dict(net="forged"), dict(width=200), dict(points=[[1000, 3000],
                        [3900, 3050], [7000, 3000]])):
            rows = route(spec)["routes"]
            rows[0].update(change)
            with self.assertRaises(ValueError):
                verify_routes(spec, rows)
        rows = route(spec)["routes"]
        rows[1]["via"]["diameter"] += 1
        with self.assertRaises(ValueError):
            verify_routes(spec, rows)
        spec["pads"][0]["net"] = "foreign"
        with self.assertRaises(ValueError):
            route(spec)
