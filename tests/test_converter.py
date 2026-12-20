"""Independent power requirements, fail-closed screening and feedback checks."""
import unittest
from unittest.mock import patch

from copperpact import buck, spice, topologies
from copperpact.assistant import Conversation
from copperpact.converter_research import discover

TEXT = ("同步 Buck 电源，输入 4.8 V，输出 2.4 V，最大负载 0.5 A，供电能力 850 mA，"
        "环境温度 25 ℃，精度 ±5%，效率至少 77%，纹波不超过 8 mV。")
PLAN = dict(mode="design",choice="Buck",summary="同步降压",questions=[],in_mv=4800,out_mv=2400,
            Buck="可以降压",Boost="方向不符",LDO="损耗高",inductor=["VOUT","SW"],
            upper=["FB","VOUT"],lower=["GND","FB"],cin=["VIN","GND"],cout=["VOUT","GND"])
CHIP = dict(vin_mv=[2600,5300],max_ma=1900,fb_mv=[590,600,610],lower_max=180000,uh=2.2,
            hz=1550000,ron_mohm=[80,55],min_c=.5,min_l=.7,cin_nf=4700)
COIL = dict(uh=2.2,rated_ma=1300,isat_ma=2000,dcr_mohm=65)


def request(**changes):
    return dict(topologies.interpret([TEXT],PLAN),**changes)


def action(chat, name, **props):
    chat.advance(dict(action=name,revision=chat.revision,**props))


class Comparison(unittest.TestCase):
    def test_options(self):
        for vin,out,avail,choices in ((4800,2400,600,{"Buck"}),(4200,3600,650,{"LDO","Buck"}),
                                     (3000,5000,1400,{"Boost"}),(3000,5000,900,set()),
                                     (4000,4000,900,set()),(4800,2400,250,set())):
            with self.subTest(vin=vin,out=out,available=avail):
                rows = topologies.compare(request(in_mv=vin,out_mv=out,available_ma=avail))
                self.assertEqual({k for k,v in rows.items() if v["possible"]},choices)

    def test_direction_and_topology(self):
        self.assertIn("1200.0 mW",topologies.screen(request()))
        for params in (dict(topology="LDO"),dict(topology="Boost",in_mv=2800,out_mv=3300),
                       dict(efficiency_pct=100),dict(ambient_c=55),dict(available_ma=0)):
            with self.assertRaises(ValueError):
                topologies.screen(request(**params))

    def test_bad_wiring(self):
        for pair in (["VIN","GND"],["SW","SW"],["FB"],["FB","Vsource"]):
            with self.assertRaises(ValueError):
                topologies.screen(topologies.interpret([TEXT],dict(PLAN,inductor=pair)))

    def test_conflicts(self):
        for extra in ("另加隔离","负载 800 mA","降压 2 V","电池充电","输入 4.5～5 V"):
            with self.assertRaises(ValueError):
                topologies.interpret([TEXT+extra],PLAN)
        with self.assertRaises(ValueError):
            topologies.interpret([TEXT],dict(PLAN,out_mv=2200))

    def test_questions_and_edit(self):
        missing = topologies.interpret(["请比较降压电源的效率"],dict(PLAN,mode="clarify"))
        self.assertGreaterEqual(len(missing["questions"]),8)
        edit = dict(PLAN,mode="retarget",choice="keep",in_mv=0,out_mv=2100)
        new = topologies.interpret(["输出改为 2100 毫伏"],edit,request())
        self.assertEqual(new,request(out_mv=2100))
        for text in ("输出改为 2.2 V","输出升到 2.1 V","输出改为 2.1 V，顺便换电感"):
            with self.assertRaises(ValueError):
                topologies.interpret([text],edit,request())

    def test_lookup_retry_requires_fresh_revision(self):
        c = Conversation(allow_eda=True,online=True,model_calls=1)
        with patch("copperpact.topologies.propose",return_value=(PLAN,{})) as model:
            action(c,"send",text=TEXT,model="codex")
            self.assertEqual(c.stage,"plan")
            old = dict(action="lookup",revision=c.revision,approval=c.view["approval"])
            with patch("copperpact.converter_research.research",side_effect=ValueError("timeout")):
                with self.assertRaisesRegex(ValueError,"timeout"):
                    c.advance(old)
                with self.assertRaises(ValueError):
                    c.advance(old)
                self.assertEqual(c.stage,"plan")
                with self.assertRaises(ValueError):
                    action(c,"create",approval=c.view["approval"])
                with self.assertRaisesRegex(ValueError,"timeout"):
                    action(c,"lookup",approval=c.view["approval"])
            model.assert_called_once()
            self.assertEqual(c.remaining,0)
        action(c,"reset")
        self.assertFalse(c.converter or c.power)

    def test_unknown_revision_and_orders_block(self):
        with self.assertRaises(ValueError):
            buck.manual(["Texas Instruments TLV62569 SLVSDG1X"],"TLV62569")
        fake = dict(mpn="TLV62500DBVR",name="TLV62500DBVR",brand="TI(test)",package="SOT-23-5",
                    code="C10000",description="输出电流:3A;降压型;输出类型:可调;")
        with patch("copperpact.converter_research.search",return_value=[fake]),self.assertRaises(ValueError):
            discover(None,request())


def trial(path,spec,chip,coil,calc,corner):
    ripple = .012 if corner and calc["cout_nf"]==10000 else .006
    return dict(vearly=2.4,vmean=2.4,sense=.6,peak=.76,valley=.24,ripple=ripple,ibus=-.28)


class Simulation(unittest.TestCase):
    def test_sizing(self):
        calc = buck.calculate(request(),CHIP,COIL)
        self.assertEqual((calc["upper"],calc["lower"],calc["nominal_mv"]),(300000,100000,2400))
        self.assertEqual(calc["duty"],.5)
        self.assertEqual(calc["peak_ma"],752)
        self.assertEqual(calc["delta_ma"],503)
        self.assertLess(calc["range_mv"][0],2370)
        self.assertGreater(calc["range_mv"][1],2430)

    def test_corner_retry(self):
        for limit,expected in [(15,[10000]),(8,[10000,22000])]:
            result = buck.tune(request(ripple_mv=limit),CHIP,COIL,None,trial)
            self.assertEqual([x["cout_nf"] for x in result["iterations"]],expected)
            self.assertEqual(result["cout_nf"],expected[-1])
            self.assertTrue(result["iterations"][-1]["passed"])
        with self.assertRaisesRegex(ValueError,"纹波"):
            buck.tune(request(ripple_mv=3),CHIP,COIL,None,trial)

    def test_simulation_disagreement(self):
        for value in (dict(vearly=2.32),dict(sense=.59),dict(peak=2),dict(valley=0),
                      dict(ibus=-.5),dict(ibus=-.2),dict(vmean=2.1,vearly=2.1)):
            def bad(*args):
                return dict(trial(*args),**value)
            with self.assertRaises(ValueError):
                buck.tune(request(),CHIP,COIL,None,bad)

    def test_outside_bounds(self):
        for spec in (request(load_ma=80),request(out_mv=5600),request(tolerance_pct=1),
                     request(in_mv=5500),request(available_ma=330)):
            with self.assertRaises(ValueError):
                buck.tune(spec,CHIP,COIL,None,trial)
        with self.assertRaises(ValueError):
            buck.calculate(request(),CHIP,dict(COIL,isat_ma=900))

    def test_deck_has_feedback_and_no_user_text(self):
        spec = request(comment=".control\nshell")
        calc = dict(buck.calculate(spec,CHIP,COIL),cout_nf=22000)
        deck = spice.buck_deck(spec,CHIP,COIL,calc,True)
        for part in ("Rtop out fb 300000","Cout co 0 1.1e-05","Lfilter sw winding 1.54e-06",
                     ".meas tran sense","v(ref)-v(fb)"):
            self.assertIn(part,deck)
        self.assertNotIn(".control",deck)
        for bad in (True,"1\n.end",float("inf"),float("nan"),0):
            with self.assertRaises(ValueError):
                spice._number(bad)

    def test_measurement_integrity(self):
        log = "vearly = 2.4\nvmean = 2.40e+00\npeak = .76\nvalley = .24\nibus = -.28\nripple = .005\nsense = .6\n"
        self.assertEqual(spice.measurements(log)["ripple"],.005)
        for bad in (log*2,log.replace(".005","1e999"),log.replace("-.28",".28"),log[:-12]):
            with self.assertRaises(ValueError):
                spice.measurements(bad)

    def test_missing_executable(self):
        with patch("copperpact.spice.shutil.which",return_value=None),self.assertRaises(ValueError):
            spice.executable()
