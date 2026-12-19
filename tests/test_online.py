from copy import deepcopy
from unittest import TestCase

from copperpact.electrical import assess
from tests.test_qualification import build


def trial(cpu="H1"):
    spec, design, reserve = build(cpu)
    parts = spec["parts"]

    def add(ref, nodes, resistance=None):
        design["pages"][0]["groups"][0]["units"].append(ref)
        parts[ref] = dict(code="C97", pins={str(i):n for i,n in enumerate(nodes.split(),1)})
        if resistance:
            spec["values"][ref] = dict(unit="ohm", nominal=resistance, initial_ppm=0, drift_ppm=0)

    add("Z8","RAMP AUX CTRL")
    add("Y8","RAMP RET CROSS CTRL")
    add("E1","CELL CROSS",10000)
    add("E2","CROSS RET",10000)
    add("E3","RAMP CTRL",10000)
    add("E4","AUX CELL",30)
    reserve.update(source_limit_ma=1300, source_limit_mw=6000)
    reserve["acceleration"] = dict(
        switch=["Z8.1","Z8.2","Z8.3"], comparator=["Y8.1","Y8.2","Y8.3","Y8.4"],
        top="E1", bottom="E2", pull_up="E3", resistors=["E4"], threshold_uv=[850000,900000],
        leakage_na=0, overshoot_uv=0, ron_uohm=100000, peak_limit_uw=1500000,
        fault_limit_uw=2000000)
    parts[cpu]["pins"]["7"]="PING"
    add("Z9","LOW SENSE GATE")
    add("Y9","STOP PING OUT HOLD RET")
    add("E5","CELL LOW",68)
    add("E6","OUT GATE",100)
    add("E7","GATE RET",10000)
    reserve["online"] = dict(
        pulse=cpu+".7", driver=["Y9."+p for p in "12345"], switch=["Z9."+p for p in "123"],
        series="E6", pull_down="E7", resistors=["E5"], extra_uohm=50000,
        resistor_limit_uw=300000, current_ua=[45000,60000], idle_ua=1000,
        duration_us=[100,150], recover_us=20, settle_us=10, max_gap_us=1100, now_us=2400,
        drop_uv=10000, error_uv=500, residual_ua=0, absent_nf=10,
        samples=[dict(start_us=t, width_us=120, sample_us=95, recovery_us=15,
                      before_uv=3600000, loaded_uv=3598000, after_uv=3599000,
                      current_ua=[52000,54000], off_ua=500, connected=True, valid=True)
                 for t in (900,1900)])
    design["parts"]=deepcopy(parts)
    return spec, design, reserve


class Monitoring(TestCase):
    def test_two_stages_and_continuous_load(self):
        spec, design, _ = trial()
        original = deepcopy(spec)
        report = assess(spec, design)
        self.assertEqual(report["status"], "review_required", report["conflicts"])
        self.assertFalse(report["release_allowed"])
        self.assertEqual(original,spec)
        self.assertEqual(report["checks"],assess(*trial("N71")[:2])["checks"])
        x = report["checks"][-1]["computed"]
        self.assertEqual(x["charge_peak_uw"],1444000)
        self.assertEqual(x["second_peak_uw"],588000)
        self.assertEqual(x["early_uv"],1700000)
        self.assertEqual(x["late_uv"],1800000)
        self.assertGreater(x["stuck_ma"],500)
        self.assertEqual(x["probe_budget_ua"],60000)
        self.assertEqual(x["probe_drop_uv"],4800)
        self.assertEqual(x["online_age_us"],365)
        self.assertEqual(x["online_excursion_uv"],3000)
        self.assertGreater(x["ready_s"], x["to_floor_s"])

    def test_independent_failure_modes(self):
        for section, key, value, cause in [
                ("stage","peak_limit_uw",1443999,"charge_peak_uw"),
                ("stage","fault_limit_uw",1900000,"stuck_uw"),
                ("stage","overshoot_uv",1400000,"charge_ma"),
                ("spec","source_limit_ma",1000,"source_ma"),
                ("spec","leak_ua",190000,"ready_s"),
                ("live","resistor_limit_uw",200000,"online_resistor_uw"),
                ("live","now_us",4000,"online_age_us"),
                ("live","residual_ua",20000,"absent_uv"),
                ("live","absent_nf",10000,"absent_us"),
                ("live","current_ua",[45000,2187501],"handoff_uv"),
                ("row","connected",False,"online_connected"),
                ("row","valid",False,"online_connected"),
                ("row","off_ua",1100,"online_current_ua"),
                ("row","current_ua",[55000,56000],"online_load_ua"),
                ("row","sample_us",120,"online_sample_us"),
                ("row","recovery_us",0,"online_sample_us"),
                ("row","width_us",99,"online_width_us"),
                ("row","loaded_uv",3500000,"online_floor_uv"),
                ("row","after_uv",3608000,"online_drop_uv"),
                ("row","start_us",2020,"online_gap_us")]:
            with self.subTest(key=key, value=value):
                spec, design, r = trial()
                obj = dict(spec=r,stage=r["acceleration"],live=r["online"],
                           row=r["online"]["samples"][-1])[section]
                obj[key] = value
                report = assess(spec,design)
                self.assertEqual(report["status"],"rejected")
                self.assertIn(cause,report["checks"][-1]["failed"])

    def test_constraints_and_undeclared_connections(self):
        for ref, pin, net in [("Y9","1","OK"),("Z9","2","RET"),("E1","1","RAMP"),
                              ("E3","1","MID"),("Y8","3","CTRL"),("Z8","2","ONE"),
                              ("E7","2","HOLD"),("P6","1","GATE")]:
            with self.subTest(ref=ref), self.assertRaises(ValueError):
                spec, design, _ = trial()
                for ledger in (spec,design):
                    ledger["parts"][ref]["pins"][pin]=net
                assess(spec,design)
        for key, bad in [("pulse","H1.4"),("settle_us",101),("max_gap_us",100),("samples",[])]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                spec,design,r = trial()
                r["online"][key]=bad
                assess(spec,design)
        for key, bad in [("valid",1),("connected","yes"),("start_us",980),("start_us",2399)]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                spec,design,r = trial()
                r["online"]["samples"][1][key]=bad
                assess(spec,design)
