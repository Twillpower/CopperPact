"""Unrelated source bounds, unequal divider ratios and independent perturbations."""
from copy import deepcopy
from unittest import TestCase

from copperpact.electrical import assess
from tests.test_transfer import switched


def selected(mux="Y5", prefix="N"):
    spec, design = switched()
    parts = spec["parts"]
    units = design["pages"][0]["groups"][0]["units"]
    transfer = spec["rules"][-1]["transfer"]
    paths = spec["rules"][-1]["paths"]
    parts[mux] = parts.pop("Y5")
    units[units.index("Y5")] = mux
    for pair in (*paths.values(), transfer["primary"], transfer["backup"]):
        pair[:] = [pin.replace("Y5.",mux+".") for pin in pair]
    parts[mux]["pins"].update({"6":"A","7":"B"})
    for index, (nets, resistance) in enumerate([
        (("ONE","A"),2000), (("RET","A"),3000), (("B","TWO"),1000), (("B","RET"),2000)
    ],1):
        ref = prefix+str(index)
        units.append(ref)
        parts[ref] = dict(code="C87", pins={"1":nets[0], "2":nets[1]})
        spec["values"][ref] = dict(unit="ohm",nominal=resistance,initial_ppm=0,drift_ppm=0)
    design["parts"] = deepcopy(parts)
    transfer.update(pre_uv=3250000,backup_uv=3105000,min_margin_uv=30000,selector=dict(
        primary=dict(top=prefix+"1",bottom=prefix+"2",sense=mux+".6",leakage_na=500),
        backup=dict(top=prefix+"3",bottom=prefix+"4",sense=mux+".7",leakage_na=300),
        primary_uv=[3650000,3800000],backup_max_uv=3180000,offset_uv=[35000,64500],
        noise_uv=20000,sense_uv=[1949400,2280600]))
    return spec,design


class Selector(TestCase):
    def test_independent_directions_and_rename(self):
        inputs = selected()
        before = deepcopy(inputs)
        result = assess(*inputs)
        self.assertEqual(before,inputs)
        self.assertEqual(result["status"],"review_required")
        self.assertFalse(result["release_allowed"])
        row = result["checks"][-1]
        self.assertEqual(row,assess(*selected("J112","ZX"))["checks"][-1])
        # Tap gains are 3/5 and 2/3. Leakage shifts the first by 600 µV,
        # the second by 200 µV. Opposite extremes matter in each direction.
        self.assertLessEqual(dict(
            normal_sense_min_uv=2189400,trigger_sense_max_uv=1950600,
            primary_sense_min_uv=1949400,primary_sense_max_uv=2280600,
            backup_sense_min_uv=2069800,backup_sense_max_uv=2120200,
            transfer_min_uv=3050000,backup_min_uv=3030000
        ).items(),row["computed"].items())
        self.assertLessEqual(dict(
            priority_uv=14200,takeover_uv=34700,primary_sense_low_uv=0,
            primary_sense_high_uv=0,backup_sense_low_uv=120400,backup_sense_high_uv=160400,
            transfer_uv=50000,backup_uv=30000,transfer_margin_uv=20000,backup_margin_uv=0
        ).items(),row["margins"].items())

    def test_trigger_reuse_and_minimum_headroom(self):
        for change,failed in [
            (dict(pre_uv=3315000),["takeover_uv"]),
            (dict(pre_uv=3229999),["transfer_margin_uv"]),
            (dict(backup_uv=3104999),["backup_margin_uv"]),
            (dict(backup_uv=3050000),["backup_uv","backup_margin_uv","takeover_uv"]),
            (dict(min_margin_uv=50001),["transfer_margin_uv","backup_margin_uv"]),
            (dict(gap_ns=2401),["transfer_margin_uv"])
        ]:
            with self.subTest(change=change):
                spec,design = selected()
                rule = spec["rules"][-1]["transfer"]
                rule["selector"]["sense_uv"][0] = 1800000
                rule.update(change)
                row = assess(spec,design)["checks"][-1]
                self.assertCountEqual(row["failed"],failed)
                self.assertEqual(row["margins"]["priority_uv"],14200)

    def test_voltage_window_offsets_and_noise(self):
        for changes,failed in [
            (dict(sense_uv=[1949401,2280600]),["primary_sense_low_uv"]),
            (dict(primary_uv=[3650000,3800001]),["primary_sense_high_uv"]),
            (dict(sense_uv=[2070000,2120000]),["primary_sense_low_uv","primary_sense_high_uv",
                                              "backup_sense_low_uv","backup_sense_high_uv"]),
            (dict(primary_uv=[3610000,3800000]),["priority_uv"]),
            (dict(backup_max_uv=3210000),["priority_uv"]),
            (dict(offset_uv=[49201,64500]),["priority_uv"]),
            (dict(offset_uv=[35000,99201]),["takeover_uv"]),
            (dict(noise_uv=54701),["takeover_uv","priority_uv"])
        ]:
            with self.subTest(changes=changes):
                spec,design = selected()
                spec["rules"][-1]["transfer"]["selector"].update(changes)
                self.assertCountEqual(assess(spec,design)["checks"][-1]["failed"],failed)

    def test_independent_tolerances_and_drift(self):
        spec,design = selected()
        for ref in ("N1","N2","N3","N4"):
            spec["values"][ref].update(initial_ppm=4000,drift_ppm=6000)
        row = assess(spec,design)["checks"][-1]
        # Main low uses high upper resistance, backup high uses low upper.
        expected = (3650000-1010)*2970/4990 - (3180000+297)*2020/3010 - 55000
        self.assertAlmostEqual(row["margins"]["priority_uv"],expected,places=5)
        self.assertIn("priority_uv",row["failed"])
        remaining = (3105000-303)*1980/2990 - (3250000+990)*3030/5010 - 84500
        self.assertAlmostEqual(row["margins"]["takeover_uv"],remaining,places=5)
        self.assertGreater(remaining,0)
        spec["values"]["N1"]["drift_ppm"] = 20000
        self.assertIn("takeover_uv",assess(spec,design)["checks"][-1]["failed"])

    def test_unsupported_or_mismatched_network(self):
        for ref,pin,net in [
            ("N1","1","TWO"), ("N2","1","HOLD"), ("N3","2","B"), ("N4","2",None),
            ("Y5","6","B"), ("Y5","6","ONE"), ("Y5","7",None), ("X8","4","A")
        ]:
            with self.subTest(ref=ref,pin=pin,net=net):
                spec,design = selected()
                spec["parts"][ref]["pins"][pin] = net
                design["parts"] = deepcopy(spec["parts"])
                with self.assertRaises(ValueError):
                    assess(spec,design)
        spec,design = selected()
        design["parts"]["N2"]["pins"]["1"] = "HOLD"
        self.assertIn("料号或端点不符 N2",assess(spec,design)["conflicts"])

    def test_invalid_selector_input(self):
        for target,change in [
            ("transfer",dict(primary=["Y5.4","N1.1"])), ("transfer",dict(min_margin_uv=-1)),
            ("selector",dict(primary_uv=[3250000,3800000])), ("selector",dict(backup_max_uv=3104999)),
            ("selector",dict(extra=1)), ("selector",dict(offset_uv=[1000])),
            ("selector",dict(noise_uv=False)), ("primary",dict(top="N3")),
            ("primary",dict(leakage_na=-1)), ("primary",dict(sense="N1.2")),
            ("backup",dict(sense="Y5.6")), ("backup",dict(bottom="N3")),
            ("N4",dict(unit="nF"))
        ]:
            with self.subTest(change=change):
                spec,design = selected()
                transfer = spec["rules"][-1]["transfer"]
                selector = transfer["selector"]
                targets = dict(transfer=transfer,selector=selector,primary=selector["primary"],
                               backup=selector["backup"],N4=spec["values"]["N4"])
                targets[target].update(change)
                with self.assertRaises(ValueError):
                    assess(spec,design)

    def test_voltage_reserve_with_no_selector(self):
        spec,design = switched()
        original = assess(spec,design)["checks"][-1]
        self.assertNotIn("priority_uv",original["margins"])
        self.assertNotIn("transfer_margin_uv",original["margins"])
        spec["rules"][-1]["transfer"]["min_margin_uv"] = 1
        row = assess(spec,design)["checks"][-1]
        self.assertEqual(row["computed"],original["computed"])
        self.assertEqual(row["failed"],["transfer_margin_uv"])
