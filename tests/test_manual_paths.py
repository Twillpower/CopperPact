"""Independently specified manual paths, without an editor or a route generator."""
from copy import deepcopy
import unittest

from copperpact.preservation import check_saved, topology
from copperpact.revision import translate
from copperpact.sheet import leads


def pin(name, x, y, net="N"):
    return dict(ref=name, primitive="part-" + name, at=[x, y], points=[[x, y]], pins=[net])


def wire(name, line, net="N"):
    return dict(id=name, net=net, line=line)


def branch():
    return dict(parts=[pin("L", 20, 40), pin("R", 140, 40), pin("P", 70, 5)],
                wires=[wire("tree", [20,40,70,40, 70,40,140,40, 70,40,70,5])])


def moved():
    obs = branch()
    obs["wires"][0]["line"] = [
        85,40,85,20, 140,40,85,40, 70,20,85,20, 70,5,70,20, 20,40,85,40]
    return obs


class SavedPathTests(unittest.TestCase):
    def saved(self, start, edited):
        return check_saved(start, edited, allow_junctions=True)

    def test_only_opted_in_manual_matching_allows_a_moved_internal_t(self):
        start, edited = branch(), moved()
        self.assertNotEqual(topology(start), topology(edited))
        with self.assertRaisesRegex(ValueError, "接点"):
            check_saved(start, edited)
        self.assertEqual(self.saved(start, edited), {"tree"})
        self.assertEqual(self.saved(edited, start), {"tree"})
        self.assertEqual(edited, moved())
        with self.assertRaises(ValueError):
            check_saved(start, edited, allow_junctions="true")

    def test_two_moving_taps_match_by_arm_membership_not_net_or_coordinates(self):
        start = branch()
        start["parts"].append(pin("Q", 110, 95))
        start["wires"][0]["line"] = [
            20,40,70,40, 70,40,110,40, 110,40,140,40, 70,40,70,5, 110,40,110,95]
        edited = deepcopy(start)
        edited["parts"].reverse()
        edited["wires"][0]["line"] = [
            20,40,55,40, 55,40,125,40, 125,40,140,40,
            55,40,55,20, 55,20,70,20, 70,20,70,5,
            125,40,125,60, 125,60,110,60, 110,60,110,95]
        self.assertEqual(self.saved(start, edited), {"tree"})
        edited["wires"][0]["line"][12:] = [
            125,40,125,20, 125,20,70,20, 70,20,70,5,
            55,40,55,60, 55,60,110,60, 110,60,110,95]
        self.assertEqual(leads(start), leads(edited))
        with self.assertRaisesRegex(ValueError, "接点"):
            self.saved(start, edited)

    def test_neighbor_at_explicit_join_protected_but_same_name_elsewhere_is_not(self):
        start, edited = branch(), moved()
        start["wires"][0]["line"][0] = 45
        edited["wires"][0]["line"][-4] = 45
        for obs in (start, edited):
            obs["wires"].append(wire("neighbor", [20,40,45,40]))
            obs["parts"].extend([pin("X", 20, 100), pin("Y", 140, 100)])
            obs["wires"].append(wire("remote", [20,100,140,100]))
        edited["wires"].reverse()
        protected = self.saved(start, edited)
        self.assertEqual(protected, {"neighbor", "tree"})
        with self.assertRaisesRegex(ValueError, "人工变动"):
            translate(edited, {"L": [25,40]}, guard={"locked": []}, protected=protected)

    def test_multisegment_hand_edit_protects_the_other_group_at_a_fixed_t(self):
        start = branch()
        start["wires"][0]["line"] = start["wires"][0]["line"][:8]
        start["wires"].append(wire("spur", [70,40,70,5], ""))
        edited = deepcopy(start)
        edited["wires"][1]["line"] = [
            70,40,70,30, 70,30,85,30, 85,30,85,20, 85,20,70,20, 70,20,70,5]
        self.assertEqual(self.saved(start, edited), {"tree", "spur"})
        edited["wires"][0]["line"] = [20,40,85,40, 85,40,140,40]
        edited["wires"][1]["line"] = [85,40,85,20, 85,20,70,20, 70,20,70,5]
        self.assertEqual(leads(start), leads(edited))
        with self.assertRaisesRegex(ValueError, "接点"):
            self.saved(start, edited)

    def test_reject_crossing_relocation_even_when_count_and_endpoints_match(self):
        start = dict(parts=[pin("L", 20, 40), pin("R", 140, 40),
                            pin("X", 70, 5, "M"), pin("Y", 70, 95, "M")],
                     wires=[wire("a", [20,40,140,40]), wire("b", [70,5,70,95], "M")])
        edited = deepcopy(start)
        edited["wires"][0]["line"] = [
            20,40,40,40, 40,40,40,55, 40,55,110,55, 110,55,110,40, 110,40,140,40]
        self.assertEqual(topology(start), topology(edited))
        with self.assertRaisesRegex(ValueError, "交叉"):
            self.saved(start, edited)

    def test_unmatched_terminals_wrong_net_dangling_and_duplicate_ids_rejected(self):
        for field in ("pin", "net", "dangling", "duplicate", "wire", "removed"):
            edited = moved()
            if field == "pin":
                edited["parts"][0]["pins"] = ["other"]
            elif field == "net":
                edited["wires"][0]["net"] = "other"
            elif field == "dangling":
                edited["wires"][0]["line"].extend([85,20,105,20])
            elif field == "duplicate":
                edited["parts"][1]["primitive"] = edited["parts"][0]["primitive"]
            elif field == "wire":
                edited["wires"][0]["id"] = "replacement"
            else:
                edited["wires"][0]["line"] = [20,40,140,40]
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.saved(branch(), edited)

    def test_moving_a_free_label_end_still_rejected(self):
        start = dict(parts=[pin("L", 20, 40)], wires=[wire("stub", [20,40,75,40])])
        edited = deepcopy(start)
        edited["wires"][0]["line"] = [20,40,40,40, 40,40,40,55, 40,55,75,55]
        with self.assertRaisesRegex(ValueError, "端点"):
            self.saved(start, edited)
