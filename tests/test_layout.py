"""重开后的版面约束。用手写几何覆盖多段线和框的边界。"""

import unittest

from copperpact.eda import EdaError
from copperpact.schematic import verify_layout


def sheet():
    return dict(frames=[[x, 600, 200, 180] for x in (50, 265, 480)],
                texts=[[x, 580, title, 14] for x, title in
                       [(60, "测量接口"), (275, "设流分压"), (490, "电压采样")]],
                wires=[[80, 500, 180, 500, 80, 500, 80, 470],
                       [300, 500, 300, 470], [520, 490, 570, 490]])


class LayoutTests(unittest.TestCase):
    def test_independent_segments(self):
        self.assertEqual(verify_layout(sheet(), "divider"),
                         dict(modules=3, segments=4, max_segment=100, total_length=210))

    def test_frames_and_titles(self):
        for index, frame in [(0, [50, 600, 220, 180]), (1, [265, 600, 200, 430]),
                             (2, [480, 550, 200, 150])]:
            with self.subTest(frame=frame), self.assertRaises(EdaError):
                page = sheet()
                page["frames"][index] = frame
                verify_layout(page, "divider")
        with self.assertRaises(EdaError):
            verify_layout(sheet(), "power")
        with self.assertRaises(EdaError):
            verify_layout(dict(sheet(), texts=[]), "divider")

    def test_long_diagonal_empty_and_cross_border(self):
        for wire in ([80, 500, 181, 500], [80, 500, 85, 505], [80, 500, 80, 500],
                     [220, 500, 300, 500], [80, 500, 90], []):
            with self.subTest(wire=wire), self.assertRaises(EdaError):
                page = sheet()
                page["wires"][0] = wire
                verify_layout(page, "divider")
        with self.assertRaises(EdaError):
            verify_layout(dict(sheet(), wires=sheet()["wires"][1:]), "divider")
