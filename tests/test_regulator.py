"""Offline tests for a checked power proposal, without a catalog or a model."""
from copy import deepcopy
import unittest
from unittest.mock import Mock, patch

from copperpact import power_dialog as dialog
from copperpact import power_research as research
from copperpact.assistant import Conversation
from copperpact.contract import digest
from copperpact.power_change import replacement
from copperpact.regulator import evaluate, feedback, manual


def conditions(**kw):
    return dict(dict(in_mv=11000,out_mv=2700,ambient_c=30,available_ma=40,
                     load_ma=12,tolerance_pct=9),**kw)


def limits():
    return dict(reference_mv=[1200,1250,1300],adj_ua=[50,100],current_ma=[5,100],
                volts_mv=[1250,32000],delta_mv=[5000,32000],theta_c_w=52,max_c=125)


def proposal(**kw):
    return dict(dict(mode="design",in_mv=11000,out_mv=2700,summary="可调正稳压",questions=[],
                     upper=["ADJ","VOUT"], lower=["GND","ADJ"],
                     cin=["GND","VIN"], cout=["VOUT","GND"]),**kw)


ASK = ("实验用可调稳压器，输入电压 11 V，输出 2700 mV，环境温度 30 °C，"
       "可用电流 0.04 A，最大负载电流 12 mA，误差 ±9%")


class CalculationTests(unittest.TestCase):
    def test_synthetic_tables_require_unambiguous_evidence(self):
        # Invented numbers, locations and order, to exercise column selection.
        cover = """Texas Instruments LM317L SLCS999Z
NAME D PW LP PK TYPE(1) DESCRIPTION
INPUT 1 1 1 3 I X
OUTPUT 3 3 3 2 O X
ADJUSTMENT 2 2 2 1 I X
(1) I = Input"""
        lines = ["5.3 Recommended Operating Conditions","Input-to-output differential voltage"]
        for limits in ["1.25 30","3 28"]:
            lines.extend("chip (CSO:"+chip+") "+limits for chip in ("SHE","TID","RFB"))
        lines.extend(["chip (CSO:SHE) 0 110","TJ Operating junction","IO Output current 3 90 mA"])
        ratings = """SOT-89 (PK, 3 PINS)
RθJA 100 200 300 46 50 49 °C/W
(CSO:SHE) 1 4
Minimum output current to
(CSO:TID) 1 3 mA maintain regulation
New chip X 1 2
42 70
ADJUSTMENT current CSO:TID) μA
New chip X 43 80
Reference voltage (output VI – VO = 4V to 30V, IO = 3mA to 90mA, P ≤ CSO:TID) 1.22 1.25 1.29 V
to ADJUSTMENT) rated dissipation
New chip X 1.21 1.26 1.28"""
        example = """C1 = 0.22 µF C2 = 2.2 µF
R2
Figure 7-1. Typical Application
VREF × (1 + R2 / R1) + IADJ × R2 (2)
LM317LIPK Active Production SOT-89 (PK) | 3 X"""
        pages = [cover,"\n".join(lines),ratings,example]
        data = manual(pages)
        self.assertEqual(data["pages"]["reference"],3)
        self.assertEqual(data["reference_mv"],[1210,1250,1290])
        self.assertEqual(data["adj_ua"],[42,80])
        self.assertEqual(data["theta_c_w"],50)
        self.assertEqual(data["delta_mv"],[4000,28000])
        self.assertEqual(data["caps_nf"],[220,2200])
        self.assertEqual(data["current_ma"],[4,90])
        narrow = ratings.replace("3mA to 90mA","6mA to 60mA")
        self.assertEqual(manual([cover,pages[1],narrow,example])["current_ma"],[6,60])
        for changed in (pages+[ratings],pages[:-1],pages+["SLCS998A"],
                        [cover.replace("3 I","2 I"),*pages[1:]],
                        [*pages[:-1],example.replace("IADJ","OTHER")]):
            with self.assertRaises(ValueError):
                manual(changed)

    def test_inverse_and_forward(self):
        # 1450 mV / (1250 mV / 220 ohms + .05 mA) = 252.97 ohms.
        result = feedback(conditions(),limits())
        self.assertEqual((result["upper"],result["lower"]),(220,255))
        self.assertEqual(result["nominal_mv"],2711.61)
        self.assertEqual(result["range_mv"],[2563,2864])
        self.assertGreaterEqual(result["min_load_ua"],5250)
        self.assertEqual(result["input_ua"],18069)
        self.assertEqual(result["resistor_mw"],[8,10])

    def test_new_load_requirement_changes_both_arms(self):
        data = dict(limits(),current_ma=[6,100])
        alt = feedback(conditions(),data)
        self.assertEqual((alt["upper"],alt["lower"]),(180,205))
        with self.assertRaisesRegex(ValueError,"最小负载"):
            feedback(conditions(),data,220)

    def test_reject_impossible_or_unproven_limits(self):
        for kw,reason in [({"load_ma":95},"预算"),({"available_ma":18},"预算"),
                          ({"in_mv":7800},"压差"),({"in_mv":34000},"压差"),
                          ({"tolerance_pct":3},"容差"),({"out_mv":1600},"下臂"),
                          ({"ambient_c":51},"室温"),
                          (dict(in_mv=30000,load_ma=85,available_ma=100),"结温")]:
            with self.subTest(kw=kw),self.assertRaisesRegex(ValueError,reason):
                feedback(conditions(**kw),limits())
        with self.assertRaisesRegex(ValueError,"容差"):
            evaluate(conditions(),limits(),220,402)


class DialogTests(unittest.TestCase):
    def test_quoted_units_and_networks(self):
        spec = dialog.specification([ASK],proposal())
        short = ASK.replace("输入电压 11 V，输出 2700 mV","11V 转 2.7V")
        self.assertEqual(dialog.specification([short],proposal()),spec)
        spoken = "可调稳压，11伏降到2.7伏，环境30摄氏度，电源可提供40毫安，负载上限12毫安，精度为±9%"
        self.assertEqual(dialog.specification([spoken],proposal()),spec)
        self.assertEqual(spec,dict(conditions(),connections=dict(
            upper=["VOUT","ADJ"],lower=["ADJ","GND"],cin=["VIN","GND"],cout=["VOUT","GND"])))

    def test_contradictions_and_unrecognized_constraints(self):
        for extra in ("，VIN 8 V","，输入电压 11.0011 V","，电池充电","，输出 2～4 V",
                      "，另需 10 mA","，要求开关电源","，阻容改用 0805","，采用 SOT-23"):
            with self.subTest(extra=extra),self.assertRaises(ValueError):
                dialog.specification([ASK+extra],proposal())
        for answer in (proposal(in_mv=11500),proposal(upper=["VIN","VIN"]),proposal(mode="reject"),
                       proposal(mode="retarget"),proposal(out_mv=True),proposal(command="write")):
            with self.subTest(answer=answer), self.assertRaises(ValueError):
                dialog.specification([ASK],answer)

    def test_voltage_edit_only(self):
        spec = dialog.specification([ASK],proposal())
        before = deepcopy(spec)
        p = proposal(mode="retarget",out_mv=4200,in_mv=0)
        cmd = "请将输出电压调到 4.2 V，其余不变"
        self.assertEqual(dialog.retarget(cmd,p,spec),dict(before,out_mv=4200))
        self.assertEqual(dialog.retarget("帮我改成输出4.2伏",p,spec),dict(before,out_mv=4200))
        self.assertEqual(spec,before)
        for text in ("把输出改为 4 V","输出改为 4200 mV 并调整负载","输出改为 -4.2 V","输出降到4.2伏"):
            with self.subTest(text=text),self.assertRaises(ValueError):
                dialog.retarget(text,p,spec)

    def test_questions_quota_and_single_use(self):
        chat = Conversation(allow_eda=True,online=True,model_calls=2)
        def send(text):
            chat.advance(dict(action="send",text=text,model="codex",revision=chat.revision))
        one,two = ASK.rsplit("，",1)
        with patch("copperpact.power_flow.propose",side_effect=[
                (proposal(mode="clarify",questions=["偏差？"]),{}),(proposal(),{})]) as model:
            send(one)
            self.assertEqual(chat.stage,"input")
            self.assertIn("输出允许偏差",chat.history[-1]["text"])
            send(two)
            model.assert_called_with([one,two])
            self.assertEqual(chat.stage,"plan")
            token = chat.state()["approval"]
            lookup = dict(action="lookup",revision=chat.revision,approval=token)
            with self.assertRaises(ValueError):
                chat.advance(dict(lookup,approval="bad"))
            with patch("copperpact.power_flow.research",side_effect=ValueError("停在查库")) as find:
                with self.assertRaisesRegex(ValueError,"停在查库"):
                    chat.advance(lookup)
                with self.assertRaisesRegex(ValueError,"对话已变化"):
                    chat.advance(lookup)
                find.assert_called_once()
            with self.assertRaises(ValueError):
                send("再次设计")
            chat.advance(dict(action="reset",revision=chat.revision))
            self.assertFalse(chat.power)
            self.assertEqual(chat.remaining,0)
            self.assertEqual(model.call_count,2)

    def test_offline_and_local_do_not_invoke_codex(self):
        with patch("copperpact.power_flow.propose") as model:
            for online,mode in ((False,"codex"),(True,"local")):
                chat = Conversation(allow_eda=True,online=online,model_calls=1)
                with self.assertRaises(ValueError):
                    chat.advance(dict(action="send",text=ASK,model=mode,revision=chat.revision))
                self.assertEqual(chat.remaining,1)
            model.assert_not_called()


class CatalogTests(unittest.TestCase):
    def test_invalid_catalog_query_never_reaches_host(self):
        project = Mock()
        for key,page in (("http://invalid",1),("ABC",-1),("XYZ",True)):
            with self.assertRaises(OSError):
                research.search(project,key,page)
        project.call.assert_not_called()

    def test_capacitance_from_application_table(self):
        desc = "容值:0.47uF;精度:±10%;额定电压:25V;温度系数:X7R;"
        with patch.object(research,"passive",return_value=dict(description=desc)) as find:
            research.capacitor(None,470,6800)
            find.assert_called_once_with(None,"CL10B474KA8NNNC","C0603","SAMSUNG")
            for nf,mv in ((1000,6800),(470,25000),(472,6800)):
                with self.assertRaises(ValueError):
                    research.capacitor(None,nf,mv)

    def test_exact_footprint_and_pin_labels(self):
        mpn = "LM317LIPK"
        part = dict(name=mpn,mpn=mpn,code="C1234",brand="TI(test)",device="a",symbol="b",
                    footprint="c",package="SOT-89-3")
        data = dict(orders={mpn:8},pins={"1":"ADJUSTMENT","2":"OUTPUT","3":"INPUT"})
        row = dict(part,pads=["1","2","3"],pins=[["1","ADJ"],["2","OUT"],["3","IN"]])
        project = Mock()
        with patch.object(research,"search",return_value=[part]):
            for other in (dict(row,pads=["1","2","2","3"]),dict(row,footprint="d"),
                          dict(row,pins=[["3","ADJ"],["2","OUT"],["1","IN"]])):
                project.query.return_value = [other]
                excluded = []
                with self.assertRaises(ValueError):
                    research.select_chip(project,data,excluded)
                self.assertEqual(excluded[0]["code"],part["code"])
            project.query.return_value = [row]
            self.assertEqual(research.select_chip(project,data,[]),(part,row))

    def test_resistor_ratings(self):
        desc = "功率:100mW;精度:±1%;阻值:255Ω;工作电压:50V;"
        with patch.object(research,"passive",return_value=dict(description=desc)):
            self.assertEqual(research.resistor(None,255,50,12000)["rating_mw"],100)
            for args in ((256,10,9000),(255,51,9000),(255,10,51000)):
                with self.assertRaises(ValueError):
                    research.resistor(None,*args)


class ReplacementTests(unittest.TestCase):
    def test_only_approved_interchangeable_part_can_reach_clone(self):
        def job(code):
            part = dict(ref="R87",code=code,binding=dict(name="part"+code,device="device"+code,footprint="fp"))
            return dict(parts=dict(lower=part),page=dict(shapes={code:{"pins":[1,2]}}),
                        oracle=dict(R87=dict(code=code)),design=code,expected=code,library=code)
        old,new = job("C88"),job("C89")
        saved = dict(folder="test",sha256="source",job_sha256=digest(old))
        evidence = old,dict(page="test"),dict(ids=dict(R87="native")),"source"
        with (patch("copperpact.power_change.snapshot",return_value=evidence),
              patch("copperpact.power_change.design_check",return_value=[]),
              patch("copperpact.power_change.saved_guard",return_value=dict(states=dict(native="unlocked"))) as guard,
              patch("copperpact.power_change.page_state",return_value={"native":"a","keep":"b"}),
              patch("copperpact.power_change.clone") as clone):
            change,token = replacement(saved,new)
            self.assertEqual(token,digest(change))
            self.assertEqual(change["ref"],"R87")
            with self.assertRaisesRegex(ValueError,"过期"):
                replacement(saved,new,digest(new))
            with self.assertRaisesRegex(ValueError,"原图"):
                replacement(dict(saved,sha256="other"),new,token)
            wrong = deepcopy(new)
            wrong["parts"]["lower"]["binding"]["footprint"] = "mismatch"
            for bad in (old,wrong,dict(new,wires=[])):
                with self.assertRaises(ValueError):
                    replacement(saved,bad,token)
            guard.return_value["states"]["native"] = "locked"
            with self.assertRaisesRegex(ValueError,"锁定"):
                replacement(saved,new,token)
            clone.assert_not_called()
