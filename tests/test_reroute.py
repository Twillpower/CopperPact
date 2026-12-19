"""Exercise the revision entry point with an independent, hand-wired two-pin pair."""
from copy import deepcopy
from contextlib import nullcontext
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from copperpact.drawing import reopen
from copperpact.library import EdaError
from copperpact.preservation import topology
from copperpact.revision import merge, revise
from copperpact.sheet import prepare, verify
from copperpact.terminals import crossings, ends
from tests.test_sheet import fixture, readback
from tests.test_revision import request


def pair():
    job, obs = prepare(*fixture()),readback()
    obs["page"] = "paper"
    shape = dict(body=[-10,-12,0,12],pins=[[0,-10,"right"],[0,10,"right"]])
    job["page"].update(style="functional.v3",shapes={"C1":shape},rails={},index=[])
    job["parts"]["other"]["rotation"] = 180
    obs["parts"][1]["rotation"] = 180
    obs["parts"][1]["points"].reverse()
    obs["wires"] = [dict(id=n,net=n,line=[115,y,240,y]) for n,y in (("A",650),("B",670))]
    labels = {n:dict(id=n+"-tag",net=n,at=[185,y],rotation=0,align="LEFT_BOTTOM")
              for n,y in (("A",650),("B",670))}
    attrs = {p["primitive"]:{name:dict(id=p["primitive"]+name,offset=[-5,dy],rotation=0,align=None)
                            for name,dy in (("Designator",20),("Name",-30))} for p in obs["parts"]}
    return job,obs,dict(attributes=attrs,locked=[],labels=labels)


class RerouteTests(unittest.TestCase):
    def setUp(self):
        self.job,self.obs,self.guard = pair()
        self.assertTrue(verify(self.job,self.obs)["consistent"])
        self.change = request(moves={"first":[105,690]})

    def test_two_pins_retain_other_end_and_label_in_either_direction(self):
        for y in (630,690):
            change = request(moves={"first":[105,y]})
            job,after,moves,_ = merge(self.job,self.obs,self.obs,change,guard=self.guard)
            self.assertTrue(verify(job,after)["consistent"])
            self.assertFalse(crossings(after))
            self.assertEqual(topology(self.obs),topology(after))
            for w in moves[0]["wires"]:
                self.assertEqual(len(w["line"]),12)
                self.assertEqual(w["line"][-2:],w["old"][-2:])
                self.assertEqual(w["line"][1],w["line"][3])
                self.assertIn(tuple(w["old"][-2:]),ends(after))
            self.assertEqual(self.obs,pair()[1])

    def test_reject_contention_on_same_wire_and_same_component(self):
        edited = deepcopy(self.obs)
        edited["wires"][0]["line"] = [115,650,155,650,155,650,155,630,155,630,170,630,
                                       170,630,170,650,170,650,240,650]
        with self.assertRaisesRegex(ValueError,"导线已有人工变动"):
            merge(self.job,self.obs,edited,self.change,guard=self.guard)
        _,edited,_,_ = merge(self.job,self.obs,self.obs,self.change,guard=self.guard)
        for change in (request(moves={"first":[115,660]}),request(moves={"first":[125,655]})):
            with self.assertRaisesRegex(ValueError,"同对象冲突"):
                merge(self.job,self.obs,edited,change,guard=self.guard)
        with self.assertRaisesRegex(ValueError,"导线已有人工变动"):
            merge(self.job,self.obs,edited,request(allow=["other"],moves={"other":[245,660]}),
                  guard=self.guard)

    def test_manual_label_can_block_the_required_escape(self):
        ref = self.obs["parts"][0]["primitive"]
        self.guard["attributes"][ref]["Name"]["offset"] = [5,6]
        with self.assertRaises(ValueError):
            merge(self.job,self.obs,self.obs,self.change,guard=self.guard)

    def test_stale_protected_state_blocks_before_clone(self):
        snap = (self.job,self.obs,{},"file")
        state = {p["primitive"]:"part" for p in self.obs["parts"]}
        state.update(A="one",B="two",frame="text")
        with patch("copperpact.revision.snapshot",return_value=snap), \
                patch("copperpact.revision.saved_guard",return_value=self.guard), \
                patch("copperpact.revision.page_state",return_value=state), \
                patch("copperpact.revision.clone") as clone:
            plan = revise("base","current",self.change)
            self.assertEqual(set(plan["rerouted"]),{"A","B"})
            state["frame"] = "edited"
            with self.assertRaisesRegex(ValueError,"失效"):
                revise("base","current",self.change,plan["approval"])
            clone.assert_not_called()

    def test_unexpected_native_style_change_prevents_report(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        project = Mock(folder=root)
        project.opened.return_value = nullcontext()
        proof = dict(page="paper",ids={p["ref"]:p["primitive"] for p in self.obs["parts"]})
        from tests.test_recovery import PNG_BASE64
        obs = dict(self.obs,preview=PNG_BASE64)
        with patch("copperpact.drawing.invoke",return_value=obs), \
                patch("copperpact.pageguard.page_state",return_value={"art":"changed"}):
            with self.assertRaisesRegex(EdaError,"原生改动"):
                reopen(project,self.job,proof,"mock",expected=self.obs,retained={"art":"old"})
        self.assertFalse((root/"report.json").exists())
