"""Independent board, purchasing list, placement records and assembly drawing."""

from copy import deepcopy
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from copperpact import board_assembly
from copperpact.board_assembly import inspect_assembly


def inputs():
    board = dict(unit="um", board=[0, 0, 12000, 9000], parts=[
        dict(ref="M9", code="L4", mpn="Probe", footprint="mount", assembly="smd",
             package="Flat", manufacturer="合成", at=[4200, 3800], box=[2800, 2400, 6100, 5600], rotation=0),
        dict(ref="B4", code="L5", mpn="Switch", footprint="pins", assembly="pth",
             package="Twin", manufacturer="A,B", at=[9200, 3000], box=[7650, 2120, 10900, 4000], rotation=0),
    ], pads=[
        dict(ref="M9", pin="1", at=[3800, 3500], size=[300, 300], drill=0),
        dict(ref="M9", pin="2", at=[4600, 4100], size=[300, 300], drill=0),
        dict(ref="B4", pin="1", at=[8500, 3000], size=[890, 890], drill=500),
        dict(ref="B4", pin="2", at=[9900, 3000], size=[890, 890], drill=500),
    ])
    bom = ('Designator,Code,Footprint,MPN,Quantity,Assembly,Package,Manufacturer\r\n'
           'B4,L5,pins,Switch,1,pth,Twin,"A,B"\r\n'
           'M9,L4,mount,Probe,1,smd,Flat,合成\r\n')
    cam = {"bom.csv": bom.encode("utf-8-sig"),
           "cpl.csv": b"Designator,Mid X,Mid Y,Layer,Rotation\nM9,4.200,3.800,Top,0\n"}
    ref = dict(schema="copperpact.assembly.v1", source="独立装配图 Rev.3，图 2 与表 7",
               unit="um", tolerance=0, parts=[
                   dict(ref="M9", code="L4", footprint="mount", mpn="Probe", assembly="smd",
                        package="Flat", manufacturer="合成", origin=[4200, 3800], rotation=0,
                        pickup=[0, 0], pin1=[-400, -300]),
                   dict(ref="B4", code="L5", footprint="pins", mpn="Switch", assembly="pth",
                        package="Twin", manufacturer="A,B", origin=[9200, 3000], rotation=0,
                        pickup=None, pin1=[-700, 0]),
               ])
    return board, cam, ref


class AssemblyTests(unittest.TestCase):
    def setUp(self):
        self.board, self.cam, self.ref = inputs()

    def review(self):
        return inspect_assembly(self.board, self.cam, self.ref)

    def rejected(self, check):
        report = self.review()
        self.assertFalse(report["complete"] or report["release_allowed"] or report["consistent"])
        self.assertEqual(report["status"], "rejected")
        self.assertIn(check, {e["check"] for e in report["issues"]})

    def test_unverified_centres_and_partial_reference(self):
        result = inspect_assembly(self.board, self.cam)
        self.assertTrue(result["consistent"])
        self.assertFalse(result["complete"] or result["release_allowed"])
        self.assertEqual(len(result["unverified"]), 2)
        self.assertIsNone(result["reference_sha256"])
        self.assertIn("pickup", result["unverified"][1]["checks"])
        self.assertNotIn("pickup", result["unverified"][0]["checks"])
        self.assertEqual(result["parts"][1]["envelope_center"], [4450, 4000])
        self.assertEqual(result["parts"][1]["cpl"], [4200, 3800])
        self.assertEqual(result["parts"][1]["pin1_offset"], [-400, -300])
        self.ref["parts"].pop()
        partial = self.review()
        self.assertEqual([p["ref"] for p in partial["unverified"]], ["B4"])
        self.assertFalse(partial["complete"])

    def test_external_origin_pin_and_identity(self):
        report = self.review()
        self.assertEqual(report["status"], "review_required")
        self.assertTrue(report["complete"] and report["consistent"])
        self.assertFalse(report["release_allowed"])
        self.assertEqual(report["parts"][1]["expected_pin1"], [3800, 3500])
        self.assertEqual(report["source"], self.ref["source"])
        self.assertEqual(json.loads(json.dumps(report)), report)
        self.assertEqual(inputs(), (self.board, self.cam, self.ref))

    def test_quarter_turns_and_nonzero_pickup(self):
        for angle, pin, opposite, x, y in (
            (0, [3800, 3500], [4600, 4100], "4.300", "4.000"),
            (90, [4500, 3400], [3900, 4200], "4.000", "3.900"),
            (180, [4600, 4100], [3800, 3500], "4.100", "3.600"),
            (270, [3900, 4200], [4500, 3400], "4.400", "3.700"),
        ):
            with self.subTest(angle=angle):
                self.board["parts"][0]["rotation"] = angle
                self.board["pads"][0]["at"], self.board["pads"][1]["at"] = pin, opposite
                self.ref["parts"][0].update(rotation=angle, pickup=[100, 200])
                self.cam["cpl.csv"] = ("Designator,Mid X,Mid Y,Layer,Rotation\n"
                                       f"M9,{x},{y},Top,{angle}\n").encode()
                self.assertTrue(self.review()["complete"])
                no_ref = inspect_assembly(self.board, self.cam)
                self.assertEqual(no_ref["issues"][0]["check"], "cpl.origin")
                self.ref["parts"][0]["pickup"] = [0, 0]
                self.rejected("reference.pickup")

    def test_bottom_poses_from_independent_offsets(self):
        self.board["pads"][0].update(size=[305, 431], shape="oval")
        self.board["pads"][1].update(shape="circle")
        self.board["pads"][2].update(size=[981, 890], shape="oval")
        for angle, pin, opposite, x, y in (
            (0, [4600, 3500], [3800, 4100], "4.100", "4.000"),
            (90, [4500, 4200], [3900, 3400], "4.000", "3.700"),
            (180, [3800, 4100], [4600, 3500], "4.300", "3.600"),
            (270, [3900, 3400], [4500, 4200], "4.400", "3.900"),
        ):
            with self.subTest(angle=angle):
                self.board["parts"][0].update(side="Bottom", rotation=angle)
                self.board["pads"][0]["at"], self.board["pads"][1]["at"] = pin, opposite
                self.ref["parts"][0].update(side="Bottom", rotation=angle, pickup=[100, 200])
                self.cam["cpl.csv"] = ("Designator,Mid X,Mid Y,Layer,Rotation\n"
                                       f"M9,{x},{y},Bottom,{angle}\n").encode()
                report = self.review()
                self.assertTrue(report["complete"])
                self.assertEqual(report["parts"][1]["side"], "Bottom")
                self.assertEqual(report["parts"][1]["expected_pin1"], pin)
                self.board["pads"][0]["at"], self.board["pads"][1]["at"] = opposite, pin
                self.rejected("reference.pin1")
                self.board["pads"][0]["at"], self.board["pads"][1]["at"] = pin, opposite
                self.cam["cpl.csv"] = self.cam["cpl.csv"].replace(b"Bottom", b"Top")
                self.rejected("cpl.layer")

    def test_reference_must_distinguish_sides_even_for_symmetric_offsets(self):
        self.ref["parts"][0]["pin1"][0] = 0
        self.board["pads"][0]["at"][0] = 4200
        self.board["parts"][0]["side"] = "Bottom"
        self.cam["cpl.csv"] = self.cam["cpl.csv"].replace(b"Top", b"Bottom")
        self.rejected("reference.side")
        self.ref["parts"][0]["side"] = "Bottom"
        self.assertTrue(self.review()["complete"])
        screen = inspect_assembly(self.board, self.cam)
        self.assertTrue(screen["consistent"])
        self.assertFalse(screen["complete"])
        self.assertIn("side", screen["unverified"][1]["checks"])
        for obj in (self.board, self.ref):
            for index, value in ((0, "Bot"), (0, 2), (1, "Bottom")):
                with self.subTest(index=index, value=value), self.assertRaisesRegex(ValueError, "装配面"):
                    obj["parts"][index]["side"] = value
                    self.review()
                obj["parts"][index]["side"] = "Top" if index else "Bottom"

    def test_through_hole_rotation_and_pad_contract(self):
        self.board["parts"][1]["rotation"] = 90
        self.ref["parts"][1]["rotation"] = 90
        self.board["parts"][1]["box"] = [8200, 1400, 10200, 4600]
        self.board["pads"][2]["at"], self.board["pads"][3]["at"] = [9200, 2300], [9200, 3700]
        self.assertTrue(self.review()["complete"])
        self.ref["parts"][1]["rotation"] = 270
        self.rejected("reference.rotation")
        for field, value in (("shape", "oval"), ("shape", "ellipse"), ("side", "Top")):
            self.board["pads"][2][field] = value
            with self.assertRaisesRegex(ValueError, "焊盘"):
                self.review()
            del self.board["pads"][2][field]

    def test_radial_tolerance_and_wrong_pin(self):
        self.ref["tolerance"] = 5
        self.board["pads"][0]["at"] = [3803, 3504]
        self.assertTrue(self.review()["complete"])
        self.board["pads"][0]["at"] = [3804, 3504]
        self.rejected("reference.pin1")
        self.board["pads"][0]["pin"], self.board["pads"][1]["pin"] = "2", "1"
        self.rejected("reference.pin1")
        self.ref["tolerance"] = 1000
        self.rejected("reference.ambiguous_pin1")

    def test_wrong_side_and_offset_cancellation(self):
        self.board["parts"][0]["layer"] = 2
        self.rejected("geometry.layer")
        del self.board["parts"][0]["layer"]
        self.ref["tolerance"] = 10
        self.board["parts"][0]["at"][1] += 8
        self.board["pads"][0]["at"][1] -= 8
        self.rejected("reference.pin1_offset")
        self.cam["cpl.csv"] = self.cam["cpl.csv"].replace(b"3.800", b"3.792")
        self.rejected("reference.pickup_offset")

    def test_non_machine_parts_only(self):
        self.board["parts"].pop(0)
        self.board["pads"] = self.board["pads"][2:]
        self.cam["bom.csv"] = b"\n".join(self.cam["bom.csv"].splitlines()[:2])
        self.cam["cpl.csv"] = self.cam["cpl.csv"].splitlines()[0]
        self.rejected("reference.present_on_board")
        self.ref["parts"].pop(0)
        self.assertTrue(self.review()["complete"])
        invalid = deepcopy(self.ref)
        invalid["parts"][0]["pickup"] = [0, 0]
        with self.assertRaisesRegex(ValueError, "通孔"):
            inspect_assembly(self.board, self.cam, invalid)

    def test_matching_changes_do_not_supply_their_own_expectations(self):
        self.cam["bom.csv"] = self.cam["bom.csv"].replace(b"Probe", b"Coil")
        self.board["parts"][0]["mpn"] = "Coil"
        self.rejected("reference.mpn")
        self.cam["cpl.csv"] = self.cam["cpl.csv"].replace(b"4.200", b"4.250")
        self.board["parts"][0]["at"][0] += 50
        self.board["pads"][0]["at"][0] += 50
        self.rejected("reference.origin")
        self.rejected("reference.pin1")
        self.rejected("reference.pickup")

    def test_reject_changed_tables(self):
        for file, old, new, check in (
            ("bom.csv", b"B4,L5", b"B3,L5", "bom.present"),
            ("bom.csv", b"Probe,1", b"Probe,2", "bom.quantity"),
            ("bom.csv", b"L4", b"L5", "bom.code"),
            ("bom.csv", b"mount", b"pins", "bom.footprint"),
            ("bom.csv", b"Flat", b"Fake", "bom.package"),
            ("bom.csv", b"A,B", b"A", "bom.manufacturer"),
            ("bom.csv", b"pth", b"smd", "bom.assembly"),
            ("cpl.csv", b"Top", b"Bot", "cpl.layer"),
            ("cpl.csv", b"Top,0", b"Top,90", "cpl.rotation"),
            ("cpl.csv", b"M9", b"B4", "cpl.present"),
            ("cpl.csv", b"M9,4.200,3.800,Top,0\n", b"", "cpl.present"),
            ("cpl.csv", b"4.200", b"8.000", "cpl.outside"),
        ):
            with self.subTest(check=check):
                self.cam = inputs()[1]
                self.cam[file] = self.cam[file].replace(old, new)
                self.rejected(check)

    def test_bad_geometry_and_ambiguous_inputs(self):
        self.board["pads"][0]["at"][0] = 2850
        self.rejected("geometry.pad.1")
        self.board["pads"][1]["drill"] = 40
        self.rejected("geometry.drill.2")
        self.board["pads"].pop(0)
        self.rejected("geometry.pin1")
        for key, value in (("source", " "), ("tolerance", True), ("unit", "mm"),
                           ("parts", self.ref["parts"] * 2), ("release_allowed", True)):
            with self.subTest(key=key), self.assertRaises(ValueError):
                inspect_assembly(self.board, self.cam, {**self.ref, key: value})
        for table in (b"", b"duplicate,header", self.cam["cpl.csv"] + b"M9,4.2,3.8,Top,0\n",
                      self.cam["cpl.csv"].replace(b"4.200", b"4.20001")):
            with self.assertRaisesRegex(ValueError, "cpl.csv"):
                inspect_assembly(self.board, {**self.cam, "cpl.csv": table})

    def test_renamed_and_isolated(self):
        self.board["parts"][0]["ref"] = self.ref["parts"][0]["ref"] = "Q85"
        for obj in (self.board, self.ref):
            obj["parts"][0].update(side="Bottom", rotation=90)
        self.board["pads"][0]["at"], self.board["pads"][1]["at"] = [4500, 4200], [3900, 3400]
        for pad in self.board["pads"][:2]:
            pad["ref"] = "Q85"
        self.cam = {k: v.replace(b"M9", b"Q85") for k, v in self.cam.items()}
        self.cam["cpl.csv"] = self.cam["cpl.csv"].replace(b"Top,0", b"Bottom,90")
        renamed = self.review()
        self.assertTrue(renamed["complete"])
        with tempfile.TemporaryDirectory() as tmp:
            package = Path(tmp, "copperpact")
            package.mkdir()
            for name in ("__init__.py", "board_assembly.py", "contract.py"):
                shutil.copyfile(Path(board_assembly.__file__).parent / name, package / name)
            program = ("import json, sys; from copperpact.board_assembly import inspect_assembly; "
                       "b,c,r=json.load(sys.stdin); print(json.dumps(inspect_assembly(b,"
                       "{k:bytes(v) for k,v in c.items()},r)))")
            payload = json.dumps([self.board, {k: list(v) for k, v in self.cam.items()}, self.ref])
            run = subprocess.run([sys.executable, "-B", "-X", "utf8", "-E", "-S", "-c", program],
                                 cwd=tmp, input=payload, text=True, capture_output=True, timeout=15)
            self.assertEqual(run.returncode, 0, run.stderr)
            self.assertEqual(json.loads(run.stdout), renamed)
