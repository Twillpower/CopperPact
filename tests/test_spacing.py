"""Independent geometric checks on synthetic parts, without an editor or catalogue."""
from copy import deepcopy
import unittest

from copperpact.layout import compose
from copperpact.drawing import right_edges
from copperpact.placement import attributes, bounds, pins_at, text_width
from copperpact.routing import preview_routes
from copperpact.sheet import prepare, verify
from copperpact.tracks import Board
from tests.test_sheet import fixture, readback


def pair(reversed_order=True, lock=False, names=("F", "S"), keys=("left", "right")):
    parts = {k: dict(ref=f"P{i+3}", code=str(i), pins=list(names),
                     binding=dict(name="port")) for i,k in enumerate(keys)}
    if reversed_order:
        parts[keys[1]]["pins"].reverse()
    shapes = {
        "0": dict(body=[-5,-15,5,15], pins=[[15,-10,"right"],[15,10,"right"]]),
        "1": dict(body=[-5,-15,5,15], pins=[[-15,-10,"left"],[-15,10,"left"]])
    }
    spec = dict(sections=[["Bank",[list(keys)]]],
                rotation={k:0 for k in (keys if lock else keys[:1])})
    return dict(parts=parts, page=compose(parts, spec, {}, shapes=shapes))


class SpacingTests(unittest.TestCase):
    def test_native_transform_and_pin_order(self):
        p = dict(at=[100,80], rotation=90, mirror=True)
        s = dict(body=[-5,-10,10,20], pins=[[-5,-20,"bottom"],[5,-20,"bottom"]])
        self.assertEqual(bounds(p,s), (90,75,120,90))
        self.assertEqual(list(pins_at(p,s)), [[80,75,"left"],[80,85,"left"]])

    def test_inverted_free_bank_but_never_a_locked_symbol(self):
        for reverse in (False, True):
            for locked in (False, True):
                job = pair(reverse, locked)
                left,right = job["parts"].values()
                self.assertFalse(left["mirror"])
                self.assertEqual(right["mirror"], reverse and not locked)
                self.assertEqual(right["pins"], ["S","F"] if reverse else ["F","S"])
                if not locked:
                    lines = [r["line"] for r in preview_routes(job)]
                    self.assertEqual(len(lines), 2)
                    self.assertTrue(all(len(a)==4 and a[1]==a[3] for a in lines))
                    self.assertNotEqual(lines[0][1],lines[1][1])

    def test_width_not_identifiers_drives_clearance(self):
        original = pair()
        renamed = pair(names=("X","Y"), keys=("beta","alpha"))
        long = pair(names=("CHANNEL_NUMBER_ELEVEN","S"))
        def span(job):
            return max(abs(r["line"][2]-r["line"][0]) for r in preview_routes(job))
        self.assertEqual(span(original), span(renamed))
        self.assertGreater(span(long), span(original))
        self.assertGreaterEqual(span(long), text_width("CHANNEL_NUMBER_ELEVEN")+10)

    def test_attributes_and_no_crossing_pass(self):
        board = Board(dict(box=[0,220,300,220]))
        shape = dict(body=[-5,-5,5,5],pins=[[0,-15,"bottom"]])
        part = dict(at=[50,120],rotation=0,pins=[None],ref="X21",binding=dict(name="Large"))
        board.reserve(part,shape,list(pins_at(part,shape)))
        for x,y in attributes(part,shape):
            self.assertIn((x, y+(-y)%5),board.ink)
        other = dict(part, ref="X22", at=[70,120])
        with self.assertRaisesRegex(ValueError,"标注重叠"):
            board.reserve(other,shape,list(pins_at(other,shape)))
        board = Board(dict(box=[0,220,300,220]))
        board.lines = {(100,y) for y in range(40,170,5)}
        board.straight = {p:False for p in board.lines}
        path = board.path(((40,100),(1,0)), {(160,100):None}, set())
        self.assertTrue(path)
        self.assertFalse(set(path) & board.lines)

    def test_reopened_mirror_and_panel_are_checked(self):
        design,oracle,library = fixture()
        job,obs = prepare(design,oracle,library),readback()
        job["page"].update(style="functional.v3",index=[],panels=[
            dict(box=[40,520,180,80],texts=[[50,500,"Map",True]])],
            shapes={"C1":dict(body=[-5,-5,5,5],pins=[[0,-10,"bottom"],[0,10,"top"]])},
            rails={"A":"Power","B":"AnalogGround"})
        for p in job["parts"].values():
            p["mirror"] = False
        for p in obs["parts"]:
            p["mirror"] = False
        obs["notes"].append([50,500,"Map"])
        obs["frames"].append([40,520,180,80])
        self.assertTrue(verify(job,obs)["consistent"])
        for key in ("mirror","panel_text","module_frames"):
            altered = deepcopy(obs)
            if key == "mirror":
                altered["parts"][0]["mirror"] = True
            elif key == "panel_text":
                altered["notes"].pop()
            else:
                altered["frames"].pop()
            self.assertIn(key, {v["field"] for v in verify(job,altered)["checks"]["binding"]})

    def test_model_width_does_not_move_the_symbol_side_of_the_value(self):
        shape = dict(body=[-5,-10,5,10], pins=[[0,20,"top"],[0,-20,"bottom"]])
        part = dict(code="0", at=[120,120], pins=["F","S"], ref="X9", label_side="left",
                    rotation=0, binding=dict(name="short"))
        job = dict(page=dict(shapes={"0":shape}),parts={"node":part})
        edge = right_edges(job)
        for value in ("1k", "Long model name"):
            part["binding"]["name"] = value
            self.assertEqual(right_edges(job),edge)
            for (x,_), word in zip(attributes(part,shape),(part["ref"],value)):
                self.assertEqual(x+text_width(word),edge["X9"])
                self.assertLess(edge["X9"],115)

    def test_spare_space_has_traceable_pin_tables_within_page(self):
        job = pair()
        parts = job["parts"]
        layout = dict(sections=[["First",[["left"]]],["Second",[["right"]]]])
        page = compose(parts,layout,{},shapes=job["page"]["shapes"])
        self.assertEqual(len(page["panels"]),3)
        for table in page["panels"]:
            x,y,w,h = table["box"]
            self.assertTrue(35 <= x < x+w <= 1145 and 205 <= y-h < y <= 755)
            self.assertTrue(all(f["box"][1]-f["box"][3] > y for f in page["frames"]))
            for a,b,value,_ in table["texts"]:
                self.assertTrue(x < a < a+text_width(value) < x+w and y-h < b < y)
        for p,t in zip(parts.values(),page["panels"][1:]):
            self.assertEqual([v[2] for v in t["texts"][2::2]],p["pins"])
            self.assertIn(p["ref"], t["texts"][0][2])

    def test_vertical_branch_clears_the_pin_envelope(self):
        parts = {k:dict(ref=f"X{i+1}",code=k,pins=nets,binding=dict(name="item"))
                 for i,(k,nets) in enumerate([("feed",["A"]), ("hub",["A","B",None]),
                                               ("branch",["A","B"])])}
        shapes = {
            "feed": dict(body=[-10,-10,10,10],pins=[[20,0,"right"]]),
            "hub": dict(body=[-15,-10,15,10],
                        pins=[[-25,0,"left"],[0,-20,"bottom"],[0,20,"top"]]),
            "branch": dict(body=[-5,-10,5,10],pins=[[0,20,"top"],[0,-20,"bottom"]])
        }
        spec = dict(sections=[["Network",[["feed","hub"],["branch"]]]],rotation={"branch":0})
        page = compose(parts,spec,{},shapes=shapes)
        west = min(p[0] for p in pins_at(parts["hub"],shapes["hub"]))
        east = bounds(parts["branch"],shapes["branch"])[2]
        self.assertGreaterEqual(west-east,25)
        self.assertEqual(parts["branch"]["label_side"],"left")
        self.assertEqual(len(preview_routes(dict(parts=parts,page=page))),2)

    def test_title_block_clearance_on_a_tall_sheet(self):
        def stack(count):
            parts = {str(i):dict(ref=f"P{i+1}",code="0",pins=[None],
                                 binding=dict(name="one")) for i in range(count)}
            shape = dict(body=[-280,-10,280,10],pins=[[290,0,"right"]])
            return compose(parts,dict(sections=[["block "+k,[[k]]] for k in parts]),
                           {},shapes={"0":shape})
        page = stack(4)
        self.assertTrue(all(f["box"][1]-f["box"][3] >= 205 for f in page["frames"]))
        with self.assertRaisesRegex(ValueError,"拆页"):
            stack(5)
