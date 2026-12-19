import unittest

from copperpact.pcb_cam import corridor, register, stencil, windows


class Cam(unittest.TestCase):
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
