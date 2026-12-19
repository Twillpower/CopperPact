"""Two independent switches, one mechanical contact and no fallback supply."""
from copy import deepcopy
from unittest import TestCase

from copperpact.electrical import assess
from tests.test_selector import selected


def make(charge="K7", discharge="K8"):
    spec, design = selected()
    hold = spec["rules"][-1]
    units = design["pages"][0]["groups"][0]["units"]

    def add(name, *nets):
        units.append(name)
        spec["parts"][name] = dict(code="C71", pins={str(i):n for i,n in enumerate(nets, 1)})

    def resistor(name, a, b, value):
        add(name, a, b)
        spec["values"][name] = dict(unit="ohm", nominal=value, initial_ppm=0, drift_ppm=0)

    add(charge, "ONE", "RAMP", "RET")
    add(discharge, "CELL", "HOLD", "RET", "TRIP")
    add("A8", "CELL", "RET")
    for ref in ("D6", "D7"):
        resistor(ref, "CELL", "RAMP", 20)
    resistor("P8", "TRIP", "HOLD", 10000)
    resistor("P9", "TRIP", "RET", 10000)
    add("M3", "HOLD", "RET", "TEST", "ALARM")
    add("M4", "DRY", "TEST")
    resistor("P5", "HOLD", "DRY", 2000)
    resistor("P6", "TEST", "RET", 10000)
    design["parts"] = deepcopy(spec["parts"])
    trial = dict(storage=["A8.1","A8.2"], charger=[charge+"."+p for p in "123"],
                 discharger=[discharge+"."+p for p in "123"], resistors=["D6","D7"],
                 charge_limit_ma=380, resistor_limit_uw=722000, capacity_mf=[10, 20],
                 ready_uv=3500000, rating_uv=3800000, charge_loss_uv=50000, leak_ua=0,
                 ready_max_s=1, series_uohm=50000, esr_uohm=30000,
                 extra_ma=20, source_limit_ma=900, source_limit_mw=3420,
                 trigger_uv=80000, recovery_us=3, reverse_ma=100, block_us=1, reverse_limit_nc=100,
                 gate=dict(pin=discharge+".4", top="P8", bottom="P9", leakage_na=0,
                           rise_max_uv=1650000, fall_max_uv=1500000),
                 warning=dict(contact=["M4.1", "M4.2"], supply_pin="M3.1", return_pin="M3.2",
                              sense_pin="M3.3", fault_pin="M3.4", bias="P5", pull_down="P6",
                              pull_up_min_ohm=90000, high_ppm=800000, low_ppm=100000,
                              release_us=1, settle_us=1, delay_us=1),
                 light_ma=10, light_delta_uv=120000, buffer_max_nf=15000)
    hold["reserve"] = trial
    return spec, design, trial


class Reserve(TestCase):
    def test_exact_corners_and_naming(self):
        spec, design, _ = make()
        before = deepcopy(spec)
        row = assess(spec, design)["checks"][-1]
        self.assertEqual(spec, before)
        self.assertEqual(row, assess(*make("Q71","Q72")[:2])["checks"][-1])
        self.assertFalse(row["failed"])
        x = row["computed"]
        # 3.42 V before recovery, 160 mV charge, 30 mV ESR and 25 mV reserve.
        self.assertLessEqual(dict(handoff_uv=3205000, storage_end_uv=3387990, reverse_nc=100,
                                  warning_us=3, passive_us=180, charge_peak_ma=380,
                                  resistor_peak_uw=722000, open_ppm=100000).items(), x.items())
        # Exact empty-to-ready time is 0.2 * ln(36) seconds.
        self.assertGreaterEqual(x["ready_s"], 0.716703)
        self.assertLess(x["ready_s"], 0.74)

    def test_limits_are_individual(self):
        for key, value, cause in [
                ("source_limit_mw",3419,"source_mw"), ("extra_ma",21,"source_ma"),
                ("rating_uv",3799999,"rating_uv"), ("charge_limit_ma",379,"charge_ma"),
                ("resistor_limit_uw",721999,"resistor_uw"), ("leak_ua",10000,"ready_s"),
                ("capacity_mf",[1,20],"storage_end_uv"), ("capacity_mf",[10,200],"ready_s"),
                ("recovery_us",8,"handoff_uv"), ("block_us",2,"reverse_nc"),
                ("warning.release_us",2,"warning_us"), ("warning.high_ppm",840000,"closed_ppm"),
                ("warning.pull_up_min_ohm",89999,"open_ppm"), ("gate.rise_max_uv",1900000,"enable_uv"),
                ("gate.fall_max_uv",1612000,"sustain_uv"), ("esr_uohm",900000,"storage_end_uv")]:
            with self.subTest(key=key):
                spec, design, trial = make()
                host, _, leaf = key.rpartition(".")
                (trial[host] if host else trial)[leaf] = value
                result = assess(spec, design)
                self.assertEqual(result["status"], "rejected")
                self.assertIn(cause, result["checks"][-1]["failed"])
                self.assertFalse(result["release_allowed"])

    def test_bad_topology_or_incomplete_limits(self):
        for key, value in [("storage",["A8.2","A8.1"]), ("charger",["K7.2","K7.1","K7.3"]),
                           ("discharger",["K8.2","K8.1","K8.3"]), ("resistors",["D6"]),
                           ("capacity_mf",[0,9]), ("recovery_us",True), ("light_ma",0), ("buffer_max_nf",12499),
                           ("gate.pin","M3.3"), ("warning.contact",["M4.2","M4.1"]),
                           ("warning.sense_pin","A8.1"), ("warning.fault_pin","M3.1")]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                spec, design, trial = make()
                host, _, leaf = key.rpartition(".")
                (trial[host] if host else trial)[leaf] = value
                assess(spec, design)

    def test_changed_ledger_and_extra_contact_connection(self):
        spec, design, _ = make()
        design["parts"]["D6"]["pins"]["1"] = "DRY"
        self.assertEqual(assess(spec, design)["status"], "rejected")
        spec["parts"]["P8"]["pins"]["1"] = "DRY"
        with self.assertRaises(ValueError):
            assess(spec, design)

    def test_isolation_cannot_be_bypassed_by_an_extra_shunt(self):
        for net in ("HOLD", "ONE", "TWO"):
            spec, design, _ = make()
            spec["parts"]["D1"] = dict(code="C77", pins={"1":"CELL","2":net})
            design["parts"] = deepcopy(spec["parts"])
            with self.assertRaisesRegex(ValueError, "隔离"):
                assess(spec, design)
