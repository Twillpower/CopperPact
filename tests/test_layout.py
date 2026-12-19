import unittest

from copperpact.routing import route
from copperpact.sheet import prepare, verify
from tests.test_sheet import fixture, readback


class LayoutTests(unittest.TestCase):
    def test_ignore_scattered_coordinates(self):
        data, expected, lib = fixture()
        data["parts"]["first"][1:3] = [20, 780]
        data["parts"]["other"][1:3] = [1100, 125]
        a = prepare(data, expected, lib)
        data["name"] = "换个名字"
        data["parts"]["first"][1:3] = [700, 450]
        b = prepare(data, expected, lib)
        self.assertEqual(a["parts"], b["parts"])
        self.assertEqual(a["page"], b["page"])
        self.assertEqual(len(a["page"]["frames"]), 1)
        self.assertEqual(a["parts"]["other"]["at"][0]-a["parts"]["first"]["at"][0],125)

    def test_short_wires_and_direct_connections(self):
        job = prepare(*fixture())
        geom = {"J7":[[135,660,"right"],[95,660,"left"]],
                "J9":[[260,660,"right"],[220,660,"left"]]}
        paths = route(job,geom)
        self.assertEqual(len(paths),3)
        self.assertEqual(paths[0]["line"], [135,660,220,660])
        for lead in paths[1:]:
            self.assertEqual(abs(lead["line"][0]-lead["line"][2]), 15)
            self.assertTrue(lead["label"])
        job["page"]["rails"]["B"] = "AnalogGround"
        self.assertEqual(sum(bool(r["flag"]) for r in route(job,geom)),2)

    def test_reject_unsafe_groups(self):
        data, expected, lib = fixture()
        for style in [{"sections":[["A",[["first"]]]]}, {"rails":{"A":"invent"}},
                      {"sections":[["X",[["first","first","other"]]]]},
                      {"sections":[["X",[["first","other","bogus"]]]]}]:
            with self.assertRaises(ValueError):
                prepare(dict(data, layout=style), expected, lib)

    def test_frame_required(self):
        for field in ("frames","notes"):
            obs = readback()
            del obs[field]
            self.assertFalse(verify(prepare(*fixture()), obs)["consistent"])

    def test_shared_rail_does_not_merge_functions(self):
        from copperpact.layout import compose
        parts = {"a":{"pins":["V","X"]}, "b":{"pins":["V","Y"]},
                 "c":{"pins":["V","X"]}, "d":{"pins":["V","Y"]}}
        page = compose(parts, {"rails":{"V":"Power"}}, {})
        self.assertEqual(len(page["frames"]), 2)
        self.assertEqual([p["group"] for p in parts.values()], [0,1,0,1])

    def test_long_label_and_bottom_turn(self):
        from copperpact.layout import compose
        parts = {"sensor":{"pins":["DATA_READY", None, None, None]}}
        job = dict(parts=parts, page=compose(parts, {}, {}))
        p = parts["sensor"]
        p["ref"] = "U9"
        x,y = p["at"]
        def path(pin):
            return route(job, {"U9":[pin,None,None,None]})[0]
        label = path([x+55,y,"right"])["label"]
        left,top,w,h = job["page"]["frames"][0]["box"]
        self.assertLess(label[0]+45,left+w)
        turn = path([x-5,y-20,"bottom"])
        self.assertEqual(turn["label"][2], 0)
        self.assertGreater(min(turn["line"][1::2]), top-h)
        with self.assertRaisesRegex(ValueError, "标签越出"):
            path([left+w-30,y,"right"])

    def test_readback_wire_outside_frame(self):
        obs = readback()
        obs["wires"][0]["line"][2] = 900
        issues = verify(prepare(*fixture()), obs)["checks"]["binding"]
        self.assertIn({"field":"wire_outside_frame","wire":"0"}, issues)
