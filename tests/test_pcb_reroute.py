"""Small independent routing, ownership and unreachable-board controls."""
from copy import deepcopy
from shutil import which
from unittest import TestCase, skipUnless

from copperpact.contract import digest
from copperpact.pcb_reroute import _verify, reroute


def netlist(net="data"):
    line = [net, 1, 150, 900, 3000, 2400, 3000]
    return dict(unit="um", board=[9000, 6000], edge=220, gap=130, width=150,
                pitch=50, via=[500, 260, 120, 160, 850], keepouts=[],
                pads=[["a", net, 1, 900, 3000, 800, 2900, 1000, 3100],
                      ["b", net, 1, 8100, 3000, 8000, 2900, 8200, 3100]],
                jobs=[[net, 2]], budget=60000, rounds=5, reserve=400,
                lines=[["id", False, line]], vias=[],
                generated={"id": digest(["lines", "id", line])},
                via_cost=1800, bend=10, weight=120, back_cost=1)


class Controls(TestCase):
    def test_ownership_and_malformed_data(self):
        spec = netlist()
        for change in ({"generated": {}}, {"lines": []}, {"gap": True}, {"width": 0},
                       {"board": [100000, 2000000]}, {"pitch": 0}, {"reserve": -1},
                       {"rounds": 40}, {"via": [300, 260, 80, 160, 850]},
                       {"jobs": [["absent", 1]]}, {"jobs": spec["jobs"]*2},
                       {"lines": spec["lines"]*2}, {"unit": "mm"}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                reroute(dict(spec, **change))
        for edit in ("locked", "copper"):
            changed = deepcopy(spec)
            if edit == "locked":
                changed["lines"][0][1] = True
            else:
                changed["lines"][0][2][2] += 1
            with self.assertRaises(ValueError):
                reroute(changed)

    def test_worker_cannot_propose_missing_contact_or_island(self):
        board = dict(netlist(), lines=[])
        one = ["data", 1, 150, 900, 3000, 8100, 3000]
        for lines in ([one[:-2]+[6700, 3000]], [one, ["data", 1, 150, 900, 1000, 1800, 1000]]):
            with self.assertRaises(ValueError):
                _verify(board, [dict(name="data", lines=lines, vias=[])])


@skipUnless(which("node"), "optional Node.js maze worker")
class Search(TestCase):
    def test_replay_and_rename(self):
        s = netlist()
        before = deepcopy(s)
        result = reroute(s)
        self.assertEqual(s, before)
        self.assertEqual(result, reroute(s))
        self.assertFalse(result["release_allowed"])
        self.assertEqual(result["remove"], ["id"])
        r = reroute(netlist("next"))
        track, = r["routes"][0]["lines"]
        self.assertEqual(track[1:], result["routes"][0]["lines"][0][1:])
        self.assertEqual(track[:3], ["next", 1, 150])
        self.assertLess(abs(track[3]-900), 75)
        self.assertLess(abs(track[5]-8100), 75)
        self.assertEqual(track[4], track[6])
        self.assertNotEqual(r["input_sha256"], result["input_sha256"])

    def test_protected_obstacle_and_no_partial_deletion(self):
        s = netlist()
        s["pads"].append(["wall", "other", 1, 4500, 800, 4400, 700, 4600, 900])
        s["lines"].append(["mine", True, ["other", 1, 160, 4500, 250, 4500, 5750]])
        r = reroute(s)
        self.assertEqual(r["remove"], ["id"])
        self.assertEqual(len(r["routes"][0]["vias"]), 2)
        for options in (dict(jobs=[["data", 0]]), dict(keepouts=[[4400, 0, 4600, 6000]]),
                        dict(budget=1)):
            r = reroute(dict(s, **options))
            self.assertEqual(r["status"], "rejected")
            self.assertTrue(r["failed"])
            self.assertFalse(r["remove"] or r["routes"])

    def test_reference_void_bias(self):
        board = netlist()
        box = [4000, 2550, 5000, 3450]
        board.update(reference=dict(voids=[[1, box]], radius=180, penalty=60))
        r = reroute(board)
        self.assertFalse(r["failed"])
        self.assertFalse(r["routes"][0]["vias"])
        self.assertTrue(any(abs(y-3000) > 450 for line in r["routes"][0]["lines"]
                            for y in (line[4], line[6])))
        board["reference"]["voids"][0][0] = 0
        with self.assertRaises(ValueError):
            reroute(board)

    def test_escape_reservation(self):
        s = netlist()
        s["pads"][0][5:] = [550, 2900, 1250, 3100]
        s["pads"].append(["adjacent", None, 1, 900, 3500, 550, 3400, 1250, 3600])
        self.assertEqual(reroute(s)["reserved"], 1)
        self.assertEqual(reroute(dict(s, reserve=0))["reserved"], 0)

    def test_crossing_is_negotiated_or_rejected_atomically(self):
        s = netlist()
        s["pads"] += [["c", "control", 1, 4500, 450, 4400, 350, 4600, 550],
                      ["d", "control", 1, 4500, 5550, 4400, 5450, 4600, 5650]]
        s["jobs"].append(["control", 2])
        s["jobs"][0][1] = 0
        s["via_cost"] = 3400
        s["pads"][0][3], s["pads"][0][5:8:2] = 350, [250, 450]
        s["pads"][1][3], s["pads"][1][5:8:2] = 8650, [8550, 8750]
        r = reroute(s)
        self.assertFalse(r["failed"])
        self.assertGreater(len(r["history"]), 1)
        self.assertGreaterEqual(sum(len(q["vias"]) for q in r["routes"]), 2)
