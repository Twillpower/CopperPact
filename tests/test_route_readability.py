"""Hand-built orthogonal paths and rail tips, without a generator or editor."""
import unittest

from copperpact.preservation import topology
from copperpact.revision import translate
from copperpact.shorten import _shorten, _spread
from copperpact.terminals import check_clearance, ends


def tip(kind="AnalogGround", *, named=False, x=110):
    y = 115 if kind=="Power" else 85
    source = dict(ref="P",primitive="source",pins=["V"],at=[60,100],points=[[60,100]])
    wire = dict(id="spur",net="V" if named else "",line=[x,y,x,100, 60,100,x,100])
    obs = dict(parts=[source],wires=[wire])
    shape = dict(body=[-10,-5,0,5],pins=[[0,0,"right"]])
    frame = dict(box=[10,200,250,180])
    page = dict(style="functional.v3",frames=[frame],shapes={"pad":shape},rails={"V":kind})
    part = dict(ref="P",at=[60,y],pins=["V"],code="pad",group=0,rotation=0,binding=dict(name="v"))
    attrs = {name:dict(id=name,offset=[-10,dy],align=None,rotation=0)
             for name,dy in (("Name",-20),("Designator",20))}
    labels = {"spur":dict(id="tag",net="V",at=[x,y],rotation=0)} if named else {}
    guard = dict(labels=labels,locked=[],attributes={"source":attrs})
    return dict(page=page,parts={"key":part}),obs,guard


def move(job,obs,guard,**options):
    return translate(obs,{"P":job["parts"]["key"]["at"]},job=job,guard=guard,**options)[0]


class RailTests(unittest.TestCase):
    def test_side_entry_cannot_reverse_an_existing_approach(self):
        line = [60,115,80,115, 80,115,80,100, 80,100,130,100,
                130,100,130,115, 130,115,110,115]
        wire = dict(id="stub",net="",line=line)
        _shorten(dict(wires=[wire]),wire,(60,115),(0,0,160,150),{(60,115)},{},set())
        [(key,_,p)] = ends(dict(wires=[wire]))[110,115]
        self.assertGreaterEqual(p[0],110)

    def test_aligned_ground_and_power_keep_tip_and_remove_reversal(self):
        for kind,y in (("AnalogGround",85),("Power",115)):
            job,obs,guard = tip(kind)
            after = move(job,obs,guard)
            self.assertEqual(after["wires"][0]["line"],[60,y,110,y])
            self.assertEqual(topology(after),topology(obs))
            check_clearance(job,after,guard)
            self.assertEqual((job,obs,guard),tip(kind))

    def test_offset_ground_leaves_room_for_the_glyph(self):
        job,obs,guard = tip()
        job["parts"]["key"]["at"] = [60,80]
        after = move(job,obs,guard)
        self.assertEqual(after["wires"][0]["line"],[60,80,100,80, 100,80,100,85, 100,85,110,85])
        check_clearance(job,after,guard)

    def test_named_tip_keeps_its_approach_even_on_a_supply_net(self):
        job,obs,guard = tip("Power",named=True)
        after = move(job,obs,guard)
        [(key,_,previous)] = ends(after)[110,115]
        self.assertEqual(key,"spur")
        self.assertEqual(previous[0],110)
        self.assertLess(previous[1],115)

    def test_cannot_collapse_onto_an_overlong_terminal(self):
        job,obs,guard = tip(x=140)
        after = move(job,obs,guard)
        self.assertGreater(len(after["wires"][0]["line"]),4)
        self.assertEqual(topology(obs),topology(after))

    def test_unverified_locked_or_hand_edited_stubs_stay_protected(self):
        job,obs,guard = tip()
        with self.assertRaisesRegex(ValueError,"锁定"):
            move(job,obs,dict(guard,locked=["spur"]))
        with self.assertRaisesRegex(ValueError,"人工"):
            move(job,obs,guard,protected={"spur"})
        job["page"]["rails"] = {}
        with self.assertRaisesRegex(ValueError,"电源"):
            move(job,obs,guard)

    def test_crossed_group_skips_even_a_clear_shortcut(self):
        job,obs,guard = tip()
        obs["parts"][0].update(at=[60,85],points=[[60,85]])
        job["parts"]["key"]["at"] = [55,85]
        rest = [90,85,90,100, 90,100,110,100, 110,100,110,85]
        obs["wires"][0]["line"] = [60,85,90,85,*rest]
        obs["wires"].append(dict(id="across",net="Z",line=[80,50,80,130]))
        obs["parts"].append(dict(ref="Q",primitive="peer",pins=["Z"],at=[80,50],points=[[80,50]]))
        job["parts"]["other"] = dict(job["parts"]["key"],ref="Q",pins=["Z"],at=[80,50],rotation=90)
        guard["labels"]["across"] = dict(id="tag",net="Z",at=[80,130],rotation=0)
        guard["attributes"]["peer"] = {name:dict(field,id="peer"+name,offset=[20,10*i])
                                        for i,(name,field) in enumerate(guard["attributes"]["source"].items())}
        after = move(job,obs,guard)
        self.assertEqual(after["wires"][0]["line"],[55,85,90,85,*rest])
        self.assertEqual(after["wires"][1],obs["wires"][1])


def adjust(line, other, start, pins, anchor, blocked=()):
    wire = dict(id="signal",net="S",line=line)
    obs = dict(wires=[wire,dict(id="fixed",net="F",line=other)])
    labels = {"signal":dict(at=anchor)}
    _shorten(obs,wire,start,(0,0,150,150),set(pins),labels,set(blocked))
    return wire["line"]


class SpacingTests(unittest.TestCase):
    def test_collinear_splits_do_not_slide(self):
        path = [(0,0),(5,0),(10,0),(30,0)]
        self.assertEqual(_spread(path,set(),set(),(0,0,50,50),None),path)

    def test_two_grid_steps_between_parallel_runs_in_both_axes(self):
        for vertical in (False,True):
            def point(x,y):
                return (y,x) if vertical else (x,y)
            start,goal = point(30,20),point(90,50)
            a,b = point(75,20),point(75,50)
            c,d = point(80,20),point(80,50)
            line = [*b,*a, *goal,*b, *a,*start]
            fixed = [*point(70,30),*point(70,60)]
            result = adjust(line,fixed,start,[start,goal],point(45,20))
            self.assertEqual(result,[*start,*c, *c,*d, *d,*goal])

    def test_anchor_or_obstacle_wins_over_more_space(self):
        line = [30,20,75,20, 75,20,75,50, 75,50,90,50]
        for anchor,blocked in (((75,40),set()),((45,20),{(80,40)})):
            result = adjust(line,[70,30,70,60],(30,20),[(30,20),(90,50)],anchor,blocked)
            self.assertEqual(result,line)

    def test_short_run_at_a_fixed_tee_keeps_untouched_branches(self):
        branches = [90,50,90,35, 110,50,90,50]
        line = [30,20,85,20, 85,20,85,50, 85,50,90,50,*branches]
        result = adjust(line,[25,65,40,65],(30,20),[(30,20),(90,35),(110,50)],(100,50))
        self.assertEqual(result,[30,20,80,20, 80,20,80,50, 80,50,90,50,*branches])

    def test_a_forced_single_cell_run_must_not_reverse_either_pin(self):
        line = [30,20,35,20, 35,20,35,50, 35,50,40,50]
        result = adjust(line,[10,70,35,70],(30,20),[(30,20),(40,50)],(35,20))
        self.assertEqual(result,line)
