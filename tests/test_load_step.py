"""Separate physical assertions for step profiles and user-routed native wires."""
from copy import deepcopy
from unittest import TestCase
from unittest.mock import patch

from copperpact import dual_dialog, joint, load_step, mixed, rail_change
from copperpact.contract import digest
from copperpact.manual_power import project_edits, protected_refs


class LoadStep(TestCase):
    def setUp(self):
        self.text = ("测控板三路电源，输入最低 2.95 V，输入最高 3.4 V，供电能力 2 A，环境 25 ℃。"
                     "A 路输出 4.7 V，A 路负载 12 mA，B 路输出 3 V，B 路负载 9 mA，"
                     "C 路输出 1.8 V，C 路负载 320 mA，容差 ±5%，"
                     "A 路纹波上限 60 mV，C 路纹波上限 10 mV，C 路效率目标 80%。"
                     "三路负载同时阶跃从 40% 升到满载再降回 40%。")
        self.proposal = dict(mode="design",questions=[],summary="同步阶跃",sources=["VIN","VHI"],
                             in_mv=2950,max_mv=3400,out_mv=4700,aux_mv=3000,third_mv=1800,third="Buck",
                             inductor=["SW","VOUT"],upper=["VOUT","FB"],lower=["FB","GND"],
                             cin=["VIN","GND"],cout=["VOUT","GND"])
        self.spec = dual_dialog.interpret([self.text],self.proposal)

    def test_literal_ratings_and_edges(self):
        s = self.spec
        self.assertEqual(s["step_pct"],40)
        self.assertEqual(load_step.profile(s,"load_ma"),
                         "pwl(0 0 1100u 0 1200u 4.8m 1320u 4.8m 1340u 12m 1900u 12m 1920u 4.8m)")
        self.assertIn("1200u 128m",load_step.profile(s,"third_ma"))
        text = self.text.replace("测控板","控制台").replace("40%","60%")
        self.assertEqual(dual_dialog.interpret([text],self.proposal),dict(s,step_pct=60))
        half = self.text.replace("负载同时阶跃","同时").replace("40%","半载")
        self.assertEqual(dual_dialog.interpret([half],self.proposal),dict(s,step_pct=50))
        for bad in (self.text.replace("降回 40%","降回 50%"),self.text.replace("40%","99%"),
                    self.text+"恒载",self.text+"上升 3 微秒",self.text.replace("满载","80%")):
            with self.assertRaises(ValueError):
                dual_dialog.interpret([bad],self.proposal)

    def test_pinned_adapter(self):
        with patch.object(load_step,"asset",return_value=(b"foreign",dict(url=load_step.MODEL["url"]))):
            with self.assertRaises(ValueError):
                load_step.vendor(None)
        chip = dict(edition="SLVSDG1C",startup_us=800,cin_nf=4700,uh=2.2)
        b = dict(chip=chip,vendor=dict(load_step.MODEL),runs=[dict(upper=200000,lower=100000)],
                 dcr_mohm=50,cout_nf=10000)
        c = dict(feed="VIN",uh=10,upper=280000,lower=100000,ff_pf=10,cout_nf=4700,
                 cin_nf=4700,local_nf=2200,buck=b)
        names = dict(boost="TPS61040_TRANS",ldo="TLV75530P_TRANS")
        deck = joint.circuit(self.spec,c,names,3.4)
        self.assertIn("Xbuck inputc fbc swc inputc 0 stepdown",deck)
        self.assertIn("XIC en fb sw vin gnd TLV62569_TRANS",deck)
        self.assertNotIn("Bbridge",deck)
        currents = [l for l in deck.splitlines() if l.startswith("I") and "pwl(" in l]
        self.assertEqual(len(currents),3)
        self.assertTrue(all("1320u " in l and "1920u " in l for l in currents))
        for metric in load_step.metrics():
            self.assertIn(".meas tran "+metric+" ",deck)
        b["vendor"]["runtime"] = "foreign"
        with self.assertRaises(ValueError):
            joint.circuit(self.spec,c,names,3.4)
        with self.assertRaisesRegex(ValueError,"模型记录"):
            joint.check(self.spec,c,{},[])

    def test_supply_peak_and_residual(self):
        # Input decoupling can supply A/B during part of a switching cycle.
        c = dict(buck=dict(dcr_mohm=50),joint=[dict(ibus=-.31,imax=-.55,restmin=-.75,cpeak=.5)])
        runs = [dict(peak_ma=405,input_ua=180000,iterations=[dict(cases=[dict(peak=.42)])])]
        self.assertEqual(mixed.budget(self.spec,c,runs),dict(input_ua=310000,peak_ua=1250000))
        c["joint"][0]["imax"] = -1.5
        self.assertEqual(mixed.budget(self.spec,c,runs)["peak_ua"],1500000)
        for key in ("imax","restmin"):
            with self.assertRaises(ValueError):
                mixed.budget(self.spec,dict(c,joint=[dict(c["joint"][0],**{key:-2.1})]),runs)

    def test_wrong_load_droop_and_failed_recovery(self):
        row = dict(cbus=.21,cavg=.32,sourcepre=-.1,sourcepost=-.09,ibus=-.22,feedstep=3.35,
                   cpp=.005,vin=3.4,version="47")
        for key,v in zip("abc",(4.7,3,1.8)):
            row[key+"start"] = v+.02
            for window in ("pre","up","down","post"):
                for op,diff in zip(("min","avg","max"),(-.01,0,.01)):
                    row[key+window+op] = v+diff
        load_step.verify(self.spec,row,300)
        for change in (dict(cupmin=1.6),dict(adownmax=5.1),dict(cavg=.08),dict(feedstep=3.25),
                       dict(cpp=.015),dict(ibus=-.04),dict(version="other"),dict(cbus=float("inf")),
                       dict(apostmin=4.68),dict(adownavg=None),
                       dict(bpostmin=2.93,bpostavg=2.94,bpostmax=2.95)):
            with self.assertRaises(ValueError):
                load_step.verify(self.spec,dict(row,**change),300)
        del row["cupmax"]
        with self.assertRaises(ValueError):
            load_step.verify(self.spec,row,300)


class NativeBends(TestCase):
    def setUp(self):
        self.job = dict(parts=dict(port=dict(ref="J7",at=[60,50])))
        self.obs = dict(parts=[dict(ref="J7",primitive="p",pins=["VD"],at=[60,50],points=[[50,50]])],
                        wires=[dict(id="w",line=[10,50,50,50],net="VD")])
        self.base = dict(p=dict(p=(dict(type="COMPONENT",id="p"),dict(x=60,y=50))),
                         w=dict(w=(dict(type="WIRE",id="w"),dict(locked=False))))
        self.base["w"]["l"] = self.line("l",10,50,50,50)
        self.changed = deepcopy(self.base)
        group = self.changed["w"]
        del group["l"]
        for n,coords in enumerate([(10,50,10,75),(10,75,35,75),(35,75,35,50),(35,50,50,50)]):
            group[str(n)] = self.line(str(n),*coords)

    def line(self,key,x,y,u,v):
        return dict(type="LINE",id=key),dict(lineGroup="w",startX=x,startY=y,endX=u,endY=v)

    def test_only_one_route_changes(self):
        job,obs,moves = project_edits(self.job,self.obs,self.base,self.changed,[])
        self.assertEqual(self.obs["parts"],obs["parts"])
        self.assertEqual(len(obs["wires"][0]["line"]),16)
        self.assertEqual(moves[0]["ref"],"J7.1")
        self.assertEqual(protected_refs(job),{"J7"})
        self.assertEqual(job["retained_refs"],[])
        self.assertEqual(list(job["retained_wires"]),["w"])

    def test_bend_with_new_blank_label_and_empty_relevance(self):
        empty = dict.fromkeys("x y rotation color fontFamily fontSize fontWeight italic underline align "
                              "keyVisible valueVisible fillColor".split())
        empty.update(parentId="w",key="Relevance",value="[]",zIndex=0,yAxisDirection="up")
        group = self.changed["w"]
        group["rel"] = (dict(type="ATTR",id="rel"),empty)
        group["tag"] = (dict(type="ATTR",id="tag"),dict(empty,key="NET",value="",valueVisible=True,
                                                         keyVisible=False,x=22.5,y=75,zIndex=5))
        original = deepcopy(self.changed)
        job,obs,moves = project_edits(self.job,self.obs,self.base,self.changed,[])
        self.assertEqual(self.changed,original)
        self.assertIn("空网标",moves[0]["defaults"])
        for key,change in [("tag",dict(value="VB")),("tag",dict(locked=True)),("tag",dict(x=20)),
                           ("tag",dict(parentId="v")),("tag",dict(zIndex=4)),("tag",dict(keyVisible=True)),
                           ("rel",dict(value="[1]")),("rel",dict(zIndex=1)),("rel",dict(key="NET"))]:
            with self.subTest(key=key,change=change), self.assertRaises(ValueError):
                bad = deepcopy(original)
                bad["w"][key][1].update(change)
                project_edits(self.job,self.obs,self.base,bad,[])
        del group["rel"]
        with self.assertRaises(ValueError):
            project_edits(self.job,self.obs,self.base,self.changed,[])

    def test_visible_net_local_order_after_bend(self):
        label = dict(parentId="w",key="NET",value="VD",valueVisible=True,keyVisible=False,
                     x=10,y=50,locked=False,zIndex=87)
        self.base["w"]["tag"] = (dict(type="ATTR",id="tag"),label)
        group = self.changed["w"]
        group["tag"] = (dict(type="ATTR",id="tag"),dict(label,zIndex=6))
        empty = dict.fromkeys("x y rotation color fontFamily fontSize fontWeight italic underline align "
                              "keyVisible valueVisible fillColor".split())
        empty.update(parentId="w",key="Relevance",value="[]",zIndex=5,yAxisDirection="up")
        group["hidden"] = (dict(type="ATTR",id="hidden"),empty)
        original = deepcopy(self.changed)
        job,obs,moves = project_edits(self.job,self.obs,self.base,self.changed,[])
        self.assertEqual(self.changed,original)
        self.assertIn("网标层次 87 → 6",moves[0]["defaults"])
        self.assertEqual(obs["wires"][0]["net"],"VD")
        for key,changes in [
                ("tag",dict(value="VB")),("tag",dict(x=15)),("tag",dict(zIndex=5)),
                ("tag",dict(parentId="other")),("tag",dict(locked=True)),("tag",dict(zIndex=6.0)),
                ("hidden",dict(zIndex=4)),("hidden",dict(value="[1]")),("hidden",dict(valueVisible=True)),
                ("hidden",dict(key="NET")),("hidden",dict(parentId="other"))]:
            with self.subTest(key=key,changes=changes), self.assertRaises(ValueError):
                bad = deepcopy(self.changed)
                bad["w"][key][1].update(changes)
                project_edits(self.job,self.obs,self.base,bad,[])
        del self.changed["w"]["hidden"]
        with self.assertRaises(ValueError):
            project_edits(self.job,self.obs,self.base,self.changed,[])

    def test_group_lock_net_style_and_endpoints(self):
        for bad in (dict(strokeWidth=5),dict(lineGroup="z"),dict(startX=20),
                    dict(startY=40),dict(locked=True),dict(endY=78)):
            current = deepcopy(self.changed)
            current["w"]["0"][1].update(bad)
            with self.assertRaises(ValueError):
                project_edits(self.job,self.obs,self.base,current,[])
        with self.assertRaises(ValueError):
            project_edits(self.job,self.obs,self.base,self.changed,["w"])

    def test_refeed_preserves_other_bend_on_same_component(self):
        # An untouched supply input remains editable even if the output
        # of that same LDO was bent. Moving the input itself vetoes the edit.
        def job(rail,protected):
            parts = dict(ldo=dict(ref="U8",pins=[rail,"GND",rail,None,"VLO"]),
                         ldoin=dict(ref="C9",pins=[rail,"GND"]))
            x = dict(en=5,vin=15,out=25,cap=35)[protected]
            return dict(parts=parts,oracle={p["ref"]:deepcopy(p) for p in parts.values()},
                        design="d",library="lib",expected="e",
                        retained_wires={protected:dict(refs=["C9" if protected=="cap" else "U8"],
                                                      geometry=digest([[[x,5],[x,15]]]))})
        obs = dict(page="page",parts=[
            dict(ref="U8",primitive="p",points=[[5,5],[10,5],[15,5],[20,5],[25,5]],
                 pins=["VIN","GND","VIN",None,"VLO"]),
            dict(ref="C9",primitive="q",points=[[35,5],[40,5]],pins=["VIN","GND"])],wires=[])
        groups = {}
        for name,x in (("en",5),("vin",15),("out",25),("cap",35)):
            net = "VLO" if name=="out" else "VIN"
            obs["wires"].append(dict(id=name,net=net,line=[x,5,x,15]))
            groups[name] = {name:(dict(type="WIRE"),{}),
                            "n":(dict(type="ATTR"),dict(parentId=name,key="NET",value=net))}
        guard = dict(states=dict.fromkeys([*groups,"p","q"],"unlocked"))
        def preview(wire,**options):
            original = job("VIN",wire)
            saved = dict(folder="source",sha256="sha",job_sha256=digest(original))
            with (patch.object(rail_change,"snapshot",return_value=(original,obs,{},"sha")),
                  patch.object(rail_change,"page",return_value=deepcopy(groups)),
                  patch.object(rail_change,"saved_guard",return_value=guard),
                  patch.object(rail_change,"design_check",return_value=[])):
                return rail_change.refeed(saved,job("VHI",wire),**options)
        change,token = preview("out")
        self.assertEqual({row["owner"] for row in change["fields"]},{"en","vin","cap"})
        self.assertEqual(token,digest(change))
        for wire in ("en","vin","cap"):
            with self.assertRaisesRegex(ValueError,"手调"):
                preview(wire)
            change,token = preview(wire,negotiate=True)
            self.assertEqual(change["conflicts"],{wire:{"en":"U8.1","vin":"U8.3","cap":"C9.1"}[wire]})
            self.assertEqual(change["policy"],"labels-only")
            self.assertEqual(token,digest(change))
            with self.assertRaisesRegex(ValueError,"过期"):
                preview(wire,negotiate=True,approval="stale")
            with self.assertRaisesRegex(ValueError,"手调"):
                preview(wire,approval=token)
        guard["states"]["cap"] = "locked"
        with self.assertRaises(ValueError):
            preview("cap",negotiate=True)
        guard["states"]["cap"] = "unlocked"
        obs["wires"][2]["line"][-1] += 5
        with self.assertRaisesRegex(ValueError,"几何"):
            preview("out")
