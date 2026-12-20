"""Independent synthetic contracts for coupled rails and local edits."""
from copy import deepcopy
from hashlib import sha256
import unittest

from copperpact import dual_dialog, joint, rail_change

SPEC = dict(in_mv=2800, max_mv=3200, out_mv=4700, aux_mv=2800, load_ma=11, aux_ma=6,
            tolerance_pct=5, ambient_c=25, ripple_mv=65, available_ma=600)
CALC = dict(feed="VHI", uh=10, upper=280000, lower=100000, ff_pf=10,
            cout_nf=4700, cin_nf=4700, local_nf=1000)
NAMES = {"boost":"TPS61040_TRANS","ldo":"TLV75528P_TRANS"}
DATA = dict(boost=dict(model=dict(name=NAMES["boost"], runtime="a"), ilim_ma=[350,400,450]),
            ldo=dict(model=dict(name=NAMES["ldo"], runtime="b"), drop_mv=300, vin_mv=[1450,5500]))
SAMPLE = dict(peak=.42, imax=-.5, ibus=-.032, feedmin=4.65, feedmax=4.8,
              aearly=4.7, amean=4.7, amin=4.68, amax=4.72, app=.04, astart=4.8, arise=.00025,
              bearly=2.8, bmean=2.8, bmin=2.79, bmax=2.81, bpp=.02, bstart=2.83, brise=.0003)


class Joint(unittest.TestCase):
    def test_coupled_source(self):
        s = dict(SPEC,third_mv=1500,third_ma=310)
        chip = dict(edition="SLVSDG1C",ron_mohm=[100,60],fb_mv=[588,600,612],
                    cin_nf=4700,uh=2.2,vin_mv=[2500,5500],max_ma=2000)
        c = dict(CALC,buck=dict(chip=chip,cout_nf=22000,dcr_mohm=70,
                                runs=[dict(upper=150000,lower=100000)]))
        sample = dict(SAMPLE,ibus=-.23,restmin=-.44,cmean=1.5,cmin=1.499,cmax=1.501,
                      cearly=1.5,cstart=1.51,crise=.001,cpp=.002,cpeak=.36,busmin=2.7)
        log = "\n".join(f"{k} = {v}" for k,v in sample.items())
        self.assertEqual(joint.measurements(log,True),sample)
        with self.assertRaises(ValueError):
            joint.measurements(log.replace("crise","missing"),True)
        runs = []
        for vin in (2.8,3.2):
            deck = joint.circuit(s,c,NAMES,vin)
            self.assertIn("Bdraw vin 0 i=v(duty)*i(L2)",deck)
            self.assertIn("Ithird vc 0 pwl(0 0 1100u 0 1200u 310m)",deck)
            self.assertIn("C7 co 0 22000n",deck)
            runs.append(dict(sample,vin=vin,step_ns=100,deck=deck,
                             sha256=sha256(deck.encode()).hexdigest(),models=dict(boost="a",ldo="b")))
        joint.check(s,c,DATA,runs)
        for bad in (dict(cpeak=2.1),dict(busmin=2.4),dict(cearly=1.47),dict(cstart=1.59),
                    dict(ibus=-.001),dict(imax=-.61),dict(deck=runs[1]["deck"])):
            with self.assertRaises(ValueError):
                joint.check(s,c,DATA,[dict(runs[0],**bad),runs[1]])
        with self.assertRaises(ValueError):
            joint.check(dict(s,third_ma=360),c,DATA,runs)
        chip["startup_us"] = 900
        with self.assertRaisesRegex(ValueError,"软启动"):
            joint.circuit(s,c,NAMES,2.8)

    def test_measurements(self):
        log = "\n".join(f"{k} = {v}" for k,v in SAMPLE.items())
        self.assertEqual(joint.measurements(log), SAMPLE)
        for bad in [log[20:], log+"\napp = .04", log.replace("0.04","0.05"),
                    log.replace("0.42","1e999"), log.replace("-0.5","-0.02")]:
            with self.assertRaises(ValueError):
                joint.measurements(bad)

    def test_real_feed_and_guards(self):
        runs = []
        for vin in (2.8, 3.2):
            deck = joint.circuit(SPEC,CALC,NAMES,vin)
            self.assertIn("Rpath out feed", deck)
            self.assertIn("Xldo feed 0 feed ana", deck)
            self.assertEqual(sum(s.startswith("V") for s in deck.splitlines()),1)
            runs.append(dict(SAMPLE,vin=vin,step_ns=100,deck=deck,models=dict(boost="a",ldo="b"),
                             sha256=sha256(deck.encode("ascii")).hexdigest()))
        joint.check(SPEC,CALC,DATA,runs)
        for bad in [dict(vin=3.1),dict(amax=5),dict(bstart=3.1),dict(peak=.47),dict(feedmin=3),
                    dict(imax=-.61),dict(app=.069),dict(bearly=2.66),dict(deck=deck+"\n")]:
            with self.assertRaises(ValueError):
                joint.check(SPEC,CALC,DATA,[runs[0],dict(runs[1],**bad)])
        direct = dict(CALC,feed="VIN")
        self.assertIn("Rpath vin feed",joint.circuit(SPEC,direct,NAMES,3.2))
        with self.assertRaises(ValueError):
            joint.check(SPEC,direct,DATA,runs)

    def test_edit_scope(self):
        q = dict(mode="retarget",summary="调整输入",questions=[],sources=["VIN","VHI"],
                 in_mv=3400,max_mv=3900,out_mv=0,aux_mv=0)
        text = "将输入范围改为 3400 mV 至 3.9 V"
        self.assertEqual(dual_dialog.interpret([text],q,SPEC),dict(SPEC,in_mv=3400,max_mv=3900))
        for turn in [text+"，同时换负载", text.replace("3400","3300"), text.replace("mV","")]:
            with self.assertRaises(ValueError):
                dual_dialog.interpret([turn],q,SPEC)

    def test_only_three_targets(self):
        def job(rail):
            parts = {"ldo":dict(ref="U7",pins=[rail,"GND",rail,None,"VLO"]),
                     "ldoin":dict(ref="C8",pins=[rail,"GND"])}
            return dict(parts=parts,oracle={p["ref"]:deepcopy(p) for p in parts.values()},
                        design="a",library="b",expected="c")
        a, b = job("VIN"), job("VHI")
        self.assertEqual(rail_change.targets(a,b),("VIN","VHI",[["U7",0],["U7",2],["C8",0]]))
        self.assertEqual(rail_change.targets(b,a)[0],"VHI")
        with self.assertRaisesRegex(ValueError,"手调"):
            rail_change.targets(dict(a,retained_refs=["U7"]),dict(b,retained_refs=["U7"]))
        for trial in (job("VIN"),job("VHI")):
            if trial==b:
                trial["parts"]["ldo"]["pins"][4] = "VHI"
            with self.assertRaises(ValueError):
                rail_change.targets(a,trial)

    def test_label_prediction(self):
        flag = dict(rotation=0,isMirror=False,x=125,y=410,yAxisDirection="up")
        attr = dict(align="CENTER_BOTTOM",x=None,y=None,valueVisible=True,zIndex=9)
        rail_change.label_style(flag,attr,"Name")
        self.assertEqual((attr["x"],attr["y"],attr["zIndex"]),(125,420,4))
        with self.assertRaises(ValueError):
            rail_change.label_style(flag,dict(attr,y=430),"Name")

    def test_shared_lead(self):
        obs = dict(parts=[dict(ref="Q8",points=[[5,5]])])
        w = dict(id="w",line=[5,5,5,15],net="VIN")
        expected = dict(parts=[dict(ref="Q8",primitive="q",pins=["VIN"])], wires=[w])
        groups = {"w":{"w":[dict(type="WIRE"),{}],
                       "n":[dict(type="ATTR"),dict(parentId="w",key="NET",value="VIN")]}}
        fields, locked = rail_change.edits(deepcopy(groups),obs,deepcopy(expected),"VIN","VHI",[("Q8",0)])
        self.assertEqual(locked,{"q","w"})
        self.assertEqual(fields,[dict(owner="w",id="n",key="NET")])
        expected["wires"].append(dict(id="z",line=[5,15,15,15],net="VIN"))
        with self.assertRaises(ValueError):
            rail_change.edits(groups,obs,expected,"VIN","VHI",[("Q8",0)])
