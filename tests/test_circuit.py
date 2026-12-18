"""独立手算预期见 docs/p2.md。各项数字均为假设条件下的理论值。"""

import unittest
from unittest.mock import patch

from copperpact.circuit import analyze, assumptions, bands, protection, thermal
from copperpact.power import check_power


def at(v, a):
    return analyze(check_power(v, a)["points"][0])


class CircuitTests(unittest.TestCase):
    def test_low_setpoint(self):
        x = at("5V", "100mA")
        self.assertEqual((x["shunt_uv"], x["shunt_nw"]), (5000, 500000))
        self.assertEqual((x["dac_target_uv"], x["adc_i_uv"]), (100000, 90000))
        self.assertIn("dac_internal_buffer_low", x["flags"])
        self.assertNotIn("dac_internal_buffer_low", at("5V", "150mA")["flags"])

    def test_three_amps(self):
        x = at("5V", "3A")
        self.assertEqual(x["mosfet_nominal_nw"], 14_550_000_000)
        self.assertEqual(x["shunt_nw"], 450_000_000)
        self.assertEqual(x["adc_i_uv"], 2_700_000)
        self.assertEqual(x["ideal_nearest_code"], 3724)
        self.assertEqual(x["ideal_nearest_current_ua"], 3_000_293)
        self.assertIn("nearest_code_over_limit", x["flags"])
        self.assertEqual(x["protection"]["margin_plus1_ua"], -217000)
        self.assertEqual(at("3.3V", "3A")["vds_before_series_losses_uv"], 3_150_000)

    def test_sampling(self):
        x = at("12V", "2A")
        self.assertEqual(x["adc_v_uv"], 1_000_000)
        self.assertEqual(x["mosfet_nominal_nw"], 23_800_000_000)
        self.assertEqual(x["flags"], ["early_current_trip_5pct"])
        self.assertEqual(assumptions()["ideal_lsb"], {"dac_ua": 806, "adc_i_ua": 895, "adc_v_uv": 9668})

    def test_band_transition(self):
        peak = at("26.4V", "1A")
        self.assertEqual(peak["mosfet_nominal_nw"], 26_350_000_000)
        self.assertEqual(peak["adc_v_uv"], 2_200_000)
        self.assertEqual(peak["protection"]["to_transition_uv"], 60_000)
        self.assertEqual(protection(26459, 1000)["band_mv"], 27000)
        self.assertEqual(protection(26460, 1000)["band_mv"], 29400)
        self.assertEqual(protection(28812, 800)["risk"], "early_overvoltage_trip")

    def test_static_corners(self):
        self.assertEqual(len(bands()), 5)
        self.assertTrue(all(b["within_static_limits"] for b in bands()))
        # 故意抬高过流值，功率越界，即使两轴分别未超限也必须报错。
        with patch("copperpact.circuit.BANDS", ((13500, 2200),)):
            self.assertFalse(bands()[0]["within_static_limits"])

    def test_thermal(self):
        x = at("30V", "1A")
        self.assertEqual(x["mosfet_nominal_nw"], 29_950_000_000)
        self.assertEqual(x["thermal"], {"case_mc": 73000, "average_junction_mc": 82510,
                                        "max_sink_mk_per_w": 866, "over_case_target": False})
        with patch("copperpact.circuit.R_SA", 867):
            self.assertTrue(thermal(30_000_000)["over_case_target"])

    def test_fractional_shunt_power(self):
        x = at("5V", "101mA")
        self.assertEqual(x["shunt_nw"], 510050)
        self.assertEqual(x["shunt_nw"] + x["mosfet_nominal_nw"], 505_000_000)
