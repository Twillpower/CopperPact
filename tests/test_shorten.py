"""Independent terminal graphs, no generated pages or client required."""
from copy import deepcopy
import unittest

from copperpact.revision import expected_guard, merge, translate
from copperpact.shorten import _check_labels, _direct
from copperpact.terminals import check_tracks, edges, guard_from_page, side_entries
from copperpact.tracks import Board
from copperpact.wire_quality import quality
from tests.test_batch_moves import both
from tests.test_reroute import pair
from tests.test_revision import request
from tests.test_terminal_moves import evidence, graph


class ShortenTests(unittest.TestCase):
    def setUp(self):
        self.job,self.obs,self.guard = pair()

    def test_restore_alignment_removes_obsolete_bends_regardless_of_order(self):
        for wire in self.obs["wires"]:
            y = wire["line"][1]
            wire["line"] = [165,y,165,y+30, 240,y,165,y, 165,y+30,115,y+30]
        self.job["parts"]["first"]["at"] = [115,690]
        self.obs["parts"][0].update(at=[115,690],points=[[115,680],[115,700]])
        self.obs["wires"][1]["line"] = [185,670,185,700, 240,670,185,670, 185,700,115,700]
        self.guard["labels"]["B"]["at"] = [210,670]
        for reverse in (False,True):
            if reverse:
                self.obs["wires"].reverse()
                for w in self.obs["wires"]:
                    w["line"] = [n for row in reversed(edges(w["line"])) for p in reversed(row) for n in p]
            _,after,_,_ = merge(self.job,self.obs,self.obs,request(moves={"first":[115,660]}),
                                guard=self.guard)
            self.assertEqual(quality(after),dict(length=250,segments=2,bends=0,crossings=0,junctions=0))
            for wire in after["wires"]:
                y = {"A":650,"B":670}[wire["id"]]
                self.assertEqual(edges(wire["line"]),[((115,y),(240,y))])

    def test_do_not_discard_bends_to_extend_a_long_lead(self):
        for wire,dy in zip(self.obs["wires"],(-10,10)):
            y = wire["line"][1]
            wire["line"] = [115,y,155,y, 155,y,155,y+dy, 155,y+dy,170,y+dy,
                            170,y+dy,170,y, 170,y,240,y]
        with self.assertRaisesRegex(ValueError,"长度"):
            merge(self.job,self.obs,self.obs,request(moves={"first":[65,660]}),guard=self.guard)

    def test_follow_is_explicit_and_does_not_mutate_the_input(self):
        req = both((115,640),(240,640))
        _,fixed,_,_ = merge(self.job,self.obs,self.obs,req,guard=self.guard)
        self.assertGreater(quality(fixed)["bends"],0)
        _,after,moves,_ = merge(self.job,self.obs,self.obs,dict(req,follow_labels=True),guard=self.guard)
        self.assertEqual(quality(after)["bends"],0)
        target = expected_guard(self.guard,moves)
        for name,y in (("A",630),("B",650)):
            self.assertEqual(target["labels"][name],dict(self.guard["labels"][name],at=[185,y]))
            for part in moves:
                row = next(w for w in part["wires"] if w["id"]==name)
                self.assertEqual(row["label"],dict(id=name+"-tag",old=[185,y+20],at=[185,y]))
        self.assertEqual((self.job,self.obs,self.guard),pair())

    def test_authorization_and_manually_changed_wires_still_take_priority(self):
        req = both((115,640),(240,640),follow_labels=True)
        for options in (dict(follow_labels=1),dict(locked_wires=["B"])):
            with self.assertRaises(ValueError):
                merge(self.job,self.obs,self.obs,dict(req,**options),guard=self.guard)
        with self.assertRaisesRegex(ValueError,"人工"):
            merge(self.job,self.obs,self.obs,req,guard=self.guard,protected={"A"})
        with self.assertRaisesRegex(ValueError,"锁定"):
            merge(self.job,self.obs,self.obs,req,guard=dict(self.guard,locked=["A"]))

    def test_renamed_project_and_wires_with_different_displacements(self):
        self.job["project_id"] = "alternate"
        for wire in self.obs["wires"]:
            old = wire["id"]
            wire["id"] = "new-"+old
            self.guard["labels"][wire["id"]] = self.guard["labels"].pop(old)
        for dy in (-10,5,25):
            req = both((115,660+dy),(240,660+dy),follow_labels=True)
            req["project_id"] = self.job["project_id"]
            _,after,_,_ = merge(self.job,self.obs,self.obs,req,guard=self.guard)
            self.assertEqual([w["line"] for w in after["wires"]],
                             [[115,650+dy,240,650+dy],[115,670+dy,240,670+dy]])

    def test_vertical_arm_stops_at_a_group_boundary(self):
        wire = dict(id="lead",net="x",line=[25,10,25,30, 25,30,35,30, 35,30,35,60])
        obs = dict(parts=[dict(points=[[25,10],[35,60]])],wires=[wire])
        targets = {"lead":{0:("pin",(35,10))}}
        split = deepcopy(obs)
        split["wires"].append(dict(id="branch",line=[25,30,5,30]))
        self.assertEqual(_direct(split,{"lead":wire},targets,{},False),(set(),{}))
        self.assertEqual(_direct(obs,{"lead":wire},targets,{},False),({"lead"},{}))
        self.assertEqual(wire["line"],[35,10,35,60])

    def test_follow_does_not_let_a_label_cover_a_power_flag(self):
        obs = dict(parts=[dict(points=[[140,70]],pins=["VBUS"])],
                   wires=[dict(id="w",net="",line=[140,70,140,100])])
        guard = dict(labels={"a":dict(net="UART_TX",at=[100,100],rotation=0)})
        frames = {"p":Board(dict(box=[20,220,300,200]))}
        with self.assertRaisesRegex(ValueError,"电源"):
            _check_labels(guard,{"a":{}},frames,{"a":{0:("p",(90,100))}},obs,{"VBUS":"Power"})


class DragTests(unittest.TestCase):
    def test_blank_attribute_is_unique_and_read_only_even_on_a_new_baseline(self):
        obs = graph()
        obs["parts"] = obs["parts"][:1]
        obs["wires"][0].update(net="",line=[100,350,150,350])
        raw = evidence(obs,value="",keyVisible=False)
        raw = raw.replace(b'"valueVisible": true, "locked": false',b'"valueVisible": true')
        guard = guard_from_page(raw,obs)
        self.assertEqual(guard["blank_net"],{"tree":"a"})
        with self.assertRaisesRegex(ValueError,"只读"):
            translate(obs,{"L":[110,350]},guard=guard)
        for bad in (raw+b'|\n'+raw.split(b'|\n')[-1].replace(b'"a"',b'"more"'),
                    evidence(obs,value="",keyVisible=True),evidence(obs,value="wrong")):
            with self.assertRaises(ValueError):
                guard_from_page(bad,obs)
        with self.assertRaises(ValueError):
            guard_from_page(raw,graph())

    def test_native_side_entry_only_exempts_its_own_pin_face(self):
        shape = dict(body=[-10,-8,10,8],pins=[[20,0,"right"]])
        job = dict(page=dict(shapes={"X":shape}),
                   parts={"key":dict(at=[100,100],rotation=90,code="X")})
        obs = dict(parts=[],wires=[dict(id="lead",net="N",line=[100,120,95,120,95,120,95,140])])
        tag = {"lead":dict(at=[95,140],rotation=0,net="N")}
        ports = {(100,120)}
        side = side_entries(job,obs)
        check_tracks(obs,tag,{},set(),ports|{(95,120)},ports,side=side)
        for blocked in ({(95,125)},{(95,140)}):
            with self.assertRaisesRegex(ValueError,"穿过"):
                check_tracks(obs,tag,{},set(),ports|blocked,ports,side=side)
        other = deepcopy(obs)
        other["wires"][0]["id"] = "different"
        with self.assertRaisesRegex(ValueError,"穿过"):
            check_tracks(other,{"different":tag["lead"]},{},set(),ports|{(95,120)},ports,side=side)
        obs["wires"][0]["line"][-1] = 100
        with self.assertRaisesRegex(ValueError,"穿过"):
            check_tracks(obs,tag,{},set(),ports|{(95,120),(95,105)},ports,side=side_entries(job,obs))
