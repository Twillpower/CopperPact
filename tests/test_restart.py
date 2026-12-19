"""Synthetic edges with independently chosen, exact microsecond boundaries."""
from copy import deepcopy
from fractions import Fraction
from itertools import permutations
from unittest import TestCase

from copperpact.restart import evaluate


def trace():
    # First fault at 1, latch by 4, discharge by 31. Both sources of failure
    # clear at 22. The interval [31,38] is available for the load test.
    return dict(stable_us=9, proof_us=7, proof_max_age_us=10, events=[
        [1, "loss"], [2, "restore"], [4, "inhibit"],
        [9, "unhealthy"], [10, "loss"], [13, "restore"], [22, "healthy"],
        [31, "off"], [38, "proof"], [40, "release"], [41, "request"], [48, "run"]])


class Restart(TestCase):
    def test_all_orders_after_one_fault(self):
        # At one edge per microsecond only the first three positions can
        # contain inhibit, off and restore. Restore must occur by t=2 to
        # leave one stable interval before the test starts at t=3.
        accepted = []
        for order in permutations(("inhibit", "off", "restore", "proof", "release", "request", "run")):
            events = [[0, "loss"]] + [[t, name] for t, name in enumerate(order, 1)]
            case = dict(stable_us=1, proof_us=1, proof_max_age_us=3, events=events)
            if min(evaluate(case, 3, 2)[1].values()) >= 0:
                accepted.append(order)
        self.assertCountEqual(accepted, [
            ("inhibit", "restore", "off", "proof", "release", "request", "run"),
            ("restore", "inhibit", "off", "proof", "release", "request", "run")])

    def test_immediate_restore_does_not_cancel_shutdown(self):
        case = trace()
        original = deepcopy(case)
        row, margins = evaluate(case, 30, 3)
        self.assertEqual(case, original)
        self.assertEqual(row, dict(
            restart_faults=3, restart_cycles=1, restart_warning_us=3,
            restart_off_us=30, restart_stable_us=9, restart_wait_us=30,
            restart_idle_us=0, restart_max_age_us=10, age_us=10))
        self.assertTrue(margins)
        self.assertEqual(set(margins.values()), {0})
        for event in case["events"]:
            event[0] += 895
        self.assertEqual(evaluate(case, 30, 3), (row, margins))

    def test_earliest_fault_and_last_recovery_bound_the_whole_test(self):
        for index, at, failure in [
                (2, 5, "warning"), (6, 23, "stable"), (7, 32, "off"),
                (8, 37, "wait"), (11, 49, "max_age")]:
            case = trace()
            case["events"][index][0] = at
            with self.subTest(failure=failure):
                self.assertEqual(evaluate(case, 30, 3)[1]["restart_" + failure + "_us"], -1)
        case = trace()
        case["proof_us"] = 8
        self.assertEqual(evaluate(case, 30, 3)[1]["restart_idle_us"], -1)
        case["proof_us"] = 6
        case["stable_us"] = 10
        self.assertTrue(all(v >= 0 for v in evaluate(case, 30, 3)[1].values()))
        self.assertEqual(evaluate(case, Fraction(59, 2), Fraction(5, 2))[1]["restart_off_us"],
                         Fraction(-1, 2))

    def test_missing_event_or_false_edge_fails_closed(self):
        for index in range(len(trace()["events"])):
            case = trace()
            del case["events"][index]
            with self.subTest(index=index):
                self.assertLess(min(evaluate(case, 30, 3)[1].values()), 0)
        for event in ("inhibit", "off", "restore", "proof", "request", "release"):
            case = trace()
            case["events"].insert(-1, [43, event])
            with self.subTest(event=event):
                self.assertLess(min(evaluate(case, 30, 3)[1].values()), 0)

    def test_recovery_after_proof_invalidates_old_request(self):
        for bad, good in [("unhealthy", "healthy"), ("loss", "restore")]:
            case = trace()
            case["events"][-1:-1] = [[42, bad], [43, good]]
            row, margins = evaluate(case, 30, 3)
            self.assertEqual(row["restart_error_us"], 48)
            self.assertLess(margins["restart_missing_proof"], 0)
            case["events"][-1:] = [[59, "proof"], [60, "release"], [61, "request"], [65, "run"]]
            self.assertTrue(all(v >= 0 for v in evaluate(case, 30, 3)[1].values()))
            del case["events"][-3]
            self.assertLess(evaluate(case, 30, 3)[1]["restart_missing_release"], 0)

    def test_expired_request_cannot_be_hidden_by_retest(self):
        case = trace()
        case["events"][-2:] = [[49, "request"], [50, "release"], [60, "proof"],
                               [61, "release"], [62, "request"], [63, "run"]]
        row, margins = evaluate(case, 30, 3)
        self.assertEqual(row["age_us"], 3)
        self.assertEqual(margins["restart_max_age_us"], -1)
        case["events"][-6][0] = 48
        self.assertTrue(all(v >= 0 for v in evaluate(case, 30, 3)[1].values()))

    def test_independent_cycles_preserve_earlier_violation(self):
        case = trace()
        case["events"] += [[49, "unhealthy"], [50, "inhibit"], [52, "healthy"],
                           [78, "off"], [86, "proof"], [87, "release"], [88, "request"], [89, "run"]]
        row, margins = evaluate(case, 30, 3)
        self.assertTrue(all(v >= 0 for v in margins.values()))
        self.assertEqual((row["restart_cycles"], row["age_us"], row["restart_max_age_us"]), (2, 3, 10))
        case["proof_max_age_us"] = 9
        self.assertLess(evaluate(case, 30, 3)[1]["restart_max_age_us"], 0)
        del case["events"][-4]
        self.assertLess(evaluate(case, 30, 3)[1]["restart_missing_proof"], 0)

    def test_ambiguous_or_invalid_inputs_stop(self):
        for key, value in [
                ("extra", 1), ("stable_us", True), ("proof_us", 0), ("proof_max_age_us", -1),
                ("events", []), ("events", [[0, "loss"], [0, "restore"]]),
                ("events", [[4, "loss"], [3, "run"]]), ("events", [[True, "loss"]]),
                ("events", [[1.0, "restore"]]), ("events", [[1]]),
                ("events", [[2, "ready"]]), ("events", [[4, []]])]:
            with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                evaluate({**trace(), key: value}, 30, 3)
        for off, warning in ((3, 3), (30, 0), (True, 1), (3, 2.5)):
            with self.subTest(off=off, warning=warning), self.assertRaises(ValueError):
                evaluate(trace(), off, warning)
