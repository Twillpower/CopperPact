"""Independent numerical checks for the static DC protection contract."""

from copy import deepcopy
from fractions import Fraction
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from copperpact.envelope import assess


def fixture():
    # A 4 mV LSB divided by four across 0.25 ohm gives exactly 4 mA per code.
    return dict(schema="copperpact.envelope.v1", name="Window comparator",
                limits=dict(min_mv=600, max_mv=17600, min_ma=1, max_ma=840, max_mw=7392),
                dac=dict(vref_mv=1024, bits=8, upper_ohm=3000, lower_ohm=1000, shunt_uohm=250000),
                errors=dict(voltage_ppm=100000, current_ppm=50000, set_ppm=250000),
                stages=[dict(mv=8000, ma=800), dict(mv=16000, ma=360)],
                points=[dict(mv=7000, ma=317, max_mv=7199), dict(mv=8400, ma=180)])


class Envelope(unittest.TestCase):
    def test_derating_strict_transition_and_dac_floor(self):
        spec = fixture()
        spec["points"] = [dict(mv=7100, max_mv=7200, ma=608),
                          dict(mv=7100, max_mv=7200, ma=400),
                          dict(mv=610, ma=3), dict(mv=600, ma=841)]
        original = deepcopy(spec)
        report = assess(spec, alternatives=True)
        a, b, c, d = [p["alternatives"] for p in report["points"]]
        self.assertEqual(set(a), {"ma"})
        self.assertEqual(a["ma"]["candidate"]["ma"], 273)
        self.assertEqual(a["ma"]["next_failed"]["ma"], 274)
        self.assertIn("early_ma", a["ma"]["next_failed"]["failed"])
        self.assertEqual(b["max_mv"]["candidate"]["mv"], 7099)
        self.assertEqual(b["max_mv"]["candidate"]["max_mv"], 7199)
        self.assertEqual(b["max_mv"]["next_failed"]["max_mv"], 7200)
        self.assertEqual((c, d), ({}, {}))
        self.assertEqual(spec, original)
        self.assertEqual(report["status"], "rejected")
        spec["limits"]["max_ma"] -= 1
        self.assertFalse(any(p["alternatives"] for p in assess(spec, alternatives=True)["points"]))

    def test_derating_matches_exhaustive_search(self):
        spec = fixture()
        spec["name"] = "independent"
        spec["points"] = [dict(mv=7000, ma=i) for i in range(1, 841)]
        plain = assess(spec)
        best = max(p["ma"] for p in plain["points"] if p["code"])
        self.assertEqual(best, 607)
        spec["points"] = [dict(mv=7000, ma=840)]
        point = assess(spec, alternatives=True)["points"][0]
        self.assertIsNone(point["code"])
        self.assertEqual(point["alternatives"]["ma"]["candidate"], plain["points"][best-1])

    def test_hand_calculated_corners_and_quantization(self):
        spec = fixture()
        original = deepcopy(spec)
        result = assess(spec)
        self.assertEqual(result["status"], "review_required")
        self.assertFalse(result["release_allowed"])
        self.assertTrue(result["hardware_ok"])
        self.assertEqual(result["step_ma"], 4)
        self.assertEqual(result["hardware_max_ma"], 840)
        self.assertEqual(result["hardware_max_mw"], 7392)
        first, second = result["stages"]
        self.assertEqual(first, dict(mv=8000, ma=800, early_mv=7200, early_ma=760,
                                     late_mv=8800, late_ma=840, late_mw=7392, failed=[],
                                     at_limit=["max_ma", "max_mw"]))
        self.assertEqual(second["at_limit"], ["max_mv"])
        self.assertEqual(second["early_ma"], 342)
        self.assertEqual(second["late_mw"], "33264/5")
        a, b = result["points"]
        self.assertEqual((a["stage"], b["stage"]), (1, 2))
        self.assertEqual((a["code"], b["code"]), (79, 45))
        self.assertEqual(a["request_mw"], 2219)
        self.assertEqual(a["max_request_mw"], "2282083/1000")
        self.assertEqual(a["set_upper_ma"], "1585/4")
        self.assertEqual(a["set_margin_ma"], "1455/4")
        self.assertEqual((a["ideal_ma"], a["quantization_ma"], a["worst_ma"]), (316, -1, 395))
        self.assertEqual(a["worst_mw"], "568721/200")
        self.assertEqual(spec, original)
        self.assertEqual(json.loads(json.dumps(result)), result)

    def test_voltage_equalities_and_no_cross_point_maximum(self):
        spec = fixture()
        spec["points"] = [dict(mv=6800, max_mv=7200, ma=317), dict(mv=6800, ma=317),
                          dict(mv=14399, ma=60), dict(mv=14400, ma=60)]
        a, b, c, d = assess(spec)["points"]
        self.assertEqual(a["at_limit"], ["early_mv"])
        self.assertEqual(a["stage"], 2)
        self.assertIsNone(a["code"])
        self.assertIn("early_ma", a["design_failed"])
        self.assertEqual((b["stage"], b["code"]), (1, 79))
        self.assertEqual(c["code"], 15)
        self.assertIsNone(d["stage"])
        self.assertIsNone(d["code"])
        self.assertIn("early_mv", d["at_limit"])
        self.assertEqual(d["failed"], ["overvoltage"])

    def test_current_equality_and_floor_cannot_rescue_a_rating(self):
        spec = fixture()
        spec["points"] = [dict(mv=6800, ma=value) for value in (607, 608, 609)]
        a, b, c = assess(spec)["points"]
        self.assertEqual(a["code"], 151)
        self.assertEqual(b["at_limit"], ["early_ma", "worst_trip"])
        self.assertEqual(b["set_margin_ma"], 0)
        self.assertIsNone(b["code"])
        self.assertIsNone(c["code"])
        spec["stages"][0]["ma"] = 798
        row = assess(spec)["points"][0]
        # 604 mA × 1.25 is still below 758.1 mA, but 607 mA × 1.25 is not.
        self.assertEqual(row["worst_ma"], 755)
        self.assertEqual(row["failed"], ["early_ma"])
        self.assertIsNone(row["code"])

    def test_unused_stage_still_blocks_every_code(self):
        spec = fixture()
        spec["points"] = [dict(mv=1400, ma=48)]
        spec["stages"][1]["ma"] = 401
        result = assess(spec)
        self.assertFalse(result["hardware_ok"])
        self.assertEqual(result["status"], "design_conflict")
        self.assertEqual(result["stages"][1]["failed"], ["max_mw"])
        self.assertEqual(result["points"][0]["failed"], ["hardware"])
        self.assertIsNone(result["points"][0]["code"])
        spec["limits"].update(max_mv=17599, max_ma=839)
        a, b = assess(spec)["stages"]
        self.assertIn("max_ma", a["failed"])
        self.assertIn("max_mv", b["failed"])

    def test_exact_demand_endpoints_and_conflict_priority(self):
        spec = fixture()
        spec["points"] = [dict(mv=8800, ma=840), dict(mv=8000, max_mv=8801, ma=840),
                          dict(mv=599, ma=12), dict(mv=17601, ma=8), dict(mv=800, ma=841)]
        result = assess(spec)
        self.assertEqual(result["status"], "rejected")
        a, b, c, d, e = result["points"]
        self.assertEqual(a["status"], "design_conflict")
        self.assertEqual(a["request_failed"], [])
        self.assertEqual(a["at_limit"], ["max_ma", "max_mw"])
        self.assertEqual(a["margin_mw"], 0)
        self.assertEqual(b["request_failed"], ["max_mw"])
        self.assertEqual(b["margin_mw"], "-21/25")
        self.assertEqual(c["request_failed"], ["min_mv"])
        self.assertEqual(d["request_failed"], ["max_mv"])
        self.assertEqual(e["request_failed"], ["max_ma"])
        self.assertTrue(all(row["code"] is None for row in result["points"]))

    def test_single_stage_and_threshold_resolution(self):
        spec = fixture()
        spec["stages"] = [dict(mv=16000, ma=360)]
        spec["errors"].update(current_ppm=0, voltage_ppm=0, set_ppm=0)
        self.assertEqual(assess(spec)["hardware_max_ma"], 360)
        self.assertEqual(assess(spec)["status"], "review_required")
        spec["errors"]["current_ppm"] = 1
        self.assertEqual(Fraction(assess(spec)["hardware_max_ma"]), Fraction("360.00036"))
        spec["limits"]["max_ma"] = 360
        result = assess(spec)
        self.assertFalse(result["hardware_ok"])
        self.assertEqual(result["stages"][0]["failed"], ["max_ma"])

    def test_no_saturation_or_zero_codes(self):
        spec = fixture()
        spec["points"] = [dict(mv=1100, ma=3), dict(mv=1100, ma=4)]
        a, b = assess(spec)["points"]
        self.assertIsNone(a["code"])
        self.assertIn("dac_range", a["failed"])
        self.assertEqual(b["code"], 1)
        spec["dac"]["shunt_uohm"] = 1000000
        spec["points"] = [dict(mv=1100, ma=255), dict(mv=1100, ma=256)]
        a, b = assess(spec)["points"]
        self.assertEqual(a["code"], 255)
        self.assertIsNone(b["code"])
        self.assertEqual(b["failed"], ["dac_range"])

    def test_dac_inputs_are_effective(self):
        for key, value, step, code in (("vref_mv", 768, 3, 105), ("bits", 9, 2, 158),
                                       ("upper_ohm", 7000, 2, 158), ("lower_ohm", 3000, 8, 39),
                                       ("shunt_uohm", 750000, "4/3", 237)):
            spec = fixture()
            spec["dac"][key] = value
            report = assess(spec)
            self.assertEqual(report["step_ma"], step)
            self.assertEqual(report["points"][0]["code"], code)

    def test_invalid_ranges_and_unknown_fields(self):
        for path, value in [
                (("schema",), "unknown"), (("name",), " "), (("release_allowed",), True),
                (("limits", "min_ma"), 900), (("limits", "max_mw"), -1), (("limits", "max_mv"), 42),
                (("errors", "voltage_ppm"), True), (("errors", "current_ppm"), 1000000),
                (("errors", "set_ppm"), -2), (("dac", "vref_mv"), 1.0), (("dac", "bits"), 33),
                (("dac", "shunt_uohm"), 0), (("dac", "upper_ohm"), "3k"),
                (("dac", "lower_ohm"), 10**12+1), (("dac", "shunt_mohm"), 250),
                (("stages",), []), (("stages", 0, "mv"), 16000), (("stages", 1, "ma"), 800),
                (("points",), [None]), (("points", 0, "max_mv"), 6999),
                (("points", 0, "ma"), 0), (("points", 0, "status"), "ok")]:
            spec = fixture()
            target = spec
            for key in path[:-1]:
                target = target[key]
            target[path[-1]] = value
            with self.subTest(path=path), self.assertRaises(ValueError):
                assess(spec)
        for value in (None, [], {}, "bad"):
            with self.assertRaises(ValueError):
                assess(value)

    def test_rename_and_source_only_execution(self):
        spec = fixture()
        original = assess(spec)
        spec["name"] = "另一项任务"
        renamed = assess(spec)
        self.assertNotEqual(original["input_sha256"], renamed["input_sha256"])
        self.assertEqual(original["points"], renamed["points"])
        self.assertEqual(original["stages"], renamed["stages"])
        with tempfile.TemporaryDirectory() as directory:
            package = Path(directory) / "copperpact"
            package.mkdir()
            for file in ("__init__.py", "contract.py", "envelope.py"):
                shutil.copyfile(Path(__file__).resolve().parents[1] / "copperpact" / file, package / file)
            script = ("import sys,json; from copperpact.envelope import assess; "
                      "print(json.dumps(assess(json.load(sys.stdin))))")
            run = subprocess.run([sys.executable, "-B", "-X", "utf8", "-E", "-S", "-c", script],
                                 input=json.dumps(spec), capture_output=True, encoding="utf8",
                                 cwd=directory, timeout=15)
            self.assertEqual(run.returncode, 0, run.stderr)
            self.assertEqual(json.loads(run.stdout), renamed)
