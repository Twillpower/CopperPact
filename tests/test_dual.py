"""Synthetic user contracts, table fragments and independent solver decisions."""
from hashlib import sha256
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from copperpact import dual_dialog as dialog, dual_spice as spice, ti_power
from copperpact.assistant import Conversation

ASK = ("传感节点双路电源，常开共地恒载。输入下限 2.9 V，输入上限 3.6 V，供电能力 1 A，"
       "A路输出 4.9 V，B路输出 2.8 V，A路负载 14 mA，B路负载 5 mA。"
       "环境温度 25 ℃，两路容差 ±4%，A路纹波上限 70 mV。")
PROPOSAL = dict(mode="design",summary="比较两种 LDO 供电方案",questions=[],sources=["VHI","VIN"],
                in_mv=2900,max_mv=3600,out_mv=4900,aux_mv=2800)
DATA = dict(boost=dict(vin_mv=[1800,6000],fb_mv=[1208,1233,1258],ilim_ma=[350,400,450],
                       lower_max=200000,upper_max=2200000,l_uh=[2.2,10],ff_pf=10,cin_nf=4700,cout_nf=1000),
            ldo=dict(vin_mv=[1450,5500],drop_mv=300,cin_nf=1000,cout_nf=1000,max_ma=500))


def simulate(path,s,c,data,libs,stage,vin):
    if stage=="boost":
        v = s["out_mv"]/1000
        pp = 0.11 if c["cout_nf"]==2200 else 0.055
        return dict(vin=vin,vmean=v,vmin=v-pp/2,vmax=v+pp/2,startmax=v+pp,vearly=v,
                    ibus=-.032,peak=.420,ripple=pp)
    v = min(s["aux_mv"]/1000,vin-.3)
    return dict(vin=vin,vmean=v,vmin=v,vmax=v,vearly=v,ibus=-.00501)


class Dual(unittest.TestCase):
    def setUp(self):
        self.s = dialog.interpret([ASK],PROPOSAL)

    def test_validate_original(self):
        self.assertTrue(dialog.recognize(ASK))
        self.assertEqual(self.s["available_ma"],1000)
        self.assertIn("questions",dialog.interpret([ASK.split("，A路纹波")[0]],PROPOSAL))
        for q in (dict(PROPOSAL,in_mv=3000),dict(PROPOSAL,sources=["VIN"])):
            with self.assertRaises(ValueError):
                dialog.interpret([ASK],q)
        for extra in ("，加过压保护","，输入下限 2.5 V","，再给 1.2 V","，三路"):
            with self.assertRaises(ValueError):
                dialog.interpret([ASK+extra],PROPOSAL)

    def test_change_scope(self):
        change = dict(PROPOSAL,mode="retarget",in_mv=0,max_mv=0,aux_mv=0,out_mv=4200)
        result = dialog.interpret(["将 A 路输出改为 4.2 V"],change,self.s)
        self.assertEqual(result,dict(self.s,out_mv=4200))
        for text in ("把 B 路输出改为 4.2 V","把 A 路输出改为 4.2 V，再换输入端子"):
            with self.assertRaises(ValueError):
                dialog.interpret([text],change,self.s)

    def test_table_conflict_and_units(self):
        t = ti_power.Tables(["limits CIN Input capacitor 2.2 μF","limits CIN Input capacitor 2.2 µF"])
        self.assertEqual(t.numbers("cin","CIN Input capacitor","µF",1,"limits"),[2.2])
        self.assertEqual(t.evidence["cin"],1)
        with self.assertRaises(ValueError):
            t.numbers("cin","CIN Input capacitor","nF",1,"limits")
        t.pages.append("limits CIN Input capacitor 3.3 µF")
        with self.assertRaises(ValueError):
            t.numbers("cin","CIN Input capacitor","µF",1,"limits")

    def test_pin_column(self):
        header = "Table 8-1. Pin Functions PIN TYPE(1) DESCRIPTION NAME DRV DBV DQN "
        body = "EN 1 3 4 I a GND 2 2 3 — b IN 3 1 2 I c NC 4 4 — — d OUT 5 5 1 O e"
        self.assertEqual(ti_power.Tables([header+body]).pinout()["1"],"IN")
        with self.assertRaises(ValueError):
            ti_power.Tables([header+body.replace("OUT 5 5","OUT 5 4")]).pinout()

    def test_model_hash(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp)/"slvmda8.zip").write_bytes(b"not a reviewed archive")
            with self.assertRaisesRegex(ValueError,"未审核"):
                ti_power.model("TPS61040",tmp)
        with self.assertRaises(ValueError):
            ti_power.model("unknown",None)

    @patch("copperpact.dual_spice.simulate",simulate)
    def test_path_and_cap(self):
        c = spice.tune(self.s,DATA,{},None)
        self.assertEqual(c["feed"],"VHI")
        self.assertEqual([x["passed"] for x in c["iterations"]],[False,True])
        self.assertEqual([x["vin"] for x in c["linear"]],[4.9-.055/2,4.9+.055/2])
        c2 = spice.tune(dict(self.s,in_mv=3400,ripple_mv=130),DATA,{},None)
        self.assertEqual(c2["feed"],"VIN")
        self.assertEqual(c2["cout_nf"],2200)
        self.assertEqual(c2["linear"],c2["direct"])

    def test_step_prefers_a_capacitor_that_does_not_need_the_movable_bypass(self):
        def trial(path,s,c,data,libs,stage,vin):
            row = simulate(path,s,c,data,libs,stage,vin)
            if stage=="boost" and c["feed"]=="VIN" and c["cout_nf"]==4700:
                row.update(vmin=4.85,vmax=4.95,ripple=.10)
            return row
        # The first estimate is 4.25 µF including credit for the bypass.
        spec = dict(self.s,mixed=True,step_pct=60,ripple_mv=75)
        with patch.object(spice,"simulate",trial):
            c = spice.tune(spec,DATA,{},None)
            self.assertEqual([x["cout_nf"] for x in c["iterations"]],[2200,4700,10000])
            self.assertEqual(c["iterations"][1]["standalone"][0]["ripple"],.10)
            self.assertEqual(c["feed"],"VHI")
            fixed = spice.tune(spec,DATA,{},None,dict(cout_nf=4700))
            self.assertEqual(fixed["cout_nf"],4700)
            self.assertNotIn("standalone",fixed["iterations"][0])

    @patch("copperpact.dual_spice.simulate",simulate)
    def test_fail_closed(self):
        for args in (dict(ripple_mv=30),dict(available_ma=2)):
            with self.assertRaises(ValueError):
                spice.tune(dict(self.s,**args),DATA,{},None)
        with self.assertRaises(ValueError):
            spice.tune(self.s,DATA,{},None,dict(cout_nf=2200))

    def test_bad_measurements_and_input(self):
        with self.assertRaises(ValueError):
            spice.measure("vmean = 4.2\nvmean = 4.3","boost")
        with self.assertRaises(ValueError):
            spice.deck(self.s,{"local_nf":2200},"ldo","2\n.end","SYNTH")
        with self.assertRaises(ValueError):
            spice.simulate(None,self.s,{},dict(ldo=dict(model=dict(runtime=sha256(b"").hexdigest(),
                           name="X_TRANS"))),dict(ldo=b"wrong"),"ldo",3.7)

    def test_reset(self):
        c = Conversation(allow_eda=True,online=True,model_calls=1)
        c.dual = c.power = True
        c.reset()
        self.assertFalse(c.dual or c.power or c.converter)
