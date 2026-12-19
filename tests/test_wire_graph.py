"""Hand-written pin and wire evidence, independent of the route generator."""
import unittest

from copperpact.revision import translate
from copperpact.sheet import leads, prepare, verify
from tests.test_sheet import fixture, readback


def wire(key, line, net="A"):
    return dict(id=key, net=net, line=line)


def tap():
    # The vertical branch meets an explicit vertex of the trunk. The fourth
    # pin reaches the same net through a separate named lead.
    obs = readback()
    obs["parts"][0]["pins"] = ["A", "A"]
    obs["parts"][1]["pins"] = ["A", "A"]
    obs["wires"] = [wire("trunk", [115,650,175,650, 240,650,175,650]),
                    wire("tap", [175,670,175,650, 115,670,175,670]),
                    wire("label", [240,670,255,670])]
    return obs


class WireGraphTests(unittest.TestCase):
    def test_split_and_merged_tap(self):
        design, expected, library = fixture()
        design["nets"] = {"A": ["first.1","first.2","other.1","other.2"]}
        expected["pins"] = {"J7":["C1","A","A"], "J9":["C1","A","A"]}
        job = prepare(design, expected, library)
        for variant in ("vertex", "split", "merged", "anonymous_tap"):
            obs = tap()
            trunk, branch, _ = obs["wires"]
            if variant == "split":
                trunk["line"] = [175,650,115,650]
                obs["wires"].append(wire("right", [240,650,175,650]))
            if variant == "merged":
                trunk["line"] += branch["line"]
                obs["wires"].remove(branch)
            if variant == "anonymous_tap":
                branch["net"] = ""
            with self.subTest(variant=variant):
                self.assertTrue(verify(job, obs)["consistent"])
                owners = leads(obs)
                self.assertEqual(owners.pop("label"), "J9")
                self.assertTrue(owners and all(v is None for v in owners.values()))
                with self.assertRaisesRegex(ValueError, "共享"):
                    translate(obs, {"J7":[110,660]})

    def test_long_path_and_pin_at_vertex(self):
        obs = tap()
        obs["wires"].pop(1)
        obs["parts"][0]["points"][1] = [175,650]
        obs["wires"][0]["line"] = [115,650,175,650, 175,650,185,650, 185,635,185,650,
                                   205,635,185,635, 205,635,205,650, 205,650,240,650]
        self.assertIsNone(leads(obs)["trunk"])
        obs["parts"][0]["points"][1] = [165,650]
        with self.assertRaises(ValueError):
            leads(obs)

    def test_explicit_tap_and_net_evidence_required(self):
        for fault in ("unsplit", "nameless", "foreign"):
            obs = tap()
            trunk, branch, _ = obs["wires"]
            if fault == "unsplit":
                trunk["line"] = [115,650,240,650]
            elif fault == "nameless":
                trunk["net"] = branch["net"] = ""
            else:
                branch["net"] = "B"
            with self.subTest(fault=fault), self.assertRaises(ValueError):
                leads(obs)

    def test_open_branch_short_or_stray(self):
        for extra in (wire("dangling", [175,650,175,630]),
                      wire("short", [175,650,175,630], "B"),
                      wire("extra", [130,640,165,640]),
                      wire("overlap", [210,650,250,650]),
                      wire("cycle", [115,650,115,620, 115,620,240,620, 240,620,240,650])):
            obs = tap()
            obs["wires"].append(extra)
            with self.subTest(fault=extra["id"]), self.assertRaises(ValueError):
                leads(obs)

    def test_missing_leg_and_foreign_pin(self):
        obs = tap()
        obs["wires"].pop(1)
        with self.assertRaises(ValueError):
            leads(obs)
        for net in ("B", None):
            obs = tap()
            obs["parts"][1]["pins"][0] = net
            with self.subTest(net=net), self.assertRaises(ValueError):
                leads(obs)

    def test_crossing_needs_an_endpoint_to_join(self):
        obs = readback()
        obs["wires"] = [wire("h", [115,650,240,650]), wire("v", [175,640,175,670], "B")]
        obs["parts"][0]["points"] = [[115,650],[175,640]]
        obs["parts"][1]["points"] = [[175,670],[240,650]]
        self.assertEqual(leads(obs), {"h":None,"v":None})
        obs["wires"][1]["line"] = [175,640,175,650, 175,650,175,670]
        with self.assertRaises(ValueError):
            leads(obs)

    def test_disconnected_primitive_cannot_borrow_another_wire(self):
        obs = tap()
        obs["wires"][0]["line"] = [115,650,130,650, 150,650,175,650, 175,650,240,650]
        obs["wires"].append(wire("fill", [130,650,150,650]))
        with self.assertRaises(ValueError):
            leads(obs)
