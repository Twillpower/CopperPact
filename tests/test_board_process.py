"""Fabrication measurements use unrounded plots, with a separate assembly reference."""
from copy import deepcopy
from io import BytesIO
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from copperpact.board_process import _flash, _measure, profile, review
from tests.test_board_layers import records
from tests.test_board_silk import layer
from tests.test_board_native import record
from copperpact.board_cam import export_cam


def sample():
    board, layers = records()
    board["board"] = [0,0,6500,4300]
    board["parts"] = []
    for i,p in enumerate(board["pads"]):
        x,y = p["at"]
        p.update(pin="1",net="trace")
        board["parts"].append(dict(ref=p["ref"],code=str(i),mpn="model",package="flat",
                                   manufacturer="Synthetic",footprint="rect",rotation=0,at=p["at"],
                                   box=[x-600,y-600,x+600,y+600],assembly="pth" if i else "smd"))
    pcb = record("DOCHEAD",None,dict(docType="PCB",uuid="b"))
    for i,p in enumerate(board["parts"]):
        pcb += record("ATTR",str(i), dict(key="Designator",value=p["ref"],valueVisible=True,
                                          fontSize=45,strokeWidth=8,layerId=3))
    layers.update(GTO=layer("TopSilkscreenLayer","%ADD10C,0.16*%","G01X100000Y380000D02*\nG01X300000Y380000D01*"),
                  GBO=layer("BottomSilkscreenLayer","%ADD10C,0.16*%",""),
                  GKO=layer("BoardOutlineLayer","%ADD10C,0.1*%",
                            "G01X0Y0D02*\nG01X650000Y0D01*\nG01X650000Y430000D01*\n"
                            "G01X0Y430000D01*\nG01X0Y0D01*"))
    layers["DRL"] = (b";TYPE=PLATED\n;Layer: PTH_Through\nM48\nMETRIC,LZ,0000.00000\nT01C0.60002\n"
                     b"T02C0.30000\n%\nG05\nG90\nT01\nX4.1Y1.3\nT02\nX2.0Y1.3\nM30")
    return board,layers,pcb.encode()


def packed(layers):
    out = BytesIO()
    with ZipFile(out, "w") as z:
        for k,v in layers.items():
            z.writestr("Drill_PTH_Through.DRL" if k=="DRL" else "plane."+k,v)
    return out.getvalue()


class FabricationTests(unittest.TestCase):
    def test_detached_artwork_rechecks_top_only(self):
        from copperpact.board_artwork import alternative
        from tests.test_board_legend import fixture
        board,layers = fixture("H2")
        layers["GKO"] = layers["GKO"].replace(b"C,0.1*",b"C,0.1016*")
        board.update(rules={"mask":50}, lines=[], vias=[])
        board["parts"][0].update(at=[6500,6000],code="part",mpn="isolated",assembly="smd",
                                  rotation=0,footprint="flat",manufacturer="Synthetic",package="twin")
        for pad in board["pads"]:
            pad["net"] = "contact"
        for ext,name in (("GTL",b"TopLayer"),("GTP",b"TopPasteMaskLayer")):
            layers[ext] = layers["GTS"].replace(b"TopSolderMaskLayer",name).replace(b"0.9X1.1",b"0.8X1.0")
        gerber = packed(layers)
        cam = export_cam(board)
        original = review(board,gerber,b"",cam,"jlc-green-1oz")
        self.assertIn("silk",original["failed"])
        with TemporaryDirectory() as tmp:
            dest = Path(tmp)/"separate"
            args = dest,board,gerber,cam,"jlc-green-1oz",None,"a"*64,original
            result = alternative(*args)
            self.assertEqual(result["failed"],[])
            self.assertFalse(result["release_allowed"])
            self.assertEqual({f.name for f in dest.iterdir()}, {"comparison.svg","candidate.GTO","report.json"})
            self.assertNotEqual((dest/"candidate.GTO").read_bytes(),layers["GTO"])
            with self.assertRaises(ValueError):
                alternative(*args)

    def test_decimal_holes_and_widths(self):
        board,layers,pcb = sample()
        before = deepcopy(board)
        report = review(board, packed(layers), pcb, export_cam(board), "jlc-green-1oz")
        self.assertEqual(report["failed"], ["pth_ring"])
        self.assertEqual(report["checks"]["pth_ring"]["measured"], 199.99)
        self.assertTrue(report["mask_exact"] and report["mask_within_limits"])
        self.assertFalse(report["assembly"]["complete"] or report["release_allowed"])
        self.assertEqual(board,before)
        stricter = profile("jlc-green-1oz")
        stricter["minimum"]["pth_ring"] = 190
        self.assertEqual(review(board, packed(layers), pcb, export_cam(board), stricter)["status"],
                         "review_required")
        layers["GTL"] = layers["GTL"].replace(b"0.23", b"0.22951")
        layers["GTP"] = layers["GTP"].replace(b"120000", b"120049")
        measured = review(board, packed(layers), pcb, export_cam(board), stricter)
        self.assertEqual(measured["failed"], ["line_error","paste_error"])
        self.assertEqual(measured["checks"]["paste_error"]["measured"],.49)

    def test_different_process_and_lateral_shift(self):
        board,layers,pcb = sample()
        rules = profile("jlc-green-1oz")
        layers["GTS"] = layers["GTS"].replace(b"0.56X0.86",b"0.5616X0.8616")
        def audit():
            return review(board,packed(layers),pcb,export_cam(board),rules)
        result = audit()
        self.assertFalse(result["mask_exact"])
        self.assertTrue(result["mask_within_limits"])
        self.assertEqual(result["checks"]["mask_delta"]["measured"],.8)
        rules["mask_budget_nm"] = 799
        self.assertIn("mask_delta",audit()["failed"])
        rules["mask_budget_nm"] = 1000
        layers["GTS"] = layers["GTS"].replace(b"120000",b"120030")
        self.assertIn("mask_delta",audit()["failed"])
        rules["stencil"] = 900
        self.assertIn("area_ratio",audit()["failed"])
        rules["minimum"]["line"] = False
        with self.assertRaises(ValueError):
            audit()

    def test_corner_clearance_and_web(self):
        aperture = _flash("a",None,[0,0],("rect",1100,1100,100))
        sharp = _flash("b",None,[0,0],("rect",1000,1000,0))
        self.assertAlmostEqual(aperture.covers(sharp), 100-50*2**.5)
        clipped = _flash("c",None,[0,0],("rect",1100,1100,250))
        self.assertLess(clipped.covers(sharp),0)
        shifted = _flash("d",None,[1200,0],("rect",1100,1100,110))
        self.assertAlmostEqual(aperture.gap(shifted),100)
        self.assertAlmostEqual(shifted.gap(aperture),100)

    def test_missing_text_and_wrong_layer(self):
        board,layers,pcb = sample()
        report = review(board,packed(layers),pcb.replace(b"Designator",b"Other"),
                        export_cam(board),"jlc-green-1oz")
        self.assertIn("designators",report["failed"])
        del layers["GTO"]
        report = review(board,packed(layers),pcb,export_cam(board),"jlc-green-1oz")
        self.assertIn("silk",report["failed"])

    def test_foreign_net_trace(self):
        board,layers,_ = sample()
        board["lines"][0][0] = "wrong"
        values,_,_ = _measure(board,packed(layers),profile("jlc-green-1oz"))
        self.assertLess(values["mask_track"][0],0)
        self.assertLess(values["clearance"][0],0)
