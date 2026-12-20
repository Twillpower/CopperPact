import unittest
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import patch

from copperpact import dual_dialog, mixed
from copperpact.contract import digest
from copperpact.manual_power import restore_marks, translations


class Mixed(unittest.TestCase):
    def setUp(self):
        self.intent = ("为采集器设计三路常开共地电源，输入最低 2.9 V，输入最高 3.4 V，供电能力 2 A，"
                       "环境温度 25 ℃。A 路输出 4.5 V，A 路负载 10 mA，B 路输出 2.8 V，"
                       "B 路负载 15 mA，C 路输出 1.5 V，C 路负载 350 mA，均为恒载，容差 ±5%，"
                       "A 路纹波上限 60 mV，C 路纹波上限 10 mV，C 路效率目标 80%。")
        self.proposal = dict(mode="design",questions=[],summary="升压、线性和同步降压",sources=["VIN","VHI"],
                             in_mv=2900,max_mv=3400,out_mv=4500,aux_mv=2800,third_mv=1500,third="Buck",
                             inductor=["SW","VOUT"],upper=["VOUT","FB"],lower=["FB","GND"],
                             cin=["VIN","GND"],cout=["GND","VOUT"])

    def parse(self,text):
        return dual_dialog.interpret([text],self.proposal)

    def test_parameters_and_name(self):
        s = self.parse(self.intent)
        self.assertEqual(self.parse(self.intent.replace("采集器","台式记录仪")),s)
        self.assertEqual(self.parse(self.intent.replace("350 mA","470 mA")),dict(s,third_ma=470))
        self.assertIn("questions",self.parse(self.intent.replace("C 路负载 350 mA","")))
        self.assertEqual(mixed.branch(s,2900)["load_ma"],350)

    def test_reject_wrong_voltage_and_wrong_feedback(self):
        for text in (self.intent.replace("1.5 V","1.6 V"),self.intent+"禁止降压",self.intent+"A 路限流 200 mA"):
            with self.assertRaises(ValueError):
                self.parse(text)
        self.proposal["upper"] = ["VIN","FB"]
        with self.assertRaises(ValueError):
            self.parse(self.intent)

    def test_separate_switch_nodes(self):
        links = {}
        mixed.connect(self.parse(self.intent),links,{"ic":dict(roles=["EN","GND","SW","VIN","FB"])},
                      dict(stepdown="ic"))
        self.assertEqual(links["stepdown"],["VIN","GND","SWC","VIN","FBC"])
        self.assertEqual(links["high"],["VC","FBC"])
        self.assertEqual(links["filterout"],["VC","GND"])

    def test_input_retarget(self):
        s = self.parse(self.intent)
        q = dict(self.proposal,in_mv=3500,max_mv=3900,mode="retarget",out_mv=0,aux_mv=0,third_mv=0,
                 third="keep",inductor=[],upper=[],lower=[],cin=[],cout=[])
        text = ["将输入范围改为 3.5 V 到 3.9 V，其他条件不变。"]
        self.assertEqual(dual_dialog.interpret(text,q,s),dict(s,in_mv=3500,max_mv=3900))
        with self.assertRaises(ValueError):
            dual_dialog.interpret(text,dict(q,third_mv=1500),s)

    def test_shared_budget(self):
        c = dict(joint=[dict(imax=-.45,ibus=-.04)],iterations=[dict(cases=[dict(ibus=-.05)])],feed="VHI")
        buck = dict(input_ua=180000,peak_ma=400,iterations=[dict(cases=[dict(peak=.38)])])
        self.assertEqual(mixed.budget(dict(available_ma=850),c,[buck]),dict(input_ua=230000,peak_ua=850000))
        with self.assertRaises(ValueError):
            mixed.budget(dict(available_ma=849),c,[buck])


class Markings(unittest.TestCase):
    def test_restore_protects_shifted_mark(self):
        chat = SimpleNamespace(profile={},view={})
        job = dict(project_id="new",oracle={"R3":dict(code="C123",pins=["VA","GND"])},
                   page=dict(style="functional.v3",shapes={"C123":{}}),
                   parts={"filter":dict(ref="R3",at=[50,50],code="C123")})
        ref = dict(source="reviewed",pins={"R3":["C123","VA","GND"]})
        job["expected"] = digest(dict(schema="copperpact.expected.v1",project_id="new",**ref))
        obs = dict(parts=[dict(ref="R3",primitive="p")])
        guard = dict(attributes={"p":{"Name":dict(offset=[-5,-5]),"Designator":dict(offset=[5,10])}})
        with patch("copperpact.manual_power.saved_guard",return_value=guard), \
             patch("copperpact.manual_power.attributes",return_value=([55,55],[45,45])):
            restore_marks(chat,job,obs,"folder","reviewed")
            self.assertEqual(chat.view["protected_refs"],["R3"])
            self.assertEqual(chat.profile["reference"],ref)
            with self.assertRaises(ValueError):
                restore_marks(chat,job,obs,"folder","different")

    def setUp(self):
        self.groups = {"a":{"b":({"type":"ATTR"},dict(key="Designator",parentId="a",value="J6",
                                                      valueVisible=True,x=60,y=200))}}
        self.user = deepcopy(self.groups)
        self.user["a"]["b"][1].update(x=70)

    def test_shift_and_conflicts(self):
        change, = translations(self.groups,self.user,{"a":"J6"},[])
        self.assertEqual(change,dict(ref="J6",key="Designator",old=[60,200],at=[70,200]))
        for bad in (dict(value="J7"),dict(x=-50),dict(valueVisible=False),dict(key="NET"),dict(rotation=90)):
            current = deepcopy(self.user)
            current["a"]["b"][1].update(bad)
            with self.assertRaises(ValueError):
                translations(self.groups,current,{"a":"J6"},[])
        for refs,locked in (({},[]),({"a":"J6"},["a"])):
            with self.assertRaises(ValueError):
                translations(self.groups,self.user,refs,locked)
        with self.assertRaises(ValueError):
            translations(self.groups,{},{"a":"J6"},[])

    def test_local_display_order_only_with_disclosed_move(self):
        self.groups["a"]["b"][1].update(zIndex=0)
        self.user["a"]["b"][1].update(zIndex=1)
        change, = translations(self.groups,self.user,{"a":"J6"},[])
        self.assertEqual(change["levels"],[0,1])
        for fields in (dict(zIndex=10000),dict(zIndex=-1),dict(x=60),dict(key="NET")):
            moved = deepcopy(self.user)
            moved["a"]["b"][1].update(fields)
            with self.assertRaises(ValueError):
                translations(self.groups,moved,{"a":"J6"},[])
