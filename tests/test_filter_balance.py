"""Independent constraints for the startup-aware two-branch review."""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from copperpact import filter_balance as balance, filter_clearance as clearance
from copperpact import filter_flow as flow, pspice, ripple


def case():
    stamp = "CPCASE_"+"C"*24
    circuit = (stamp+"\r\nResr out c 0.03\r\nC2 c 0 2200n\r\n.END\r\n").encode()
    entry = dict(stem="vin3300",vin=3.3,stamp=stamp,circuit=sha256(circuit).hexdigest())
    return ({"vin3300.cir":circuit},dict(cases=[entry]),dict(calculation=dict(cout_nf=2200)))


def sample():
    def row(values,a,b,t,u,i,w):
        return dict(values=values,nf=sum(values),unit_nf=values[-1],count=len(values),
                    native_mv=a,adapted_mv=b,native_us=t,adapted_us=u,inrush_a=i,
                    adapted_peak_a=w,worst_mv=max(a,b),voltage_ok=True,points=[])
    rows = [row([2200],50,65,190,165,.41,.55),row([4700],51,40,245,230,.44,.58),
            row([2200,4700],31,35,280,245,.46,.58),row([4700,4700],26,27,305,265,.49,.61)]
    for r in rows:
        r["eligible"] = balance.qualifies(r,rows[0],rows[-1],40,.7)
    return dict(balanced=True,goal_mv=40,candidates=rows,folder="private",project="unshared")


class Balance(TestCase):
    def test_separate_esr_and_keep_the_original_cap(self):
        inputs = case()
        files,m = balance.decks(inputs,[2200,4700])
        deck = files["vin3300.cir"]
        self.assertIn(b"Resr out c 0.03\r\nC2 c 0 2200n\r\nResr2 out cpar 0.03\r\nC2par cpar 0 4700n",deck)
        self.assertEqual(m["trial"]["total_nf"],6900)
        other,_ = balance.decks(inputs,[4700,4700])
        self.assertNotEqual(deck.splitlines()[0],other["vin3300.cir"].splitlines()[0])
        self.assertEqual(inputs,case())
        for bad in ([4700,2200],[3000],[2200,2200,2200],[4700,10000]):
            with self.assertRaises(ValueError):
                balance.decks(inputs,bad)
        with self.assertRaises(ValueError):
            ripple.variant(*inputs[:2],2200,4700,retain=True)

    def test_rebuild_requires_the_selected_branches(self):
        plan = dict(sample(),chosen=2)
        branches = [dict(ref=ref,nf=nf,code=str(nf),pins=["VHI","GND"])
                    for ref,nf in (("C6",2200),("C13",4700))]
        files,m = flow.rebuild(case(),branches,{},"unit",plan=plan)
        self.assertEqual(m["readback"],branches)
        self.assertIn(b"C2par cpar 0 4700n",files["vin3300.cir"])
        for changed in ([branches[1],branches[0]],[dict(branches[0],nf=4700),branches[1]]):
            with self.assertRaisesRegex(ValueError,"回读"):
                flow.rebuild(case(),changed,{},"unit",plan=plan)

    def test_startup_is_before_the_load_and_adaptive_deck_is_opt_in(self):
        wave = [[0],[2.96],[2.97],[2.92],[3.05]]
        self.assertEqual(balance.first90(wave,3300),.2)
        with self.assertRaises(ValueError):
            balance.first90([[0]]*11001+[[3.3]],3300)
        native = b"load pwl(0 0 1100u 0 1200u 1m)\r\n"*3+b".OPTIONS RELTOL=.001\r\n"
        reference = ".tran 100n 2.16m\n"
        self.assertNotIn(b"inrush",pspice.adapted_deck(native,reference))
        self.assertIn(b".meas tran inrush min i(Vin) from=0 to=1100u",
                      pspice.adapted_deck(native,reference,startup=True))
        with self.assertRaises(ValueError):
            pspice.adapted_deck(native.replace(b"1100u",b"1000u",1),reference,startup=True)

    def test_no_model_override_and_no_identifiers(self):
        spec = dict(available_ma=700)
        screen = sample()
        with patch.object(balance,"propose") as propose:
            answer = dict(index=2,reason="启动更快")
            propose.return_value = answer,dict(kind="codex")
            plan,decision = balance.select("兼顾启动",screen,spec,flow.SCHEMA)
            payload = json.loads(propose.call_args.args[0][1])
            self.assertEqual(payload["rows"][2],[[2200,4700],31,35,280,245,.46,.58])
            self.assertNotIn("unshared",str(propose.call_args))
            self.assertNotIn("private",str(propose.call_args))
            balance.check(plan,screen,decision)
            changed = deepcopy(screen)
            changed["candidates"][1]["adapted_us"] += 1
            with self.assertRaises(ValueError):
                balance.check(plan,changed,decision)
            for i in (-1,True,0,1,3,4,"2"):
                answer["index"] = i
                with self.assertRaises(ValueError):
                    balance.select("兼顾启动",screen,spec,flow.SCHEMA)
            propose.reset_mock()
            screen["candidates"][2]["eligible"] = False
            with self.assertRaises(ValueError):
                balance.select("兼顾启动",screen,spec,flow.SCHEMA)
            propose.assert_not_called()

    def test_no_tradeoff_against_a_hard_limit(self):
        a,_,r,b = sample()["candidates"]
        self.assertTrue(balance.qualifies(r,a,b,40,.7))
        for key,num in (("native_mv",50),("adapted_mv",65),("native_us",305),
                        ("adapted_us",267),("inrush_a",.49),("adapted_peak_a",.63),
                        ("voltage_ok",False),("count",1),("worst_mv",41)):
            self.assertFalse(balance.qualifies(dict(r,**{key:num}),a,b,40,.7),key)

    def test_worst_case_does_not_hide_a_local_regression(self):
        plan = dict(sample(),chosen=2)
        a,_,p,_ = plan["candidates"]
        a["points"] = [dict(vin=3.1,native_mv=25,adapted_mv=62)]
        p["points"] = [dict(vin=3.1,native_mv=29,adapted_mv=35)]
        text = balance.tradeoffs(plan)
        self.assertIn("3.1 V 输入下 PSpice",text)
        self.assertIn("29.000",text)
        self.assertIn("30.0 mA",text)
        self.assertIn("+50.0 mA",text)

    def test_measurements_and_recheck_are_endpoint_specific(self):
        spec = dict(available_ma=700,in_mv=3300,max_mv=3300,out_mv=3300)
        m = dict(cases=case()[1]["cases"],readback=[dict(nf=2200),dict(nf=4700)])
        point = dict(vin=3.3,sha256="abc",windows=[dict(rail="a",window="full",pp_mv=31)])
        proof = dict(voltage_ok=True,endpoints=[point])
        run = dict(vin=3.3,arise=.000245,inrush_a=.46,imax=-.58,app=.035)
        plan = dict(sample(),chosen=2)
        with patch.object(pspice,"read_wave",return_value=([[0]]*2800+[[3.1]],"abc")):
            result = balance.metrics(Path("."),m,proof,[run],spec)
            self.assertEqual(result["native_us"],280)
            self.assertEqual(result["inrush_a"],.46)
            plan["candidates"][2]["points"] = result["points"]
            self.assertEqual(balance.assess(plan,Path("."),m,proof,[run],spec)["peak_a"],.58)
            for key,value in (("inrush_a",None),("inrush_a",-.45),("inrush_a",.6),
                              ("inrush_a",.465),("vin",3.7),("arise",.0012),("imax",-.75)):
                with self.assertRaises(ValueError):
                    balance.assess(plan,Path("."),m,proof,[dict(run,**{key:value})],spec)
            with self.assertRaises(ValueError):
                balance.metrics(Path("."),m,proof,[run],dict(spec,max_mv=3500))

    def test_no_paths_from_user_data(self):
        for bad in ("../balance-left","balance-a/sim",str(Path("balance-left").resolve()),None):
            with self.assertRaises(ValueError):
                balance.folder(bad)


class NativeClearance(TestCase):
    def test_box_resolved_by_part_and_symbol_identity(self):
        def line(h,d):
            return json.dumps(h)+"||"+json.dumps(d)+"|\n"
        raw = line(dict(type="DOCHEAD"),dict(docType="SYMBOL",uuid="q"))
        part = line(dict(type="PART",id="S.2"),dict(BBOX=[-10,0,10,30]))
        obs = dict(page="p",parts=[dict(ref="X8",primitive="own",at=[100,75],rotation=270,mirror=False)])
        groups = dict(own=dict(own=(dict(type="COMPONENT"),dict(partId="S.2",x=100,y=75,
                  rotation=270,isMirror=False,yAxisDirection="up")),
                  link=(dict(type="ATTR"),dict(parentId="own",key="Symbol",value="q"))))
        with patch.object(clearance,"page_groups",return_value=groups):
            self.assertEqual(clearance.native_boxes((raw+part).encode(),obs),{"X8":(100,65,130,85)})
            for bad in (raw,raw+part*2,raw+part.replace("S.2","S.1"),raw.replace("q","x")+part):
                with self.assertRaises(ValueError):
                    clearance.native_boxes(bad.encode(),obs)

    def test_wire_and_label_both_need_space(self):
        part = dict(ref="C32",pins=["HV","AG"])
        routes = [dict(line=[165,70,140,70],net="HV",label=[145,70,0]),
                  dict(line=[195,70,220,70],net="AG",label=[200,70,0])]
        boxes = dict(X8=(100,65,130,85),C32=(175,65,185,75))
        self.assertEqual(clearance.verify(boxes,part,routes),1)
        with self.assertRaises(ValueError):
            clearance.verify(boxes,part,[dict(routes[0],line=[165,70,130,70]),routes[1]])
        with self.assertRaises(ValueError):
            clearance.verify(boxes,part,[dict(routes[0],label=[120,70,0]),routes[1]])
        with self.assertRaises(ValueError):
            clearance.verify(boxes,part,routes[::-1])
