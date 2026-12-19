from copy import deepcopy
from unittest import TestCase

from copperpact.electrical import assess
from tests.test_reserve import make


def build(cpu="H1"):
    spec, design, reserve = make()
    parts = spec["parts"]
    hold = spec["rules"][-1]
    hold["paths"]["fault"][0] = "M3.4"
    hold["transfer"]["status_pin"] = "Y5.3"
    parts["Y5"]["pins"]["3"] = "RAW"
    parts["P5"]["pins"] = {"1":"ONE", "2":"RET"}
    parts["M4"]["pins"] = {"1":"RAW", "2":"OK", "3":"TEST"}

    def add(ref, nodes, unit=None, value=0):
        design["pages"][0]["groups"][0]["units"].append(ref)
        parts[ref] = dict(code="C11", pins={str(i):n for i,n in enumerate(nodes.split(), 1)})
        if unit:
            spec["values"][ref] = dict(unit=unit, nominal=value, initial_ppm=0, drift_ppm=0)

    add(cpu, "HOLD RET TRIP OK DISCONNECT PULSE")
    add("J2", "TRIP RET DISCONNECT")
    add("W1", "LOAD SENSE PULSE")
    add("P3", "CELL LOAD", "ohm", 10)
    add("P4", "SENSE RET", "mohm", 100)
    design["parts"] = deepcopy(parts)
    suffix = "M4.3 M3.3 M3.4 X8.1".split()
    reserve["warning"] = {
        "status": ["Y5.3","M4.1",*suffix], "permit": [cpu+".4","M4.2",*suffix],
        "supply":"M3.1", "return":"M3.2", "bleed":"P5", "capacitance_nf":1,
        "residual_ua":0, "threshold_uv":3200000, "delay_us":1, "rearm_us":[950,1200]}
    reserve["qualification"] = dict(
        controller=[cpu+"."+k for k in "123"], clamp=["J2.1","J2.2","J2.3"],
        test_start_uv=3550000,
        load=dict(switch=["W1.1","W1.2","W1.3"], resistors=["P3"], shunt="P4",
                  extra_uohm=[0,50000],resistor_limit_uw=1500000),
        proof=dict(before_uv=3570000,loaded_uv=3545000,after_uv=3550000,error_uv=200,
                   load_uohm=[10100000,10150000],current_ua=[347000,360000],leak_ua=50,
                   duration_us=[990,1010],recovery_us=20,age_us=2000,max_age_us=3000,
                   isolated=True,valid=True),
        restart=dict(stable_us=500,proof_us=1100,proof_max_age_us=3000,
                     events=[[0,"loss"],[1,"inhibit"],[90,"restore"],[900,"off"],[2500,"proof"],
                             [3900,"release"],[4000,"request"],[4500,"run"]]))
    return spec, design, reserve


class Qualification(TestCase):
    def test_scoped_restart(self):
        spec, design, _ = build()
        snapshot = deepcopy(spec)
        report = assess(spec, design)
        self.assertEqual(report["status"], "review_required", report["conflicts"])
        self.assertEqual(spec, snapshot)
        self.assertEqual(report["checks"], assess(*build("LOG7")[:2])["checks"])
        row = report["checks"][-1]["computed"]
        self.assertEqual(row["age_us"], 2000)
        self.assertGreater(row["ready_s"],row["to_floor_s"])
        self.assertEqual(row["test_load_min_uohm"],10100000)
        self.assertFalse(report["release_allowed"])

    def test_joint_limits(self):
        for target, key, bad in [
                ("proof","valid",False), ("proof","isolated",False), ("proof","age_us",1900),
                ("proof","before_uv",3540000), ("proof","load_uohm",[10101000,10150000]),
                ("load","extra_uohm",[0,60000]), ("load","resistor_limit_uw",1400000),
                ("restart","proof_us",1020), ("restart","proof_max_age_us",3100),
                ("restart","stable_us",1400), ("warning","capacitance_nf",30),
                ("warning","rearm_us",[900,1200]), ("warning","rearm_us",[950,1401])]:
            with self.subTest(target=target,key=key):
                spec, design, reserve = build()
                section = reserve if target=="warning" else reserve["qualification"]
                section[target][key] = bad
                self.assertEqual(assess(spec,design)["status"], "rejected")

    def test_miswiring_even_if_both_ledgers_agree(self):
        for ref,pin,net in [("M3","3","RAW"),("M4","2","CELL"),("P3","1","ONE"),
                            ("J2","2","HOLD"),("P4","2","CELL"),("H1","3","RAW"),
                            ("W1","3","HOLD")]:
            with self.subTest(ref=ref), self.assertRaises(ValueError):
                spec, design, _ = build()
                for ledger in (spec,design):
                    ledger["parts"][ref]["pins"][pin] = net
                assess(spec, design)

    def test_extra_timing_capacitor(self):
        spec, design, _ = make()
        seq = next(r for r in spec["rules"] if r["kind"]=="sequence")
        for ledger in (spec,design):
            ledger["parts"]["T2"] = deepcopy(spec["parts"]["T9"])
        spec["values"]["T2"] = deepcopy(spec["values"]["T9"])
        seq["parallel"] = {"T9":["T2"]}
        result = assess(spec,design)["checks"][-1]
        self.assertGreater(result["computed"]["required_hold_us"],940)
        self.assertIn("hold_us",result["failed"])
        seq["parallel"] = {}
        with self.assertRaises(ValueError):
            assess(spec, design)
        seq["parallel"] = {"T10":["T2"]}
        with self.assertRaises(ValueError):
            assess(spec, design)
