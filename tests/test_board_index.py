"""An external index must keep the designated end pin and all clearances."""

from copy import deepcopy
import unittest

from copperpact.board_index import projected
from copperpact.board_native import _derived
from copperpact.footprint_patch import prepare
from copperpact.ink_output import check_layout
from copperpact.library import EdaError
from tests.test_footprint_patch import head, record, LAYER


class IndexTests(unittest.TestCase):
    def setUp(self):
        self.source = dict(parts=[dict(ref="T7", footprint="row")])
        self.board = dict(unit="um", board=[0, 0, 15000, 12000], vias=[],
                          parts=[dict(ref="T7", at=[7500, 6000], rotation=90)],
                          pads=[dict(ref="T7", pin=key, drill=850, at=[7500,y],
                                     size=[1900,1900], shape=shape)
                                for key,y,shape in (("4",3500,"circle"),("5",6000,"circle"),
                                                    ("6",8500,"rect"))])
        self.index = dict(ref="T7", pin="6", outline="rim", divider="bar", side="+y", rise=420)
        self.settings = dict(width=160, gap=165, mask=40, indexes=[self.index])
        self.frame = [-143,-45,"L",143,-45,143,45,-143,45,-143,-45]
        self.bar = [50,45,"L",50,-45]

    def raw(self, locked=False):
        return (head("FOOTPRINT", "row")+LAYER+
                record("POLY","rim",layerId=3,path=self.frame,width=8,locked=False)+
                record("POLY","bar",layerId=3,path=self.bar,width=8,locked=locked))

    def test_original_gap_failure_and_rotated_marker(self):
        basic = {k:v for k,v in self.settings.items() if k != "indexes"}
        with self.assertRaisesRegex(ValueError, "净距"):
            prepare(self.raw(), self.board, self.source, basic)
        for side, sign in (("+y",-1), ("-y",1)):
            self.index["side"] = side
            raw = self.raw()
            after, plan = prepare(raw, self.board, self.source, self.settings)
            check_layout(self.board, plan)
            self.assertNotEqual(raw, after)
            self.assertEqual(self.raw(), raw)
            self.assertEqual([(c["id"], c["after"]["width"]) for c in plan["changes"]],
                             [("rim",8),("bar",8)])
            mark, = plan["indexes"]
            self.assertEqual(mark["pin"], "6")
            self.assertEqual(mark["strokes"][-2][3:], mark["strokes"][-1][1:3])
            _,x,y,u,v = mark["strokes"][-2]
            self.assertAlmostEqual(v, 8500, places=3)
            self.assertAlmostEqual(u-x, sign*420, places=3)
            self.assertAlmostEqual(v-y, 420, places=3)
            with self.assertRaises(ValueError):
                projected(self.board, plan["changes"][1:], self.settings["indexes"])

    def test_bad_identity_ownership_width_and_motif(self):
        for change in (dict(pin="4"),dict(ref="T8"),dict(divider="rim"),dict(outline="x"),
                       dict(side="y"),dict(rise=True),dict(rise=201),dict(rise=1250)):
            settings = dict(self.settings, indexes=[dict(self.index, **change)])
            with self.subTest(change=change), self.assertRaises(ValueError):
                prepare(self.raw(), self.board, self.source, settings)
        with self.assertRaises(ValueError):
            prepare(self.raw(True), self.board, self.source, self.settings)
        with self.assertRaises(EdaError):
            _derived({"one.esch2":self.raw()}, self.board, self.source, self.settings)
        for bar in ([-50,45,"L",-50,-45],[50,44,"L",50,-45],[50,45,"L",51,-45]):
            self.bar = bar
            with self.assertRaises(ValueError):
                prepare(self.raw(), self.board, self.source, self.settings)

    def test_neighbour_and_edge_clearances_remain_active(self):
        _, plan = prepare(self.raw(), self.board, self.source, self.settings)
        board = deepcopy(self.board)
        board["pads"].append(dict(ref="R5",pin="3",at=[6000,8500],size=[600,400]))
        with self.assertRaisesRegex(ValueError, "相邻"):
            check_layout(board, plan)
        with self.assertRaisesRegex(ValueError, "板边"):
            check_layout(dict(self.board, board=[0,0,8000,9000]), plan)
