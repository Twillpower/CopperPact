"""Default-size text, flag silhouettes and wire anchors on synthetic grids."""
import unittest

from copperpact.lettering import advance
from copperpact.placement import attributes, pins_at, text_width
from copperpact.tracks import Board, flag_box, label_box, segment


class LetteringTests(unittest.TestCase):
    def test_round_once_and_allow_for_wide_letters(self):
        self.assertLess(text_width("i.i.i"), text_width("12345"))
        self.assertLess(text_width("12345"), text_width("WWWWW"))
        self.assertGreaterEqual(text_width("电流"), 15)
        self.assertEqual(text_width("e\u0301"), text_width("e"))
        for value in ("CH_A", "容差", "75kΩ", "I.E", "100mV"):
            self.assertEqual(text_width(value)%5, 0)
            self.assertTrue(advance(value) <= text_width(value) < advance(value)+5)

    def test_below_body_preserves_both_baselines_on_reopen(self):
        part = dict(at=[100,100], ref="Y9", rotation=0, label_side="below",
                    pins=["A","B"], binding=dict(name="X-75"))
        shape = dict(body=[-12,-7,12,7], pins=[[-20,0,"left"],[20,0,"right"]])
        pins = list(pins_at(part,shape))
        top, bottom = attributes(part,shape)
        self.assertLess(top[1]+9,93)
        self.assertLess(bottom[1]+9,top[1])
        first = Board(dict(box=[0,220,300,220]))
        first.reserve(part,shape,pins)
        reopened = Board(dict(box=[0,220,300,220]))
        reopened.reserve(part,shape,pins,anchors=[top,bottom])
        self.assertEqual(first.ink, reopened.ink)
        self.assertTrue(first.ink.isdisjoint(first.symbols))
        with self.assertRaisesRegex(ValueError,"标注重叠"):
            Board(dict(box=[0,220,300,220])).reserve(part,shape,pins,anchors=[top,[100,95]])

    def test_ground_tip_and_power_stem_are_distinct_from_the_name(self):
        ground = flag_box(90,90,30,"AnalogGround")
        self.assertTrue({(90,70),(80,80),(100,80),(95,75)} <= ground)
        self.assertTrue({(95,70),(100,85),(90,90)}.isdisjoint(ground))
        power = flag_box(90,90,40,"Power")
        self.assertIn((110,105),power)
        self.assertNotIn((110,95),power)
        self.assertNotIn((90,90),power)

    def test_flag_cannot_cover_an_existing_line_at_the_triangle_tip(self):
        board = Board(dict(box=[0,200,240,200]))
        board.lines.add((100,65))
        board.stub("RETURN",((100,100),(0,-1)),"AnalogGround")
        self.assertFalse(board.routes[0]["flag"])
        self.assertTrue(board.ink.isdisjoint(board.lines))

    def test_net_name_stays_off_a_tap_and_an_unrelated_crossing(self):
        board = Board(dict(box=[0,200,240,200]))
        track = segment((20,100),(210,100))
        board.lines.add((140,100))
        taps = {(105,100)}
        _, (x,y,angle) = board.label("SENSE",[track],taps)
        self.assertEqual((y,angle),(100,0))
        self.assertFalse(set(segment((x,y),(x+text_width("SENSE"),y))) & (taps|board.lines))

    def test_short_elbow_prefers_a_clear_vertical_span(self):
        board = Board(dict(box=[0,200,240,200]))
        track = segment((80,30),(80,120)) + segment((80,120),(95,120))[1:]
        _, (x,y,angle) = board.label("BRANCH",[track],set())
        self.assertEqual((x,angle),(80,90))
        self.assertLess(y+text_width("BRANCH"),120)
        self.assertEqual(board.ink,label_box(x,y,text_width("BRANCH"),angle))
        self.assertTrue(board.ink.isdisjoint(track))
