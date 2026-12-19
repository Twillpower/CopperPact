"""Independent synthetic power path, no native session or catalog."""
from copy import deepcopy
from unittest import TestCase

from copperpact.electrical import assess


def scenario(switch="X2", supply="FEED", rail="LINE", ground="RTN"):
    def device(*nets):
        return dict(code="C17", pins={str(i): net for i, net in enumerate(nets, 1)})

    parts = {switch: device(supply, rail, ground), "Y7": device(supply, ground),
             "B2": device(ground, rail), "M9": device(rail, ground)}
    values = {key: dict(unit="nF", nominal=n, initial_ppm=150000, drift_ppm=50000)
              for key, n in [("B2", 80000), ("M9", 20000)]}
    bank = dict(id="output", kind="cap_bank", source="independent test bounds",
                rail=rail, supply_pin=switch+".2", return_pin=switch+".3",
                local=["B2"], remote=["M9"], derating_ppm=500000, min_local_nf=32000,
                startup=dict(slew_v_s=500, load_ua=100000, limit_ua=160000,
                             source_uv=6000000, limit_mw=960), **{"return": ground})
    rule = dict(id="thermal", kind="power_heat", source="synthetic thermal constraints",
                input_pin=switch+".1", input_net=supply, bank=bank, dc_ma=1500,
                ron_uohm=80000, iq_ua=2000, ambient_mc=45000, limit_mc=56000,
                theta_mc_w=50000, ramp_us=20000, period_us=1000000, pulse_limit_uj=15000)
    spec = dict(schema="copperpact.electrical.v1", project_id="bench", parts=parts,
                values=values, rules=[rule], pending=[])
    design = dict(schema="copperpact.folio.v1", project_id="bench", name="Thermal",
                  parts=deepcopy(parts), pages=[dict(name="Main", groups=[
                      dict(title="Switch", units=list(parts))])], links=[])
    return spec, design, rule


class PowerHeat(TestCase):
    def test_independent_worst_cases_and_renamed_pins(self):
        for names in [(), ("G4", "INPUT", "OUT", "NEG")]:
            spec, design, rule = scenario(*names)
            copy = deepcopy((spec, design))
            result = assess(spec, design)
            self.assertEqual((spec, design), copy)
            self.assertEqual(result["status"], "review_required")
            self.assertFalse(result["release_allowed"])
            [row] = result["checks"]
            # 120 uF at 6 V. The 20 ms ramp bounds non-capacitive current,
            # independent of the 500 V/s peak slope used for charging current.
            self.assertLessEqual(dict(
                total_max_nf=120000, local_min_nf=32000, startup_ua=160000, startup_mw=960,
                conduction_mw=180, bias_mw=12, steady_mw=192, steady_mc=54600,
                charge_uj=2160, load_uj=12000, pulse_uj=14160,
                repeated_mw=14.16, average_mw=206.16, average_mc=55308
            ).items(), row["computed"].items())
            self.assertEqual(row["margins"], dict(
                local_nf=0, startup_ua=0, startup_mw=0, steady_mc=1400, average_mc=692,
                pulse_uj=840))

    def test_peak_energy_and_continuous_margins_are_independent(self):
        for changes, expected in [
            (dict(pulse_limit_uj=14160, limit_mc=55308), []),
            (dict(ramp_us=22000), ["pulse_uj"]),
            (dict(period_us=500000), ["average_mc"]),
            (dict(dc_ma=1800), ["steady_mc", "average_mc"]),
            (dict(theta_mc_w=60000), ["steady_mc", "average_mc"]),
            (dict(limit_mc=55307), ["average_mc"]),
            (dict(ambient_mc=-10000, limit_mc=308), []),
        ]:
            with self.subTest(changes=changes):
                spec, design, rule = scenario()
                rule.update(changes)
                result = assess(spec, design)
                self.assertCountEqual(result["checks"][0]["failed"], expected)
                self.assertEqual(bool(result["conflicts"]), bool(expected))

    def test_very_small_excess_is_not_lost_to_rounding(self):
        spec, design, rule = scenario()
        # A 1 nF capacitor shifted by 1 ppm adds 18 fJ. Compare before printing.
        spec["values"]["M9"].update(nominal=1, initial_ppm=1, drift_ppm=0)
        spec["values"]["B2"].update(nominal=119999, initial_ppm=0, drift_ppm=0)
        rule.update(pulse_limit_uj=14160)
        row = assess(spec, design)["checks"][0]
        self.assertIn("pulse_uj", row["failed"])
        self.assertEqual(row["computed"]["pulse_uj"], 14160)

    def test_full_bank_constraints_carry_through(self):
        for changes, failed in [
            (dict(slew_v_s=501), ["startup_ua", "startup_mw"]),
            (dict(limit_mw=959), ["startup_mw"]),
            (dict(limit_ua=159999), ["startup_ua"]),
        ]:
            spec, design, rule = scenario()
            rule["bank"]["startup"].update(changes)
            self.assertCountEqual(assess(spec, design)["checks"][0]["failed"], failed)
        spec, design, rule = scenario()
        rule["bank"].update(min_local_nf=32001)
        self.assertEqual(assess(spec, design)["checks"][0]["failed"], ["local_nf"])

    def test_pin_roles_units_and_time_consistency(self):
        for changes in [dict(input_pin="Y7.1"), dict(input_net="RTN"),
                        dict(input_pin="X2.2", input_net="LINE"), dict(iq_ua=100001),
                        dict(period_us=19999), dict(ramp_us=11999), dict(theta_mc_w=0),
                        dict(ambient_mc=-273151), dict(dc_ma=True), dict(ramp_us=20000.5),
                        dict(pulse_limit_mj=15)]:
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                spec, design, rule = scenario()
                rule.update(changes)
                assess(spec, design)

    def test_missing_or_wrong_bank_evidence(self):
        for key in ("source_uv", "startup", "remote", "pulse_limit_uj", "kind", "source"):
            with self.subTest(key=key), self.assertRaises(ValueError):
                spec, design, rule = scenario()
                bank = rule["bank"]
                if key == "source_uv":
                    del bank["startup"]["source_uv"]
                    del bank["startup"]["limit_mw"]
                elif key == "pulse_limit_uj":
                    del rule[key]
                elif key == "kind":
                    bank[key] = "power_heat"
                else:
                    del bank[key]
                assess(spec, design)
        spec, design, rule = scenario()
        design["parts"]["X2"]["pins"]["1"] = "LINE"
        design["parts"]["M9"]["pins"]["1"] = "FEED"
        self.assertEqual(assess(spec, design)["status"], "rejected")
