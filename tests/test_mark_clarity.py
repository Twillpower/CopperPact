"""Use independent centre distances and fixed keepouts to challenge pin ownership."""

from copy import deepcopy
from math import dist, floor
from unittest import TestCase

from copperpact.board_marks import plan_marks


def row(ref="K9", pitch=500, pin="1"):
    board = dict(board=[0, 0, 16000, 11500], parts=[dict(ref=ref, box=[5000, 3500, 10000, 6800])],
                 pads=[dict(ref=ref, pin=str(i+1), at=[5700, 6000-i*pitch],
                            size=[800, 200], net=None) for i in range(3)])
    ink = dict(boxes={}, settings=dict(width=180, gap=170, mask=55,
               marks=[dict(ref=ref, pin=pin, text=pin)]))
    return board, ink


def distances(board, mark):
    x, y, u, v = mark["box"]
    center = (x+u)/2, (y+v)/2
    table = {(p["ref"], p["pin"]): dist(center, p["at"]) for p in board["pads"]}
    distance = table.pop((mark["ref"], mark["pin"]))
    other = min(table, key=table.get)
    return other, table[other]-distance


class MarkClarity(TestCase):
    def test_explicit_option_moves_out_of_the_row_and_preserves_old_layout(self):
        for ref in ("K9", "M102"):
            board, ink = row(ref)
            original, = plan_marks(board, ink, [])
            self.assertEqual(original["box"], [3510, 5190, 4770, 6810])
            self.assertLess(distances(board, original)[1], 100)
            self.assertEqual(set(original), {"ref", "pin", "net", "text", "box", "lines"})
            ink["settings"]["clarity"] = 180
            before = deepcopy((board, ink))
            mark, = plan_marks(board, ink, [])
            self.assertEqual((board, ink), before)
            self.assertEqual(distances(board, mark), ((ref, "2"), 500))
            self.assertEqual(mark["nearest_other"], [ref, "2"])
            self.assertEqual(mark["advantage_um"], 500)
            self.assertGreater(mark["box"][1], board["parts"][0]["box"][3])

    def test_opposite_pin_and_changed_pitch(self):
        for pitch in (400, 675):
            board, ink = row(pitch=pitch, pin="3")
            ink["settings"]["clarity"] = pitch
            mark, = plan_marks(board, ink, [])
            self.assertEqual(distances(board, mark), (("K9", "2"), pitch))
            self.assertEqual(mark["advantage_um"], pitch)
            self.assertLess(mark["box"][3], board["parts"][0]["box"][1])
            # Reverse triangle inequality bounds the margin above by the pad pitch.
            ink["settings"]["clarity"] = pitch+1
            with self.assertRaisesRegex(ValueError, "K9.3"):
                plan_marks(board, ink, [])

    def test_fractional_center_cannot_round_a_shortfall_up_to_the_limit(self):
        board, ink = row()
        board["pads"][0]["net"] = "CTRL.FA"
        ink["settings"]["marks"][0]["text"] = "FA"
        # Two glyphs at this stroke width give an odd box span. Their centre
        # cannot line up exactly with the pin column, so the margin is < 500.
        ink["settings"].update(width=181, clarity=499)
        mark, = plan_marks(board, ink, [])
        self.assertEqual((mark["box"][2]-mark["box"][0]) % 2, 1)
        self.assertTrue(499 < distances(board, mark)[1] < 500)
        self.assertEqual(mark["advantage_um"], 499)
        ink["settings"]["clarity"] = 500
        with self.assertRaisesRegex(ValueError, "K9.1"):
            plan_marks(board, ink, [])

    def test_blocked_corner_needs_more_than_two_strokes_of_slide(self):
        board, ink = row()
        ink["settings"]["clarity"] = 260
        # Only the left strip is free. The mark cannot use the upper outside corner.
        keepouts = [[5000, 6900, 14500, 10000], [1000, 8080, 5000, 10500]]
        mark, = plan_marks(board, ink, keepouts)
        other, delta = distances(board, mark)
        self.assertEqual(list(other), mark["nearest_other"])
        self.assertEqual(floor(delta), mark["advantage_um"])
        self.assertGreaterEqual(delta, 260)
        left, bottom, right, top = mark["box"]
        self.assertLessEqual(right, 4770)
        self.assertLessEqual(top, 7850)
        self.assertGreater((top+bottom)/2, 6000+360)
        with self.assertRaisesRegex(ValueError, "K9.1"):
            plan_marks(board, ink, [[0, 0, 16000, 11500]])

    def test_other_part_and_unconnected_pins_participate(self):
        board, ink = row()
        board["pads"] = board["pads"][:1]
        ink["settings"]["clarity"] = 510
        solo, = plan_marks(board, ink, [])
        self.assertIsNone(solo["advantage_um"])
        self.assertIsNone(solo["nearest_other"])
        board["parts"][0]["box"][1] = 5800
        board["parts"].append(dict(ref="S5", box=[5000, 5200, 6400, 5600]))
        board["pads"].append(dict(ref="S5", pin="1", at=[5700, 5500], size=[800, 200], net=None))
        with self.assertRaisesRegex(ValueError, "K9.1"):
            plan_marks(board, ink, [])

    def test_threshold_is_an_integer_at_least_one_stroke(self):
        board, ink = row()
        for width, request in ((150, 179), (183, 182), (180, True), (180, 180.0),
                               (180, None), (180, 10001), (180, "280")):
            with self.subTest(width=width, request=request), self.assertRaises(ValueError):
                ink["settings"].update(clarity=request, width=width)
                plan_marks(board, ink, [])
