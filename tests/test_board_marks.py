"""Independent placement, stroke and export expectations for board-level pin legends."""
from copy import deepcopy
from unittest import TestCase
from unittest.mock import patch

from copperpact import board_marks as marks, board_native, ink_output
from copperpact.board_silk import _parse
from tests.test_board_native import sample, record


def setup(ref="T7", angle=0):
    board = dict(board=[0, 0, 18000, 16000], parts=[dict(ref=ref, rotation=angle,
                 box=[4000, 4000, 14000, 12000])], pads=[], vias=[])
    for i, net in enumerate(("PORT.L", "PORT.R"), 1):
        board["pads"].append(dict(ref=ref, pin=str(i), at=[6000 if i==1 else 12000, 8000],
                                  size=[1400, 1400], net=net))
    if angle:
        for p in board["pads"]:
            x,y = p["at"]
            p["at"] = [9000-(y-8000),8000+(x-9000)]
    ink = dict(boxes={ref:[3800,3800,14200,12200]}, settings=dict(width=180, gap=170, mask=60,
               marks=[dict(ref=ref, pin="1", text="L"),dict(ref=ref, pin="2", text="R")]))
    return board, ink


class MarkGeometry(TestCase):
    def test_ownership_orientation_and_obstacles(self):
        for ref in ["T7", "X302"]:
            for angle in [0,90]:
                board, ink = setup(ref, angle)
                before = deepcopy((board,ink))
                result = marks.plan_marks(board, ink, [])
                self.assertEqual(before, (board,ink))
                self.assertEqual([m['net'] for m in result], ["PORT.L","PORT.R"])
                for i,m in enumerate(result):
                    l,b,r,t = m["box"]
                    self.assertTrue(r<3800 or l>14200 or t<3800 or b>12200)
                    side = (b+t)/2 < 8000 if angle else (l+r)/2 < 9000
                    self.assertEqual(side, i==0)
                    for w,x,y,u,v in m["lines"]:
                        self.assertTrue(all(l+w/2 <= a <= r-w/2 and b+w/2 <= c <= t-w/2
                                            for a,c in [(x,y),(u,v)]))
                w,x,y,u,v = result[0]["lines"][0]
                self.assertEqual([w,u-x,v-y],[180,0,-1440])
                self.assertNotEqual(marks.plan_marks(board, ink, [result[0]["box"]])[0]["box"],
                                    result[0]["box"])
                board["vias"] = [["N",x,y,700,350]]
                self.assertNotEqual(marks.plan_marks(board, ink, [])[0]["box"], result[0]["box"])
                with self.assertRaises(ValueError):
                    marks.plan_marks(board, ink, [[0,0,18000,16000]])

    def test_binding_errors_and_pin_numbers(self):
        board, ink = setup()
        rows = ink["settings"]["marks"]
        for bad in ([],rows*2,[dict(rows[0],text="R")],[dict(rows[0],text="2")],
                    [dict(rows[0],pin="0")],[dict(rows[0],text="<")],[dict(rows[0],extra=True)]):
            with self.assertRaises(ValueError):
                marks.plan_marks(board, dict(ink, settings=dict(ink["settings"],marks=bad)), [])
        rows[0]["text"]="1"
        self.assertEqual(marks.plan_marks(board,ink,[])[0]["text"],"1")
        board["pads"][1]["at"] = board["pads"][0]["at"]
        with self.assertRaises(ValueError):
            marks.plan_marks(board, ink, [])

    def test_ids_archive_and_reopened_shape(self):
        board, source, raw, read = sample()
        # A single 8 mil vertical stroke at (300,300) mil, clear of the designator.
        line = [203,7620,7620,7620,8636]
        meta = dict(layerId=3, locked=False, netName="", path=[300,300,"L",300,340], width=203/25.4)
        ink = dict(boxes={},marks=[dict(box=[7518,7518,7722,8738],lines=[line])])
        read["marks"] = [["stroke",meta["path"]]]
        # With ink enabled the via above the package moves the designator below it.
        raw = raw.replace(str(3500/25.4).encode(), str(200/25.4).encode())
        read["labels"][0]["y"] = 200/25.4
        raw += record("LAYER","silk",dict(layerId=3,use=True)).encode()

        def check(uid="stroke", row=meta, obs=read):
            return board_native._archive(raw+record("POLY","stroke",row).encode(),"pcb",board,
                source,board_native._components(source,obs,board),obs,"edge",ink=ink,mark_ids=[uid])
        self.assertTrue(check())
        self.assertTrue(check(row=dict(meta,path=[300,340,"L",300,300])))
        for change in (dict(layerId=11),dict(netName="S"),dict(locked=True),dict(width=7),
                       dict(path=[300,300,"L",300,339]),dict(path=[300,300,"L",300,340.01])):
            with self.assertRaises(ValueError):
                check(row=dict(meta,**change))
        with self.assertRaises(ValueError):
            check(uid="wrong")
        with self.assertRaises(ValueError):
            check(obs=dict(read,marks=[["stroke",[300,300,"L",300,341]]]))

    def test_missing_duplicate_wrong_width_and_wrong_endpoint_in_plot(self):
        top = _parse(b"G04 Layer: TopSilkscreenLayer*\n%FSLAX45Y45*%\n%MOMM*%\n"
                     b"%ADD10C,0.180*%\nG75*\nG54D10*\nG01X200000Y300000D02*\n"
                     b"G01X200000Y420000D01*\nM02*", "GTO")
        board, source, _, _ = sample()
        line = [180,2000,3000,2000,4200]
        plan = dict(bindings=source["parts"],changes=[])
        def count(lines):
            mark=dict(lines=lines, ref="D7",pin="1")
            return ink_output.check_changes(board,b"",dict(plan,marks=[mark]))
        with patch.object(ink_output,"_read_layers",return_value={"GTO":top}):
            self.assertEqual(count([line]),1)
            for bad in ([line,line],[[200,*line[1:]]],[[*line[:-1],4100]]):
                with self.assertRaisesRegex(ValueError,"GTO"):
                    count(bad)
