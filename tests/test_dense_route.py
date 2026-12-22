"""Hand-derived channel dimensions. No board files, snapshots or layout solver."""

from copy import deepcopy
from unittest import TestCase
from unittest.mock import Mock, patch

from copperpact import board_plan, dense_route, pcb_batch


def pad(key, net, x, y):
    return [key, net, 1, x, y, x-150, y-150, x+150, y+150]


def slots(names=("S", "F", "T"), ref="J", width=240, offset=0):
    walls = [[5000, 0, 7000, 2600], [5000, 3400, 7000, 3600],
             [5000, 4400, 7000, 4600], [5000, 5400, 7000, 8000]]
    pads = [pad(f"{ref}{j+1}.{i+1}", net, x, 3000+1000*i+j*offset)
            for i, net in enumerate(names) for j, x in enumerate((1000, 11000))]
    spec = dict(unit="um", board=[12000, 8000], edge=300, gap=150, pitch=500,
                via=[3, 1, 1, 150, 153], keepouts=walls, min_width=200, pads=pads, budget=25000)
    rules = dict(mask=50, limit=11000, width=200, widths={names[1]: width}, bridge=None)
    return spec, rules


def review(spec, rules):
    def check(lines, vias):
        drills = {row[0]: 0 for row in spec["pads"]}
        board_plan._geometry(spec, drills, rules, lines, vias)
        board_plan._connected(spec["pads"], lines, vias, rules["limit"])
    return check


def attempt(spec, rules):
    return dense_route.route(spec, rules, board_plan._route, review(spec, rules))


class DenseRoute(TestCase):
    def test_three_independent_lanes(self):
        for names, ref, width in [(("S", "F", "T"), "J", 240), (("Z", "N", "B"), "P", 320)]:
            spec, rules = slots(names, ref, width)
            before = deepcopy((spec, rules))
            with self.assertRaisesRegex(ValueError, "未布通"):
                board_plan._route(spec, rules)
            lines, vias = attempt(spec, rules)
            self.assertFalse(vias)
            self.assertCountEqual(lines, [
                [names[0], 1, 200, 1000, 3000, 11000, 3000],
                [names[1], 1, width, 1000, 4000, 11000, 4000],
                [names[2], 1, 200, 1000, 5000, 11000, 5000]])
            self.assertEqual((lines, vias), attempt(spec, rules))
            self.assertEqual(before, (spec, rules))

    def test_off_grid_endpoints_keep_exact_positions(self):
        spec, rules = slots(("G", "H", "I"), "X", 310, 125)
        lines, vias = attempt(spec, rules)
        self.assertFalse(vias)
        endpoints = {(net, *p) for net, _, _, *xy in lines for p in (xy[:2], xy[2:])}
        for _, net, _, x, y, *_ in spec["pads"]:
            self.assertIn((net, x, y), endpoints)

    def test_promote_a_blocked_pair_before_the_longer_detour(self):
        spec, rules = slots()
        spec["keepouts"] = [[5000, 0, 7000, 1650], [5000, 2350, 7000, 3650],
                            [5000, 4350, 7000, 8000]]
        spec["pads"] = [pad("K1", "long", 1000, 3750), pad("K2", "long", 11000, 3750),
                        pad("K3", "short", 4000, 4600), pad("K4", "short", 8000, 4600)]
        rules.update(limit=12200, widths={})
        with self.assertRaises(ValueError):
            board_plan._route(spec, rules)
        with patch.object(pcb_batch, "batch", wraps=pcb_batch.batch) as batches:
            lines, vias = attempt(spec, rules)
        orders = [[job[0] for job in call.args[0]["jobs"]] for call in batches.call_args_list
                  if "_quota" in call.kwargs]
        self.assertEqual(orders[:2], [["long", "short"], ["short", "long"]])
        self.assertFalse(vias)
        crossings = [(net, y) for net, _, _, x, y, u, v in lines if x < 6000 < u and y == v]
        self.assertCountEqual(crossings, [("long", 2000), ("short", 4000)])

    def test_no_connect_blocks_top_only_and_vias_need_authorization(self):
        spec, rules = slots()
        spec["pads"].append(["X", None, 1, 6000, 4000, 5550, 3750, 6450, 4250])
        with self.assertRaises(ValueError):
            attempt(spec, rules)
        spec["via"] = [500, 250, 100, 150, 650]
        rules["bridge"] = dict(diameter=500, drill=250, ring=100, clearance=150)
        lines, vias = attempt(spec, rules)
        self.assertEqual(len(vias), 2)
        self.assertTrue(all(row[3:] == [500, 250] for row in vias))
        self.assertTrue(any(side == 2 for _, side, *_ in lines))

    def test_impossible_inputs_or_existing_copper_do_not_leak_a_partial_result(self):
        spec, rules = slots()
        for data, limits in [(dict(spec, keepouts=[[5000, 0, 7000, 8000]]), rules),
                             (spec, dict(rules, limit=9999)), (dict(spec, budget=1), rules),
                             (dict(spec, lines=[["S", 1, 200, 1000, 3000, 2100, 3000]]), rules),
                             (dict(spec, pads=spec["pads"][:-1]), rules)]:
            before = deepcopy((data, limits))
            with self.assertRaises(ValueError):
                attempt(data, limits)
            self.assertEqual((data, limits), before)

    def test_verified_baseline_is_preserved_and_review_cannot_be_skipped(self):
        spec, rules = slots()
        spec["pitch"] = 250
        original = board_plan._route(spec, rules)
        initial, check = Mock(return_value=original), Mock(wraps=review(spec, rules))
        self.assertEqual(dense_route.route(spec, rules, initial, check), original)
        initial.assert_called_once_with(spec, rules)
        check.assert_called_once_with(*original)
        reject = Mock(side_effect=ValueError("独立复核失败"))
        with self.assertRaisesRegex(ValueError, "独立复核失败"):
            dense_route.route(spec, rules, initial, reject)
        self.assertLessEqual(reject.call_count, 5)
        self.assertGreater(reject.call_count, 1)

    def test_shared_work_and_mask_limits(self):
        spec, rules = slots()
        for pairs, nodes, reason in [(1, 240000, "端点预算"), (1024, 1, "节点预算")]:
            quota = pcb_batch._Quota(pairs, nodes, rules["limit"])
            with patch.object(pcb_batch, "_Quota", return_value=quota) as create:
                with self.assertRaisesRegex(ValueError, reason):
                    attempt(spec, rules)
                create.assert_called_once_with(pairs=1024, nodes=240000, length=rules["limit"])
        sizes = dense_route._pitches(dict(spec, board=[500000, 720000]))
        self.assertTrue(all(0 < p <= 500 and (500000//p+1)*(720000//p+1) <= 3000000
                            for p in sizes))
        with self.assertRaises(ValueError):
            dense_route._pitches(dict(spec, pitch=1))
