"""Geometry and topology invariants using only synthetic symbols."""
from copy import deepcopy
import unittest

from copperpact.layout import compose
from copperpact.placement import pins_at
from copperpact.routing import route
from copperpact.sheet import leads, prepare, verify
from copperpact.tracks import Board
from tests.test_sheet import fixture, readback


def circuit(keys=("node","link","sink"),name="SIGNAL"):
    # Two opposed single-pin ports and a third port at the end of a tap.
    parts={k:dict(code=str(i),ref="X"+str(11+i),pins=[name],binding={"name":"port"})
           for i,k in enumerate(keys)}
    shape=dict(body=[-10,-5,10,5],pins=[[-20,0,"left"]])
    shapes={v["code"]:shape for v in parts.values()}
    shapes["2"]=dict(body=[-5,-10,5,10],pins=[[0,20,"top"]])
    spec=dict(sections=[["channel",[list(keys[:2]),[keys[2]]]]],rotation={keys[2]:0})
    page=compose(parts,spec,{},shapes=shapes)
    native={p["ref"]:list(pins_at(p,shapes[p["code"]])) for p in parts.values()}
    return dict(page=page,parts=parts),native


class MeasuredTests(unittest.TestCase):
    def test_equal_netlist_with_isolated_stubs_is_not_a_continuous_path(self):
        job = prepare(*fixture())
        obs = readback()
        job["page"].update(style="functional.v2", index=[], shapes={
            "C1":dict(pins=[[0,-10,"bottom"],[0,10,"top"]], body=[-5,-5,5,5])})
        checks = verify(job,obs)["checks"]
        self.assertEqual(checks["readback_reference"], [])
        self.assertEqual({issue["net"] for issue in checks["binding"]
                          if issue["field"]=="split_local_net"}, {"A","B"})

    def test_reject_large_symbol_and_duplicate_members(self):
        job, _ = circuit()
        data = deepcopy(job["page"]["shapes"])
        data["0"]["pins"][0][0] = -1250
        with self.assertRaisesRegex(ValueError,"偏离网格"):
            compose(job["parts"],{}, {}, shapes=data)
        with self.assertRaisesRegex(ValueError,"重复"):
            compose(job["parts"],dict(sections=[["field",[["node","node"]]]]),
                    {}, shapes=job["page"]["shapes"])

    def test_index_of_cross_zone_signals_skips_rails(self):
        job, _ = circuit()
        for part in job["parts"].values():
            part["pins"].append("RETURN")
        from copperpact.placement import signal_index
        job["parts"]["sink"]["group"] = 1
        index = signal_index(job["parts"],{"RETURN":"AnalogGround"})
        self.assertEqual(len(index),1)
        self.assertEqual(index[0][0],"SIGNAL")
        self.assertIn("02   X13.1", index[0][1])

    def test_named_tree_one_native_group(self):
        job,pins=circuit()
        path,=route(job,pins)
        self.assertEqual(path["net"],"SIGNAL")
        self.assertTrue(path["label"])
        branch,=path["branches"]
        self.assertIn(tuple(branch[-2:]),list(zip(path["line"][::2],path["line"][1::2]))[1:-1])
        segments=[]
        for points in (path["line"],branch):
            for i in range(0,len(points)-2,2):
                segments.extend(points[i:i+4])
        obs=dict(parts=[dict(ref=p["ref"],pins=["SIGNAL"],points=[pins[p["ref"]][0][:2]])
                        for p in job["parts"].values()],
                 wires=[dict(id="w",net="SIGNAL",line=segments)])
        self.assertEqual(leads(obs),{"w":None})
        self.assertEqual(job["page"]["style"],"functional.v3")

    def test_not_keyed_on_identity_or_iteration_order(self):
        a,pins=circuit()
        b,other=circuit(("xxx","yyy","zzz"),"SENSOR")
        b["parts"]=dict(reversed(list(b["parts"].items())))
        self.assertEqual(pins,other)
        self.assertEqual(route(a,pins)[0]["line"],route(b,other)[0]["line"])
        self.assertEqual(route(a,pins)[0]["branches"],route(b,other)[0]["branches"])

    def test_fail_closed(self):
        job,pins=circuit()
        for i,value in enumerate((100,135,"top")):
            changed=deepcopy(pins)
            changed["X11"][0][i]=value
            with self.assertRaisesRegex(ValueError,"几何不符"):
                route(job,changed)
        with self.assertRaisesRegex(ValueError,"符号几何"):
            compose(job["parts"],{}, {}, shapes={})

    def test_vertical_power_clearance(self):
        for flag, sign in (("Power",1),("AnalogGround",-1)):
            board=Board(dict(box=[0,180,180,180]))
            board.stub("SUPPLY",((80,100),(0,sign)),flag)
            self.assertIn((80,100+20*sign),board.ink)
            self.assertNotIn((80,100+10*sign),board.ink)

    def test_body_clearance_includes_unconnected_pins(self):
        board = Board(dict(box=[0, 180, 180, 180]))
        shape = dict(body=[-5, -5, 5, 5], pins=[[-20, 0, "left"]])

        def reserve(ref, x):
            part = dict(at=[x, 60], rotation=0, ref=ref, pins=[None])
            board.reserve(part, shape, list(pins_at(part, shape)))

        reserve("X1", 60)
        with self.assertRaisesRegex(ValueError, "重叠"):
            reserve("X2", 80)
        with self.assertRaisesRegex(ValueError, "越出"):
            reserve("X3", 175)
        reserve("X4", 90)

    def test_tap_start_cannot_pierce_existing_line(self):
        for x,works in [(45,False),(50,True)]:
            board=Board(dict(box=[0,180,180,180]))
            terminals=[((40,80),(1,0)),((140,80),(-1,0)),((x,85),(0,-1))]
            if works:
                board.tree("S",terminals)
                self.assertEqual(board.routes[0]["branches"],[[50,85,50,80]])
            else:
                with self.assertRaises(ValueError):
                    board.tree("S",terminals)
