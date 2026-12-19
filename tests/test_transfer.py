"""Switching-gap tests use a synthetic two-source path and independent limits."""
from copy import deepcopy
from unittest import TestCase

from copperpact.electrical import assess
from tests.test_power_budget import fixture


def switched():
    spec, design = fixture()
    parts = spec["parts"]
    parts["Y5"]["pins"].update({"4":"ONE", "5":"TWO"})
    for name, nets in [("F1",["ONE","RET"]),("F2",["TWO","RET"]),("B5",["HOLD","RET"])]:
        parts[name] = dict(code="C87", pins={"1":nets[0], "2":nets[1]})
        design["pages"][0]["groups"][0]["units"].append(name)
    design["parts"] = deepcopy(parts)
    spec["values"]["B5"] = dict(unit="nF", nominal=12500, initial_ppm=0, drift_ppm=0)
    spec["rules"][-1]["transfer"] = dict(primary=["Y5.4","F1.1"], backup=["F2.1","Y5.5"],
        pre_uv=3200000, backup_uv=3100000, minimum_uv=3000000,
        path_uohm=100000, current_ma=500, capacitors=["B5"], derating_ppm=200000,
        gap_ns=2000, esr_uohm=50000, reserve_uv=25000)
    return spec, design


class Transfer(TestCase):
    def test_boundary_and_gap_independent_of_energy(self):
        spec, design = switched()
        r = assess(spec, design)
        self.assertFalse(r["conflicts"])
        actual = r["checks"][-1]["computed"]
        self.assertEqual(actual["buffer_nf"], 10000)
        self.assertEqual(actual["gap_drop_uv"], 100000)
        self.assertEqual(actual["transfer_min_uv"], 3000000)
        self.assertEqual(actual["backup_min_uv"], 3025000)
        for key, value, code in (("gap_ns",2001,"transfer_uv"), ("backup_uv",3074999,"backup_uv"),
                                 ("current_ma",499,"current_budget_mw"), ("reserve_uv",25001,"transfer_uv")):
            trial = deepcopy(spec)
            trial["rules"][-1]["transfer"][key] = value
            self.assertIn(code, assess(trial,design)["checks"][-1]["failed"])

    def test_wrong_sources_and_buffer(self):
        for change in (dict(backup=["F1.1","Y5.4"]),dict(primary=["Y5.5","F1.1"]),
                       dict(primary=["F1.1","F2.1"]),dict(capacitors=["T8"]),
                       dict(capacitors=["B5","B5"]),dict(gap_ns=0),dict(esr_uohm=True)):
            spec, design = switched()
            spec["rules"][-1]["transfer"].update(change)
            with self.assertRaises(ValueError):
                assess(spec, design)
