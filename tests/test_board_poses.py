"""Independent coordinates, asymmetric footprint and side transitions."""
from copy import deepcopy
import unittest
from xml.etree import ElementTree

from copperpact.board_plan import plan,verify
from copperpact.board_cam import export_cam,verify_cam
from copperpact.board_view import svg
from tests.test_board_plan import design,part


class OrientationTests(unittest.TestCase):
    def test_quarter_turns_and_bottom_reflection(self):
        expected = {
            "Top": [(1800,4200), (1200,4400), (1000,3800), (1600,3600)],
            "Bottom": [(1000,4200), (1200,3600), (1800,3800), (1600,4400)],
        }
        for side, pins in expected.items():
            for i,(x,y) in enumerate(pins):
                spec = design("bus","A37","B5")
                first = spec["parts"][0]
                first.update(side=side,rotation=90*i,box=[-500,-550,650,600])
                first["pads"][0].update(at=[400,200],size=[400,300],shape="oval")
                before = deepcopy(spec)
                board = plan(spec)
                self.assertEqual(board["pads"][0]["at"],[x,y])
                self.assertEqual(board["pads"][0]["size"],[300,400] if i%2 else [400,300])
                self.assertEqual(board["parts"][0]["rotation"],90*i)
                self.assertEqual(bool(board["vias"]),side=="Bottom")
                self.assertEqual(spec,before)
                if i==1 and side=="Bottom":
                    self.assertEqual(board["parts"][0]["box"],[800,3350,1950,4500])
                    text = svg(board)
                    ElementTree.fromstring(text)
                    self.assertIn("底面 90°",text)
                    self.assertIn('rx="150.0"',text)
                    files = export_cam(board)
                    self.assertIn("bottom.gbp",files)
                    self.assertIn(b"Bottom,90",files["cpl.csv"])
                    self.assertTrue(verify_cam(board,files)["consistent"])
                board["parts"][0]["rotation"] = 90*((i+1)%4)
                with self.assertRaises(ValueError):
                    verify(spec,board)

    def test_turn_unblocks_fixed_origin(self):
        spec = design()
        p = spec["parts"][0]
        p.update(box=[-1250,-350,1250,350],rotations=[0,90])
        result = plan(spec)
        self.assertEqual(result["parts"][0]["rotation"],90)
        self.assertEqual(result["parts"][0]["box"],[1050,2750,1750,5250])
        self.assertEqual(result["parts"][0]["at"],[1400,4000])
        p["rotations"] = [0]
        with self.assertRaises(ValueError):
            plan(spec)

    def test_shorter_rotation_and_renamed_nets(self):
        for n in ("attach","renamed"):
            spec = design(n)
            p = spec["parts"][0]
            p.update(box=[-600,-500,600,500],rotations=[0,180])
            p["pads"][0]["at"] = [-400,0]
            spec["rules"]["widths"] = {n:310}
            board = plan(spec)
            self.assertEqual(board["parts"][0]["rotation"],180)
            self.assertEqual(board["lines"],[[n,1,310,1800,4000,10600,4000]])
            board["lines"][0][2] = 220
            with self.assertRaises(ValueError):
                verify(spec,board)

    def test_two_nets_independent_widths(self):
        spec = design()
        spec["parts"].extend([part("x","local",[1400,2000]),part("y","local",[10600,2000])])
        spec["rules"]["widths"] = {"local":400}
        board = plan(spec)
        self.assertEqual({(p[0],p[2]) for p in board["lines"]},{("main",220),("local",400)})
        for invalid in ({"absent":250},{"local":219},{"local":True},[]):
            spec["rules"]["widths"] = invalid
            with self.assertRaises(ValueError):
                plan(spec)

    def test_bottom_only_and_required_via(self):
        s = design()
        for p in s["parts"]:
            p["side"] = "Bottom"
            p["pads"][0].update(shape="circle",size=[300,300])
        board = plan(s)
        self.assertEqual(board["lines"],[["main",2,220,1400,4000,10600,4000]])
        self.assertEqual(board["vias"],[])
        files = export_cam(board)
        self.assertIn("bottom.gbp",files)
        self.assertNotIn("top.gtp",files)
        self.assertTrue(verify_cam(board,files)["consistent"])
        board["lines"][0][1] = 1
        with self.assertRaises(ValueError):
            verify(s,board)
        s["parts"][0]["side"] = "Top"
        board = plan(s)
        self.assertEqual(len(board["vias"]),1)
        with self.assertRaises(ValueError):
            verify(s,dict(board,vias=[]))
        s["rules"]["bridge"] = None
        with self.assertRaises(ValueError):
            plan(s)

    def test_invalid_pose_and_pth(self):
        for bad in (dict(side="other"),dict(rotation=True),dict(rotation=360),
                    dict(rotations=[]),dict(rotations=[90,90]),dict(rotation=0,rotations=[90])):
            spec = design()
            spec["parts"][0].update(bad)
            with self.assertRaises(ValueError):
                plan(spec)
        spec = design()
        spec["parts"][0] = part("Z","main",[1400,4000],(700,700),350)
        spec["parts"][0]["side"] = "Bottom"
        with self.assertRaises(ValueError):
            plan(spec)
