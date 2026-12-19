"""Small hand-specified trees with independently known geometric lower bounds."""
from copy import deepcopy
import unittest

from copperpact.sheet import leads
from copperpact.terminals import ends
from copperpact.tracks import Board
from copperpact.wire_quality import quality


RIGHT,LEFT,DOWN,UP = (1,0),(-1,0),(0,-1),(0,1)


def board():
    return Board(dict(box=[0,200,210,200]))


class BranchTests(unittest.TestCase):
    def tree(self,terminals,name="S"):
        sheet=board()
        parts=[]
        for i,(p,(dx,dy)) in enumerate(terminals):
            sheet.obstacles.add(p)
            sheet.exits.add((p[0]+5*dx,p[1]+5*dy))
            parts.append(dict(ref=str(i),points=[list(p)],pins=[name]))
        sheet.tree(name,terminals)
        route,=sheet.routes
        self.assertEqual(route["net"],name)
        self.assertTrue(route["label"])
        self.assertEqual(len(route["branches"]),len(terminals)-2)
        line=[]
        for chain in (route["line"],*route["branches"]):
            for i in range(0,len(chain)-2,2):
                line.extend(chain[i:i+4])
        obs=dict(parts=parts,wires=[dict(id="one",net=name,line=line)])
        self.assertEqual(leads(obs),{"one":None})
        vertices=ends(obs)
        for (x,y),(dx,dy) in terminals:
            (_,_,(u,v)),=vertices[x,y]
            self.assertGreater((u-x)*dx+(v-y)*dy,0)
        self.assertTrue(all(len(edges)<=3 for edges in vertices.values()))
        return route,quality(obs)

    def test_nearest_pair_is_not_always_the_best_trunk(self):
        # The two horizontal leaves have different heights. A tee on the
        # vertical spine reaches the bounding-box lower bound with one turn.
        for x in (70,90,115):
            terms=[((20,60),RIGHT),((180,110),LEFT),((x,150),DOWN)]
            first,stats=self.tree(terms,"CLK")
            self.assertEqual(stats,dict(length=250,segments=4,bends=1,junctions=1,crossings=0))
            other,_=self.tree(terms[::-1],"RUN")
            self.assertEqual(first["line"],other["line"])
            self.assertEqual(first["branches"],other["branches"])

    def test_four_arms_share_two_explicit_tees(self):
        terms=[((20,50),RIGHT),((180,120),LEFT),((140,150),DOWN),((90,20),UP)]
        _,stats=self.tree(terms,"CONTROL_PATH")
        self.assertEqual(stats,dict(length=290,segments=6,bends=1,junctions=2,crossings=0))

    def test_blocked_axial_trunk_can_become_a_branch(self):
        sheet=board()
        sheet.obstacles.add((30,80))
        sheet.tree("S",[((20,80),RIGHT),((150,80),LEFT),((70,150),DOWN)])
        route,=sheet.routes
        branch,=route["branches"]
        self.assertEqual(branch[:4],[20,80,25,80])
        self.assertIn(tuple(branch[-2:]),list(zip(route["line"][::2],route["line"][1::2]))[1:-1])
        self.assertNotIn((30,80),sheet.lines)

    def test_branch_can_leave_blank_space_along_its_own_tree(self):
        sheet=board()
        trunk={(x,80) for x in range(35,130,5)}
        path=sheet.path(((20,85),RIGHT),{(140,85):None},trunk,nearby=trunk)
        self.assertTrue(path)
        self.assertTrue(all(abs(y-80)>=10 for x,y in path if 35<=x<=125))

    def test_only_the_straight_interior_of_a_barrier_may_be_crossed(self):
        sheet=board()
        sheet.lines={(100,y) for y in range(5,175,5)}
        args=(((20,80),RIGHT),{(180,80):None},set())
        self.assertIsNone(sheet.path(*args))
        sheet.straight[100,95]=False
        path=sheet.path(*args)
        self.assertEqual(set(path)&sheet.lines,{(100,95)})
        i=path.index((100,95))
        self.assertEqual(path[i-1:i+2],[(95,95),(100,95),(105,95)])

    def test_failure_leaves_wire_label_and_pin_reservations_intact(self):
        sheet=board()
        sheet.exits={(25,70),(175,70)}
        sheet.obstacles={(x,y) for x in range(5,210,5) for y in range(5,175,5) if y!=70}
        before=deepcopy(vars(sheet))
        for terms in ([((20,70),RIGHT),((180,70),LEFT)],
                      [((20,70),RIGHT),((20,70),UP)],
                      [((0,70),RIGHT),((180,70),LEFT)]):
            with self.assertRaises(ValueError):
                sheet.tree("FAULT",terms)
            self.assertEqual(vars(sheet),before)
