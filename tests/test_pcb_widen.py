"""Hand-computed clearance limits and authority boundaries."""
from copy import deepcopy
from unittest import TestCase

from copperpact.contract import digest
from copperpact.pcb_rules import check_rules
from copperpact.pcb_widen import widen
from tests.test_pcb_rules import board, line, via


def seal(spec):
    spec["source_sha256"] = digest({k: spec[k] for k in ("board", "authority")})
    return spec


def example(end=3000, name="wire", net="A"):
    b = board()
    b["lines"] = [line([0, 3000], [end, 3000], net=net, name=name)]
    auth = dict(id=name, generated_sha256=digest(b["lines"][0]), locked=False)
    return seal(dict(board=b, authority=[auth], jobs=[[name, [800, 600, 400]]], margin=0))


class Widen(TestCase):
    def check(self, spec, widths):
        seal(spec)
        original = deepcopy(spec)
        result = widen(spec)
        self.assertEqual(spec, original)
        self.assertEqual(widen(spec), result)
        self.assertFalse(result["release_allowed"])
        self.assertEqual(result["input_sha256"], digest(spec))
        self.assertEqual([r["after"] for r in result["changes"]], widths)
        current = deepcopy(spec["board"])
        for row in result["changes"]:
            obj = next(o for o in current["lines"] if o["id"] == row["id"])
            self.assertEqual(row["before"], obj["width"])
            obj["width"] = row["after"]
        self.assertFalse(check_rules(current)["violations"])
        return [r["reason"] for r in result["retained"]]

    def test_relabel_and_round_end(self):
        for spec in (example(), example(name="renamed", net="B")):
            self.assertEqual(self.check(spec, [800]), [])
        self.check(example(4100), [600])  # 800 wide just touches keepout.
        self.check(example(4099), [800])
        self.assertEqual(self.check(example(4300), []), ["keepout"])

    def test_priority_and_separation(self):
        spec = example()
        other = line([0, 3620], [3000, 3620], net="B", name="cold")
        spec["board"]["lines"].append(other)
        spec["authority"].append(dict(id="cold", generated_sha256=digest(other), locked=False))
        spec["jobs"].append(["cold", [800, 600, 400]])
        self.assertEqual(self.check(spec, [800]), ["clearance"])
        spec["jobs"].reverse()
        self.assertEqual(widen(spec)["changes"][0]["id"], "cold")
        spec["margin"] = 1
        self.check(spec, [600])

    def test_contact_and_pad_width(self):
        spec = example()
        spec["board"]["vias"] = [via(800, 3500)]
        self.assertEqual(self.check(spec, [400]), [])
        spec["board"]["vias"] = []
        spec["board"]["pads"][0]["box"] = [0, 2800, 600, 3200]
        self.check(spec, [400])
        spec["board"]["pads"][0]["net"] = None
        spec["board"]["pads"][0]["box"] = [0, 3420, 600, 3820]
        spec["board"]["pads"].append(dict(board()["pads"][0], id="new"))
        self.check(spec, [600])
        spec["margin"] = 1
        self.check(spec, [400])

    def test_drilling_and_board_edge(self):
        spec = example()
        spec["board"]["holes"] = [dict(id="cut", center=[1500, 3900], drill=600)]
        self.check(spec, [600])
        spec["board"]["holes"] = []
        spec["board"]["vias"] = [dict(via(1100, 3650), net="B")]
        self.check(spec, [600])
        spec["board"]["vias"] = []
        spec["board"]["lines"][0]["start"] = [-500, 3000]
        spec["authority"][0]["generated_sha256"] = digest(spec["board"]["lines"][0])
        self.check(spec, [400])

    def test_layers_and_domain(self):
        spec = example()
        spec["board"]["copper"] = [dict(id="patch", layer="back", box=[200, 2500, 500, 3300], net="B")]
        self.check(spec, [800])
        spec["board"]["copper"][0].update(layer="front", box=[200, 3350, 500, 3800])
        self.check(spec, [400])
        spec = example()
        obj = spec["board"]["lines"][0]
        obj.update(start=[2400, 7000], end=[4400, 7000])
        spec["authority"][0]["generated_sha256"] = digest(obj)
        spec["board"]["lines"].append(line([6100, 6500], [6100, 7100], net="C", name="island", layer="back"))
        self.assertEqual(self.check(spec, []), ["isolation"])

    def test_edit_and_lock(self):
        spec = example()
        spec["board"]["lines"][0]["end"] = [3010, 3000]
        with self.assertRaises(ValueError):
            widen(spec)
        self.assertEqual(self.check(spec, []), ["edited"])
        spec["authority"][0]["locked"] = True
        with self.assertRaises(ValueError):
            widen(spec)
        self.assertEqual(self.check(spec, []), ["locked"])
        spec["authority"].clear()
        self.assertEqual(self.check(spec, []), ["unowned"])

    def test_exact_sections_and_later_obstacle(self):
        spec = example()
        spec["board"]["vias"] = [dict(via(1500, 3560), net="B")]
        spec["jobs"][0] = ["wire", [800, 600], 1000]
        second = line([0, 3620], [250, 3620], net="B", name="next")
        spec["board"]["lines"].append(second)
        spec["jobs"].append(["next", [400]])
        spec["authority"].append(dict(id="next", generated_sha256=digest(second), locked=False))
        result = widen(seal(spec))
        self.assertEqual(result["retained"][0]["reason"], "clearance")
        pieces = result["changes"][0]["pieces"]
        self.assertEqual([p["width"] for p in pieces], [800, 200, 800])
        self.assertEqual([p["start"][0] for p in pieces], [0, 1000, 2000])
        b = spec["board"]
        b["lines"] = [second] + [line(q["start"], q["end"], width=q["width"], name=str(i))
                                 for i, q in enumerate(pieces)]
        self.assertFalse(check_rules(b)["violations"])

    def test_reversed_and_diagonal_segments(self):
        spec = example()
        obj = spec["board"]["lines"][0]
        obj.update(start=[3000, 5500], end=[0, 2500])
        spec["authority"][0]["generated_sha256"] = digest(obj)
        spec["jobs"][0].append(600)
        spec["board"]["vias"] = [via(1850, 3650)]  # 495 from the diagonal
        result = widen(seal(spec))
        pieces = result["changes"][0]["pieces"]
        start = obj["start"]
        for row in pieces:
            self.assertEqual(start, row["start"])
            end = row["end"]
            self.assertEqual(end[1] - end[0], 2500)
            self.assertGreater(start[0], end[0])
            self.assertGreaterEqual(2 * (start[0] - end[0])**2, 600**2)
            start = end
        self.assertEqual(start, obj["end"])
        pieces[0]["start"][0] += 1
        self.assertEqual(obj["start"], [3000, 5500])

    def test_lattice_and_no_split_without_request(self):
        spec = example()
        spec["board"]["vias"] = [via(1500, 3500)]
        self.check(spec, [400])
        spec["jobs"][0].append(5000)
        self.check(spec, [400])
        # Co-prime displacement has no interior point in integer micrometres.
        spec["jobs"][0][-1] = 10
        obj = spec["board"]["lines"][0]
        obj["end"] = [3000, 3001]
        spec["authority"][0]["generated_sha256"] = digest(obj)
        self.check(spec, [400])

    def test_reject_bad_requests(self):
        for mutate in (
                lambda s: s["authority"].append(s["authority"][0]),
                lambda s: s["authority"][0].update(locked=1),
                lambda s: s["authority"][0].update(generated_sha256="missing"),
                lambda s: s["board"]["rules"].update(clearance=1),
                lambda s: s.update(margin=-1),
                lambda s: s.update(margin=True),
                lambda s: s.update(jobs=[["other", [600]]]),
                lambda s: s.update(jobs=[["wire", [400, 500]]]),
                lambda s: s.update(jobs=[["wire", [400], False]]),
                lambda s: s.update(jobs=[["wire", [400], -1]]),
                lambda s: s.update(jobs=[["wire", [400, 200]]]),
                lambda s: s.update(jobs=[["wire", [True]]]),
                lambda s: s["jobs"].append(s["jobs"][0])):
            spec = example()
            mutate(spec)
            with self.subTest(mutation=mutate), self.assertRaises(ValueError):
                widen(seal(spec))
