"""Hand-edited schematic fragments, independent of placement and routing."""
from copy import deepcopy
import unittest

from copperpact.pageguard import raw_state
from copperpact.preservation import check_saved, outside, protected_edits, written_ids
from copperpact.terminals import guard_from_page
from tests.test_terminal_moves import evidence, graph


class SavedWiringTests(unittest.TestCase):
    def test_irregular_path_and_rigid_move_preserve_pin_and_junction(self):
        # The left branch detours above its original bend. The T stays at (160,360).
        user = graph()
        user["wires"][0]["line"] = [
            160,360,160,300, 115,375,115,350, 210,360,160,360,
            140,375,140,360, 115,375,140,375, 160,360,140,360, 100,350,115,350]
        self.assertEqual(check_saved(graph(), user), {"tree"})
        user["parts"][0].update(at=[90,340], points=[[90,340]])
        user["wires"][0]["line"][-4:] = [90,340,90,350, 90,350,115,350]
        self.assertEqual(check_saved(graph(), user), {"tree","partL"})
        user["parts"][0]["at"] = [95,340]
        with self.assertRaisesRegex(ValueError, "平移"):
            check_saved(graph(), user)

    def test_same_net_cannot_exchange_pins_or_change_free_end(self):
        base = dict(parts=[dict(primitive="p", ref="X", at=[50,50],
                                pins=["N","N"], points=[[60,50],[60,70]])],
                    wires=[dict(id="w1", net="N", line=[60,50,90,50]),
                           dict(id="w2", net="N", line=[60,70,90,70])])
        swapped = deepcopy(base)
        swapped["parts"][0]["points"].reverse()
        detached = deepcopy(base)
        detached["wires"][1]["line"] = [60,70,95,70]
        for change in (swapped, detached):
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, "端点"):
                check_saved(base, change)

    def test_moving_a_t_still_connects_all_pins_but_changes_the_junction(self):
        user = graph()
        user["wires"][0]["line"] = [
            165,360,210,360, 160,300,160,320, 160,320,165,320, 165,320,165,360,
            130,360,130,350, 130,350,100,350, 165,360,130,360]
        with self.assertRaisesRegex(ValueError, "接点"):
            check_saved(graph(), user)


class SavedObjectTests(unittest.TestCase):
    def setUp(self):
        self.raw = evidence(graph()) + b'|\n{"type":"TEXT","id":"memo"}||{"fontSize":9}|'
        self.state = raw_state(self.raw, "current")
        self.guard = guard_from_page(self.raw, graph())

    def compare(self, before, after):
        return protected_edits(raw_state(before, "current"), raw_state(after, "current"),
                               guard_from_page(before, graph()), guard_from_page(after, graph()))

    def test_lock_can_be_added_but_not_removed_or_edited(self):
        locked = self.raw.replace(b'"locked": false', b'"locked": true', 1)
        self.assertEqual(self.compare(self.raw, locked), {"tree"})
        for change in (self.raw, locked.replace(b'"x": 185', b'"x": 180')):
            with self.assertRaisesRegex(ValueError, "锁定"):
                self.compare(locked, change)

    def test_label_or_component_field_cannot_be_replaced(self):
        for ident in (b'"a"', b'"partLName"', b'"partRDesignator"'):
            changed = self.raw.replace(ident, b'"other-id"')
            with self.subTest(ident=ident), self.assertRaisesRegex(ValueError, "身份"):
                self.compare(self.raw, changed)

    def test_only_named_targets_are_excluded_from_post_save_comparison(self):
        edited = self.raw.replace(b'"fontSize":9', b'"fontSize":12')
        self.assertEqual(self.compare(self.raw, edited), {"memo"})
        user = raw_state(edited, "current")
        targets = written_ids([dict(id="partL", wires=[dict(id="tree")])])
        self.assertEqual(targets, {"partL","tree"})
        kept = outside(user, targets)
        self.assertEqual(kept.keys(), {"partP","partR","memo"})
        self.assertEqual(kept, outside(dict(user, partL="moved", tree="routed"), targets))
        self.assertNotEqual(kept, outside(self.state, targets))
        with self.assertRaisesRegex(ValueError, "寻址"):
            outside(user, targets | {"missing"})
        with self.assertRaisesRegex(ValueError, "增删"):
            protected_edits(self.state, dict(user, extra="new"), self.guard, self.guard)
