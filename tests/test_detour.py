"""Hand-drawn lattice layouts. No schematic, component library or editor."""
import unittest

from copperpact.detour import path


EAST, NORTH, WEST, SOUTH = (1, 0), (0, 1), (-1, 0), (0, -1)


class DetourTests(unittest.TestCase):
    def test_straight_anchor_is_not_an_extra_vertex(self):
        for label in (None, (-10, 5), (0, 5), (15, 5)):
            self.assertEqual(path((-10, 5), (15, 5), EAST, EAST, set(), (-10, 5, 15, 5),
                                  through=label), [(-10, 5), (15, 5)])
        self.assertEqual(path((5, 0), (0, 0), WEST, None, set(), (0, 0, 5, 0)),
                         [(5, 0), (0, 0)])

    def test_last_is_the_direction_into_the_target(self):
        start, goal, box = (0, 0), (10, 10), (0, 0, 10, 15)
        self.assertEqual(path(start, goal, EAST, None, set(), box),
                         [start, (10, 0), goal])
        self.assertEqual(path(start, goal, EAST, SOUTH, set(), box),
                         [start, (5, 0), (5, 15), (10, 15), goal])
        # The first turn may not occur right at the pin, even on a clear sheet.
        with self.assertRaises(ValueError):
            path(start, goal, EAST, None, {(5, 0)}, box)
        with self.assertRaises(ValueError):
            path(start, goal, EAST, SOUTH, {(10, 15)}, box)

    def test_boundary_detour_and_rotated_copy(self):
        self.assertEqual(path((0, 0), (20, 0), EAST, EAST, {(10, 0), (10, -5)}, (0, -5, 20, 5)),
                         [(0, 0), (5, 0), (5, 5), (15, 5), (15, 0), (20, 0)])
        self.assertEqual(path((0, 0), (0, 20), NORTH, NORTH, {(0, 10), (5, 10)}, (-5, 0, 5, 20)),
                         [(0, 0), (0, 5), (-5, 5), (-5, 15), (0, 15), (0, 20)])

    def test_equal_cost_choices_are_repeatable(self):
        blocked = {(10, 0), (10, 10), (10, -10)}
        args = (0, 0), (20, 0), EAST, EAST
        box = (0, -10, 20, 10)
        answer = path(*args, blocked, box)
        self.assertIn(answer, [
            [(0, 0), (5, 0), (5, 5), (15, 5), (15, 0), (20, 0)],
            [(0, 0), (5, 0), (5, -5), (15, -5), (15, 0), (20, 0)]
        ])
        self.assertEqual(blocked, {(10, 0), (10, 10), (10, -10)})
        self.assertEqual(path(*args, set(reversed(sorted(blocked))), box), answer)

    def test_label_forces_a_longer_clear_route(self):
        # The direct path would disconnect the label. Each approach must turn
        # at least once, and neither can pass through an adjacent blocked cell.
        route = path((0, 0), (30, 0), EAST, EAST, {(15, 5)}, (0, 0, 30, 10),
                     through=(15, 10))
        self.assertEqual(len(route), 6)
        self.assertEqual(route[0], (0, 0))
        self.assertEqual(route[-1], (30, 0))
        self.assertEqual(route[1][1], 0)
        self.assertEqual(route[-2][1], 0)
        self.assertEqual(route[2][1], 10)
        self.assertEqual(route[3][1], 10)
        self.assertLess(route[2][0], 15)
        self.assertGreater(route[3][0], 15)

    def test_no_repeated_cell_on_a_round_trip_to_a_label(self):
        # The cheap walk uses the left opening twice. A simple path has to
        # return via the remote opening on the right, even though it is longer.
        wall = {(x, 5) for x in range(0, 80, 5) if x not in (15, 75)}
        args = (0, 0), (30, 0), EAST, None, wall, (0, 0, 75, 20)
        self.assertEqual(path(*args, through=(15, 20)),
                         [(0, 0), (15, 0), (15, 20), (75, 20), (75, 0), (30, 0)])
        wall.add((75, 5))
        with self.assertRaises(ValueError):
            path(*args, through=(15, 20))

    def test_no_escape_or_reversal(self):
        for blocked in ({(0, 0)}, {(20, 0)}, {(10, 0), (10, 5)}):
            with self.subTest(blocked=blocked), self.assertRaises(ValueError):
                path((0, 0), (20, 0), EAST, None, blocked, (0, 0, 20, 5))
        for last in (WEST, SOUTH):
            with self.assertRaises(ValueError):
                path((0, 0), (20, 0), EAST, last, set(), (0, 0, 20, 0))
        with self.assertRaises(ValueError):
            path((0, 0), (10, 0), EAST, EAST, set(), (0, 0, 20, 5), through=(15, 0))

    def test_invalid_inputs(self):
        args = dict(start=(0, 0), goal=(15, 5), first=EAST, last=None,
                    blocked={(10, 5)}, box=(0, 0, 15, 10))
        for update in (dict(first=None), dict(first=(1, 1)), dict(first=(True, 0)),
                       dict(last=(0, 0)), dict(last=(2, 0)), dict(start=(1, 0)),
                       dict(goal=(0, 0)), dict(goal=(15, 15)), dict(through=(10, 5)),
                       dict(through=(7, 5)), dict(through=(5, -5)), dict(box=(0, 0, 5)),
                       dict(blocked={(1, 0)})):
            with self.subTest(update=update), self.assertRaises(ValueError):
                path(**(args | update))
