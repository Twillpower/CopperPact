import unittest

from copperpact.pcb_cam import corridor, passage, register, rounded_window, stencil, windows


class Cam(unittest.TestCase):
    def test_via_candidates(self):
        from copperpact.pcb_cam import via_sites

        def sites(rows, travel=10, step=5, locked=False):
            result = via_sites([0, 0], rows, travel, step, locked=locked)
            self.assertFalse(result["release_allowed"])
            return result["sites"]

        self.assertEqual(sites({}, 5), [[0, 0], [-5, 0], [0, -5], [0, 5], [5, 0]])
        self.assertEqual(sites({"edge": [-15, 0, 15, 0, 5]}), [[0, -10], [0, 10]])
        self.assertEqual(sites({"back": [15, 0, -15, 0, 5]}, 9), [])
        self.assertEqual(sites({"cap": [3, 4, 6, 8, 5]}, 0), [])
        self.assertEqual(sites({"point": [3, 4, 3, 4, 4]}, 0), [[0, 0]])
        self.assertEqual(sites({}, locked=True), [])
        for row in ([1, 2], [0, 0, 1, 2, False], [1.0, 2, 3, 4, 1]):
            with self.assertRaises(ValueError):
                sites({"a": row})
        with self.assertRaises(ValueError):
            sites({}, 129, 1)

    def test_bend_over_gap(self):
        from copperpact.pcb_cam import reference_chains

        a = dict(start="a", end="m", length=60, copper=[[0, 40, "left"]], relief=[[55, 60]])
        b = dict(start="z", end="m", length=80, copper=[[0, 50, "right"]], relief=[[70, 80]])
        result = reference_chains({"one": a, "two": b})
        self.assertEqual(result, reference_chains({"two": b, "one": a}))
        path, = result["chains"]
        self.assertEqual(path["steps"], [["one", False], ["two", True]])
        self.assertEqual(path["report"]["transitions"], [[40, 90, "left", "right"]])
        self.assertEqual(path["report"]["other"], [[40, 55], [70, 90]])
        self.assertEqual(path["report"]["relief_um"], 15)
        self.assertFalse(result["release_allowed"])

    def test_branch_and_ring(self):
        from copperpact.pcb_cam import reference_chains

        def edge(a, b, zone):
            return dict(start=a, end=b, length=31, copper=[[2, 29, zone]], relief=[])

        segments = {"p": edge("u", "v", "L"), "q": edge("w", "v", "R")}
        branches = reference_chains(dict(segments, r=edge("v", "x", "L")))
        self.assertEqual(branches["branches"], {"v": ["L", "R"]})
        self.assertEqual(len(branches["chains"]), 3)
        ring, = reference_chains(dict(segments, r=edge("w", "u", "R")))["chains"]
        self.assertEqual(ring["start"], ring["end"])
        self.assertEqual(ring["report"]["transitions"], [[29, 33, "L", "R"], [91, 95, "R", "L"]])

    def test_bad_chain_data(self):
        from copperpact.pcb_cam import reference_chains

        valid = dict(start="a", end="b", length=7, copper=[], relief=[])
        for row in ({}, valid, dict(valid, end="a"), dict(valid, end="c", copper=[[0, 10, "x"]]),
                    dict(valid, start="b", end="a"), dict(valid, end=" ", length=True)):
            with self.assertRaises(ValueError):
                reference_chains({"x": valid, "y": row})
    def test_path_projection(self):
        from copperpact.pcb_cam import reference_spans

        actual = reference_spans(42, [[38, 29, "y"], [4, 9, "x"], [8, 12, "x"]],
                                 [[2, 6], [11, 16], [21, 14], [31, 23]])
        self.assertEqual(actual["gaps"], [[0, 4], [12, 29], [38, 42]])
        self.assertEqual(actual["transitions"], [[12, 29, "x", "y"]])
        self.assertEqual(actual["other"], [[0, 2], [21, 23], [38, 42]])
        self.assertEqual((actual["gap_um"], actual["relief_um"], actual["other_um"]), (25, 17, 8))
        self.assertFalse(actual["release_allowed"])
        self.assertEqual(actual, reference_spans(42, [[4, 12, "x"], [29, 38, "y"]],
                                                 [[2, 6], [21, 11], [23, 31]]))

    def test_clearance_across_multiple_intervals(self):
        from copperpact.pcb_cam import reference_spans

        self.assertEqual(reference_spans(31, [], [])["other_um"], 31)
        copper = [[5, 8, "a"], [8, 12, "b"], [14, 21, "b"]]
        actual = reference_spans(31, copper, [[2, 24], [12, 28]])
        self.assertEqual(actual["other"], [[0, 2], [28, 31]])
        self.assertEqual(actual["transitions"], [[8, 8, "a", "b"]])

    def test_invalid_projection(self):
        from copperpact.pcb_cam import reference_spans

        for copper in (None, [[1, 2, " "]], [[0, 9, "a"], [2, 4, "b"]], [[4, 5]]):
            with self.assertRaises(ValueError):
                reference_spans(10, copper, [])
        for relief in ([[1, 1]], [[0, 11]], [[True, 4]], [[-1, 8]], None):
            with self.assertRaises(ValueError):
                reference_spans(10, [], relief)

    def test_registration(self):
        from copperpact.pcb_cam import registration_budget

        out = registration_budget({"a": 18, "b": 16, "c": -1}, 12, 4)
        self.assertEqual(out["outside"], ["c"])
        self.assertEqual(out["boundary"], ["b"])
        self.assertEqual(out["residual_um"]["a"], 2)
        self.assertFalse(out["release_allowed"])
        for args in (({}, 0, 0), ({"t": 1}, 0, -1), ({" ": 0}, 1, 1), ({"x": False}, 1, 2)):
            with self.assertRaises(ValueError):
                registration_budget(*args)
    def test_corridor(self):
        boxes = corridor([[-4, 1, 1, -1]], 1, 3)
        self.assertEqual(boxes, [[-5, -1, 0, 2], [-3, -2, 2, 1]])
        self.assertEqual(boxes, corridor([[1, -1, -4, 1]], 1, 3))
        self.assertEqual(corridor([[5, 7, 5, 10]], 2, 4), [[3, 5, 7, 12]])
        for line in [[], [[0, 1]], [[0, 0, 0, 0]], [[False, 1, 2, 4]], [[0, 0, 100001, 0]]]:
            with self.assertRaises(ValueError):
                corridor(line, 1, 1)

    def test_one_to_one(self):
        spec = {"p": [4, 8, 2], "q": [8, 6, 3]}
        obs = [[7, 6, 4], [5, 7, 2]]
        self.assertEqual(register(spec, obs, 1)["matches"], {"p": 1, "q": 0})
        self.assertFalse(register(spec, obs, 0)["consistent"])
        self.assertFalse(register(spec, obs[:1], 1)["consistent"])
        self.assertFalse(register(spec, obs + obs, 1)["consistent"])
        self.assertFalse(register(spec, obs + [[0, 1, 2]], 1)["consistent"])
        dup = register({"a": [4], "b": [5]}, [[4]], 1)
        self.assertEqual(dup["ambiguous"], ["a", "b"])
        self.assertFalse(dup["matches"])
        with self.assertRaises(ValueError):
            register(spec, [[0]], 1)

    def test_windows(self):
        grid = windows([-50, -40, 50, 40], 2, 3, 10, 10)
        self.assertEqual(grid["boxes"][0], [-40, -30, -20, -5])
        self.assertEqual(grid["boxes"][-1], [20, 5, 40, 30])
        self.assertEqual(grid["coverage"], 0.375)
        self.assertFalse(grid["release_allowed"])
        with self.assertRaises(ValueError):
            windows([0, 0, 2, 2], 2, 2, 1, 0)

    def test_aperture(self):
        item = {"area": 40000, "perimeter": 800}
        for name in ("x", "arbitrary"):
            self.assertEqual(stencil({name: item}, 100, .5)["below"], [])
            self.assertEqual(stencil({name: item}, 101, .5)["below"], [name])
            self.assertFalse(stencil({name: item}, 80, .4)["release_allowed"])
        for bad in (0, False, float("nan"), float("inf"), -1):
            with self.assertRaises(ValueError):
                stencil({"x": dict(item, area=bad)}, 100, .6)

    def test_shift_and_endpoint(self):
        a = [0, 0, 100, 0]
        holes = {"far": [103, 1, 5], "near": [15, 5, 6]}
        self.assertEqual(passage(a, holes, 0, 10)["shift_um"], -4)
        self.assertEqual(passage([100, 0, 0, 0], holes, 0, 10)["shift_um"], 4)
        self.assertEqual(passage(a, {"other": [104, 2, 3]}, 1, 2)["shift_um"], 0)
        result = passage(a, {"one": [45, -4, 3], "two": [70, 4, 3]}, 1, 8)
        self.assertIsNone(result["shift_um"])
        self.assertEqual(result["blockers"], ["one", "two"])
        self.assertFalse(result["release_allowed"])
        with self.assertRaises(ValueError):
            passage(a, {"p": [101, 0, False]}, 1, 2)

    def test_cut_and_registration(self):
        options = dict(offset=8, cut=5, thickness=50, minimum=.55, locked=False)
        def check(radius, dims=None, **overrides):
            return rounded_window(dims or [200, 100], [260, 260], radius, 8,
                                  **dict(options, **overrides))

        rect = check(0)
        self.assertAlmostEqual(rect["ratio"], (190*90)/(560*50))
        self.assertEqual(rect["margin_um"], 17)
        arc = check(37)
        self.assertGreater(arc["ratio"], rect["ratio"])
        self.assertAlmostEqual(arc["area"], check(37, [100, 200])["area"])
        self.assertEqual(arc["path"][0], arc["path"][-1])
        self.assertFalse(arc["release_allowed"])
        for change in (dict(locked=True), dict(offset=25), dict(thickness=95), dict(cut=38)):
            self.assertEqual(check(37, **change)["path"], [])
        with self.assertRaises(ValueError):
            check(10, cut=-1)
