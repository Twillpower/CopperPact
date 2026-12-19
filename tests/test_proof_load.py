"""Synthetic isolated load pulses. No board, fixture, or hardware connection."""
from copy import deepcopy
from fractions import Fraction as F
from itertools import product
from math import ceil, exp, floor
from unittest import TestCase

from copperpact.proof_load import evaluate


def pulse(**edits):
    spec = dict(before_uv=3200000, loaded_uv=3000000, after_uv=3040000, error_uv=0,
                load_uohm=[6000000, 6000000], current_ua=[500000, 550000], leak_ua=0,
                duration_us=[160000, 160000], recovery_us=1000, age_us=2000,
                max_age_us=2000, isolated=True, valid=True)
    spec.update(edits)
    return spec


class ProofLoad(TestCase):
    def test_exact_limits_and_no_input_mutation(self):
        spec = pulse()
        saved = deepcopy(spec)
        result, margins = evaluate(spec, F(500), 80000)
        self.assertEqual(saved, spec)
        # 0.5 A for 160 ms over 160 mV, then 40 mV rebound at 0.5 A.
        self.assertEqual(result["proof_capacity_mf"], 500)
        self.assertEqual(result["proof_capacity_max_mf"], 550)
        self.assertEqual(result["proof_esr_uohm"], 80000)
        self.assertEqual(result["proof_after_uv"], 3040000)
        self.assertEqual(min(margins.values()), 0)
        for key in ("proof_capacity_mf", "proof_esr_uohm", "proof_age_us"):
            self.assertEqual(margins[key], 0)
        _, tighter = evaluate(spec, 501, 79999)
        self.assertEqual(tighter["proof_capacity_mf"], -1)
        self.assertEqual(tighter["proof_esr_uohm"], -1)

    def test_lost_capacity_and_rising_resistance_are_distinct(self):
        for changed, expected in [
            (dict(before_uv=3250000), "proof_capacity_mf"),
            (dict(after_uv=3060000), "proof_esr_uohm"),
        ]:
            with self.subTest(expected):
                _, margins = evaluate(pulse(**changed), 450, 90000)
                self.assertEqual([k for k, v in margins.items() if v < 0], [expected])

    def test_invalid_signal_never_reports_capacity(self):
        for changed, expected in [
            (dict(valid=False), "proof_valid"),
            (dict(isolated=False), "proof_isolated"),
            (dict(age_us=2001), "proof_age_us"),
            (dict(current_ua=[0, 0]), "proof_step_ua"),
            (dict(loaded_uv=0, after_uv=0), "proof_loaded_uv"),
            (dict(loaded_uv=3200000, after_uv=3200000), "proof_drop_uv"),
            (dict(after_uv=2999999), "proof_rebound_uv"),
            (dict(after_uv=3180000, error_uv=10000), "proof_drop_uv"),
            (dict(error_uv=20000), "proof_rebound_uv"),
            (dict(leak_ua=250000), "proof_step_ua"),
            (dict(leak_ua=100000, recovery_us=640000), "proof_charge_pc"),
            (dict(load_uohm=[7000000, 8000000]), "proof_load_min_ua"),
            (dict(load_uohm=[4000000, 5000000]), "proof_load_max_ua"),
            (dict(current_ua=[500000, 510000]), "proof_start_uv"),
        ]:
            with self.subTest(changed):
                result, margins = evaluate(pulse(**changed), 1, 1000000)
                self.assertFalse(result)
                self.assertLess(margins[expected], 0)

    def test_uncertainty_erodes_both_margins(self):
        ideal, _ = evaluate(pulse(), 500, 80000)
        for change in (dict(error_uv=10), dict(current_ua=[499990, 550010]),
                       dict(leak_ua=1000)):
            with self.subTest(change):
                result, margins = evaluate(pulse(**change), 500, 80000)
                self.assertLess(margins["proof_capacity_mf"], 0)
                self.assertLess(margins["proof_esr_uohm"], 0)
                self.assertGreater(result["proof_capacity_max_mf"], ideal["proof_capacity_max_mf"])
        short, _ = evaluate(pulse(leak_ua=1000), 500, 80000)
        long, _ = evaluate(pulse(leak_ua=1000, recovery_us=100000), 500, 80000)
        self.assertLess(long["proof_capacity_mf"], short["proof_capacity_mf"])
        self.assertGreater(long["proof_esr_uohm"], short["proof_esr_uohm"])

    def test_independent_rc_solution_with_signed_leak_and_adc_error(self):
        # Solve the continuous-time RC transient with a parallel current
        # sink. Each sample has an independent background current and error.
        for signs in product((-1, 1), repeat=6):
            with self.subTest(signs):
                a, b, d = (s*0.004 for s in signs[:3])
                c, r, load = 0.44, 0.082, 6.3
                initial = 3.35
                final = (initial+load*b) * exp(-0.12/((load+r)*c)) - load*b
                first = (initial-r*b)/(load+r)
                last = (final-r*b)/(load+r)
                actual = [initial-r*a, last*load, final-d*(0.002/c+r)]
                v0, v1, v2 = [round(v*1e6)+s*999 for v, s in zip(actual, signs[3:])]
                spec = pulse(before_uv=v0, loaded_uv=v1, after_uv=v2, error_uv=1000,
                             current_ua=[floor(last*1e6), ceil(first*1e6)],
                             load_uohm=[6290000, 6310000], leak_ua=4000,
                             duration_us=[119999, 120001], recovery_us=2000)
                result, margins = evaluate(spec, 380, 95000)
                self.assertGreaterEqual(min(margins.values()), 0)
                self.assertLessEqual(result["proof_capacity_mf"], 440)
                self.assertGreaterEqual(result["proof_capacity_max_mf"], 440)
                self.assertGreaterEqual(result["proof_esr_uohm"], 82000)

    def test_schema_errors(self):
        for change in [
            dict(valid=1), dict(isolated="yes"), dict(load_uohm=[0, 1]),
            dict(duration_us=[2, 1]), dict(duration_us=[0, 2]), dict(current_ua=[1]),
            dict(max_age_us=0), dict(age_us=-1), dict(before_uv=True),
            dict(recovery_us=2.5), dict(extra=0),
        ]:
            with self.subTest(change), self.assertRaises(ValueError):
                evaluate(pulse(**change), 1, 1)
        for limits in [(0, 1), (10, False), (10, -1), (0.25, 30)]:
            with self.subTest(limits), self.assertRaises(ValueError):
                evaluate(pulse(), *limits)
        missing = pulse()
        del missing["before_uv"]
        with self.assertRaises(ValueError):
            evaluate(missing, 1, 1)
