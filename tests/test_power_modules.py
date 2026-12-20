"""Synthetic module requests. No network, model runtime, EDA or vendor files."""
from copy import deepcopy
from itertools import combinations
import unittest

from copperpact import module_dialog as dialog, module_sheet, module_change, rail_spice
from copperpact.vendor_index import Listing, model, distinct_helpers


class Modules(unittest.TestCase):
    def setUp(self):
        self.text = ("为数据采集卡做双 LDO，共地共使能。输入下限 3.7 V，输入上限 4.2 V，"
                     "A 路输出 2800 mV，B 路输出 2.5 V，A 路负载 12 mA，B 路负载 32 mA，"
                     "阻性负载，可用电流 800 mA，环境 25 ℃，容差 3%")
        self.q = dict(mode="design",summary="两路稳压",questions=[],in_mv=3700,max_mv=4200,
                      out_mv=2800,aux_mv=2500,add=[],remove=[])
        self.s = dialog.interpret([self.text],self.q)
        self.edit = dict(self.q,mode="retarget",in_mv=0,max_mv=0,out_mv=0,aux_mv=0)

    def test_request(self):
        self.assertTrue(dialog.recognize(self.text))
        self.assertFalse(dialog.recognize("一组可调 LDO"))
        self.assertEqual(self.s["aux_ma"],32)
        self.assertEqual(self.s,dialog.interpret([self.text.replace("数据采集卡","频谱仪")],self.q))
        self.assertIn("questions",dialog.interpret([self.text.split("可用")[0]],self.q))
        for extra in ("，增加欠压保护","，改成恒流","，限流 15 mA"):
            with self.assertRaises(ValueError):
                dialog.interpret([self.text+extra],self.q)
        for updates in (dict(in_mv=3650),dict(max_mv=True),dict(add=["other"]),dict(add=["uv","uv"])):
            with self.assertRaises(ValueError):
                dialog.interpret([self.text],dict(self.q,**updates))

    def test_combinations(self):
        initial = dict(self.s,out_mv=2500,aux_mv=1800)
        for count in range(1,4):
            for keys in combinations(dialog.OPTIONS,count):
                phrase = "和".join(dialog.OPTIONS[k] for k in keys)
                spec = dialog.interpret(["添加"+phrase],dict(self.edit,add=list(keys)),initial)
                self.assertEqual(spec["modules"],sorted(keys))
                parts = {k:n for k,_,_,n in module_sheet.components(spec)}
                self.assertEqual("filter" in parts,"uv" in keys)
                self.assertEqual("enable" in parts,"enable" in keys)
                self.assertEqual("limit" in parts,"led" in keys)
                self.assertEqual(initial,dialog.interpret(["移除"+phrase],dict(self.edit,remove=list(keys)),spec))
                with self.assertRaises(ValueError):
                    dialog.interpret(["增加"+phrase],dict(self.edit,add=list(keys)),spec)

    def test_intent(self):
        self.assertEqual(dialog.interpret(["加上状态指示灯"],dict(self.edit,add=["led"]),self.s)["ohms"],470)
        for phrase,change in [("删除外部使能",dict(add=["enable"])),
                              ("移除外部使能",dict(remove=["enable"])),
                              ("增加欠压保护",dict(add=["uv"])),
                              ("增加状态指示灯并移除外部使能",dict(add=["led"],remove=["enable"])),
                              ("添加外部使能并改到 3 V",dict(add=["enable"])),
                              ("添加外部使能",dict(add=["enable"],in_mv=3700))]:
            with self.assertRaises(ValueError):
                dialog.interpret([phrase],dict(self.edit,**change),self.s)

    def test_listing(self):
        p = Listing()
        title = 'data-navtitle="ABC Unencrypted PSpice Model"'
        p.feed(f'<a href="https://www.ti.com/lit/zip/ABCDE" {title}></a>'
               f'<a href="https://www.ti.com.invalid/lit/zip/WRONG" {title}></a>'
               '<a href="https://www.ti.com/lit/zip/OTHER" data-navtitle="ABC PSpice Model"></a>'
               '<a href="https://www.ti.com/lit/gpn/ABC"></a>')
        self.assertEqual(p.documents,{"ABC"})
        self.assertEqual(p.models,{("ABC","abcde")})
        with self.assertRaises(ValueError):
            model(p.models,"ABC",None)

    def test_windows(self):
        s = dict(self.s,modules=["enable","led"],ohms=470)
        data = {k:dict(model=dict(name="X1_TRANS",ports=["EN","IN","OUT","GND"]),lo=.3,hi=.9)
                for k in ("a","b")}
        text,keys = rail_spice.deck(s,data,3.7)
        self.assertIn("Rled probe lamp 470",text)
        self.assertNotIn("VDD",text)
        v = dict.fromkeys(keys,0.)
        for label in ("run","restart","final"):
            for k,value in (("en",3.7),("a",2.8),("b",2.5)):
                v[label+k+"min"] = v[label+k+"max"] = value
        v.update(peak=-.55,enabled=.001,ledamps=.002)
        rail_spice.validate(s,data,v)
        for key,value in (("peak",-1),("stopamax",.3),("ledamps",.004),("restartbmin",0),
                          ("runenmin",.8),("finalamax",3)):
            with self.assertRaises(ValueError):
                rail_spice.validate(s,data,dict(v,**{key:value}))

    def test_equivalent_helpers_only(self):
        first = b".subckt d_d1 1 2\n.model dd1 d\n+ tt=1e-011\n.ends\n"
        second = b".subckt D_D1 1 2\n.model dd1 d( tt=10p )\n.ends\n"
        latch = b".subckt SRLATCHRHP_BASIC_GEN s r q\nr1 q 0 20k\n.ends\n"
        raw = first+latch+second+latch
        self.assertEqual(distinct_helpers(raw).lower().count(b".subckt"),2)
        for changed in (raw.replace(b"10p",b"12p"),raw.replace(b"20k",b"10k",1),first+latch):
            with self.assertRaises(ValueError):
                distinct_helpers(changed)

    def test_delta(self):
        j = dict(schema="test",project_id="alpha",name="unit",oracle={"Z7":{}},
                 parts={"core":dict(code="C3",ref="Z7",at=[140,220])},
                 page=dict(modular=True,shapes={"C3":{}}))
        new = deepcopy(j)
        new["parts"].update(uv={},filter={})
        self.assertEqual(module_change.delta(j,new),({"uv","filter"},set()))
        self.assertEqual(module_change.delta(new,j),(set(),{"uv","filter"}))
        bad = deepcopy(new)
        bad["parts"]["core"]["at"][0] += 1
        for variant in (bad,dict(new,project_id="beta"),dict(j,parts=dict(j["parts"],uv={})),
                        dict(j,parts=dict(j["parts"],led={})),dict(j,parts=dict(j["parts"],spare={}))):
            with self.assertRaises(ValueError):
                module_change.delta(j,variant)

    def test_retired(self):
        head = b'{"type":"DOCHEAD"}||{"docType":"SCH_PAGE","uuid":"p"}|\n'
        wire = b'{"id":"aaaaaaaaaaaaaaaa","type":"WIRE","ticket":22}||'
        expected = {"aaaaaaaaaaaaaaaa":"WIRE"}
        for suffix in (b"",b"|"):
            _,actual = module_change.split_deleted(head+wire+suffix,"p")
            self.assertEqual(expected,actual)
        for text in (wire+b"|\n"+wire,wire.replace(b"22",b"0"),wire.replace(b"WIRE",b"TEXT")):
            with self.assertRaises(ValueError):
                module_change.split_deleted(head+text,"p")
        targets = dict(expected,owner="COMPONENT")
        module_change.check_deleted(targets,dict(targets,extra="ATTR"))
        for actual in (expected,dict(targets,extra="WIRE"),dict(targets,owner="ATTR")):
            with self.assertRaises(ValueError):
                module_change.check_deleted(targets,actual)

    def test_extra_conditions(self):
        for phrase in ("，两路分别使能","，B 路状态指示灯","，默认关断","，低有效"):
            with self.assertRaises(ValueError):
                dialog.interpret([self.text+phrase],self.q)
