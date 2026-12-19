"""Synthetic tests for directly connected capacitance and ramp limits."""
from copy import deepcopy
from unittest import TestCase

from copperpact.electrical import assess


def build(rail="BUS", ground="COMMON"):
    parts = {}
    values = {}
    for name, unit, nominal in [("F3", "nF", 1000), ("D5", "nF", 200), ("X4", "ohm", 10)]:
        parts[name] = dict(code="C21", pins={"1": ground, "2": rail})
        values[name] = dict(unit=unit, nominal=nominal, initial_ppm=90000, drift_ppm=10000)
    parts["B8"] = dict(code="C98", pins={"1": rail, "2": ground, "3": None})
    rule = dict(id="slope", source="synthetic", kind="cap_bank", rail=rail, **{"return": ground},
                supply_pin="B8.1", return_pin="B8.2", local=["F3"], remote=["D5"], shunts=["X4"],
                derating_ppm=200000, min_local_nf=720, max_total_nf=1320,
                startup=dict(slew_v_s=250, load_ua=70, limit_ua=400))
    spec = dict(schema="copperpact.electrical.v1", project_id="cap", parts=parts,
                values=values, rules=[rule], pending=[])
    design = dict(schema="copperpact.folio.v1", project_id="cap", parts=deepcopy(parts),
                  links=[], name="Bank", pages=[dict(name="Driver", groups=[dict(title="DC", units=list(parts))])])
    return spec, design, rule


class Capacitance(TestCase):
    def test_equal_limits_with_distinct_units_and_networks(self):
        for names in [("FAST", "SLOW"), ("NEXT", "RETURN")]:
            spec, design, _ = build(*names)
            result = assess(spec, design)
            self.assertEqual(result["status"], "review_required")
            self.assertFalse(result["release_allowed"])
            check = result["checks"][0]
            self.assertEqual(check["computed"], dict(local_min_nf=720, total_max_nf=1320,
                                                    charge_ua=330, startup_ua=400))
            self.assertEqual(set(check["margins"].values()), {0})

    def test_each_bound_independently_rejects(self):
        for key, value, expected in [("derating_ppm", 200001, "local_nf"),
                                     ("max_total_nf", 1319, "total_nf"),
                                     ("load_ua", 71, "startup_ua"), ("slew_v_s", 251, "startup_ua")]:
            with self.subTest(key=key):
                spec, design, rule = build()
                (rule if key in rule else rule["startup"])[key] = value
                result = assess(spec, design)
                self.assertEqual(result["status"], "rejected")
                self.assertEqual(result["checks"][0]["failed"], [expected])

    def test_direct_path_power_can_fail_at_allowed_current(self):
        spec, design, rule = build()
        start = rule["startup"]
        start["source_uv"] = 5000000
        with self.assertRaises(ValueError):
            assess(spec, design)
        start["limit_mw"] = 1
        result = assess(spec, design)["checks"][0]
        self.assertEqual(result["computed"]["startup_mw"], 2)
        self.assertEqual(result["failed"], ["startup_mw"])
        start["limit_mw"] = 2
        self.assertFalse(assess(spec, design)["conflicts"])

    def test_coverage_and_types(self):
        for key, value in [("remote", ["X4"]), ("shunts", ["D5"]), ("local", ["D5"]),
                           ("supply_pin", "B8.2"), ("return_pin", "X4.1"), ("return_pin", "B8.3"),
                           ("derating_ppm", True), ("local", ["F3", "X4"]), ("remote", ["F9"]),
                           ("startup", dict(slew_v_s=0, load_ua=0, limit_ua=1))]:
            with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                spec, design, rule = build()
                rule[key] = value
                assess(spec, design)

    def test_no_silent_exclusions(self):
        for key in ("remote", "shunts"):
            spec, design, rule = build()
            del rule[key]
            with self.assertRaises(ValueError):
                assess(spec, design)
        spec, design, rule = build()
        del spec["values"]["D5"]
        with self.assertRaises(ValueError):
            assess(spec, design)

    def test_changed_value_and_connection(self):
        spec, design, rule = build()
        spec["values"]["D5"]["nominal"] = 250
        self.assertEqual(assess(spec, design)["checks"][0]["failed"], ["total_nf", "startup_ua"])
        design["parts"]["F3"]["pins"]["1"] = "BUS"
        self.assertTrue(any("F3" in c for c in assess(spec, design)["conflicts"]))

    def test_only_requested_limits_reported(self):
        spec, design, rule = build()
        start = rule.pop("startup")
        self.assertNotIn("startup_ua", assess(spec, design)["checks"][0]["margins"])
        del rule["max_total_nf"]
        with self.assertRaises(ValueError):
            assess(spec, design)
        rule["startup"] = start
        self.assertNotIn("total_nf", assess(spec, design)["checks"][0]["margins"])
