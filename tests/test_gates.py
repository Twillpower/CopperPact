"""Synthetic data for discovery, vendor table checks and revision guards."""
import unittest
from unittest.mock import patch

from copperpact.assistant import Conversation
from copperpact.chat_revision import movement, project_change, segments
from copperpact.gates import discover, intent, synthesize
from copperpact.intent import request
from copperpact.logic_manual import consult, truth, unpack


ORDER = "SN74LVC1G77DBVR"
PAGES = [
    "Texas Instruments SN74LVC1G77 Single 2-Input Gate\nSCES999A – 2026",
    """4 Pin Configuration and Functions
Pin Functions
PIN
TYPE
NAME DBV, DRL, DCK
A 1 A1 I Input A
B 2 B1 I Input B
GND 3 C1 — Ground
VCC 5 A2 P Supply
Y 4 C2 O Output Y""",
    """5.3 Recommended Operating Conditions
MIN MAX UNIT
Operating 1.65 5.5
VCC Supply voltage V
ICC VI = VCC or GND, IO = 0 1.65V to 5.5V 10 12 µA""",
    "Function Table\nA B Y\nL X L\nX L L\nH H H",
    "A 0.1 μF bypass capacitor is recommended",
    ORDER + " Active Production SOT-23 (DBV) | 5",
]
DEVICE = dict(name=ORDER, mpn=ORDER, brand="TI(厂商)", code="C9876",
              package="SOT-23-5_test", description="逻辑类型:与门;")
POWER = "，供电 2.5 V，可用电流 8 mA，输入同电平，9600 bps，输出只接高阻输入"


class Manual(unittest.TestCase):
    def test_pages_and_worst_current(self):
        m = unpack(PAGES, ORDER)
        self.assertEqual(m["mv"], [1650, 5500])
        self.assertEqual(m["idle_ua"], 12)
        self.assertEqual(m["pins"]["5"], "VCC")
        self.assertEqual((m["pages"]["truth"], m["truth"]), (4, "0001"))
        self.assertEqual(m["bypass_nf"], 100)

    def test_missing_evidence(self):
        for i in range(len(PAGES)):
            with self.subTest(index=i), self.assertRaises(ValueError):
                unpack(PAGES[:i]+PAGES[i+1:], ORDER)

    def test_wrong_column_and_conflicts(self):
        for old, new in [("DBV,", "DCK,"), ("A 1", "A 3"), ("H H H", "X X H"),
                         ("Gate", "Gate with open-drain outputs"), ("2-Input", "3-Input"),
                         ("H H H", "H H Z"), ("SN74LVC1G77", "SN74LVC1G777")]:
            with self.subTest(old=old), self.assertRaises(ValueError):
                unpack([p.replace(old, new) for p in PAGES], ORDER)
        with self.assertRaises(ValueError):
            truth([("L","X","H")])
        with self.assertRaises(ValueError):
            unpack(PAGES + [PAGES[1].replace("A 1", "A 2").replace("B 2", "B 1")], ORDER)

    def test_no_vendor_url_from_query(self):
        with patch("copperpact.logic_manual.build_opener") as network:
            for name in [ORDER + "/file", "http://example.invalid", ORDER.lower(), ORDER+"\n"]:
                with self.assertRaises(ValueError):
                    consult(name)
            network.assert_not_called()

    def test_reject_before_layout(self):
        spec = intent(request(["与门"+POWER]))
        manual = unpack(PAGES, ORDER)
        for changes in (dict(truth="0110"), dict(mv=[3000,5500]), dict(idle_ua=9000),
                        dict(bypass_nf=20), dict(package="different")):
            with self.subTest(change=changes), self.assertRaises(ValueError):
                synthesize("other", spec, DEVICE, [], {}, dict(manual, **changes))


class Search(unittest.TestCase):
    def test_filter_and_expand(self):
        bad = [dict(DEVICE, brand="other"), dict(DEVICE, code=""),
               dict(DEVICE, package="QFP"), dict(DEVICE, name="SN74LVC1G77DCKR")]
        spec = intent(request(["与门"+POWER]))
        with patch("copperpact.gates.page_search", side_effect=[bad, [], [], [], [], [], [DEVICE]]), \
             patch("copperpact.gates.consult", return_value=unpack(PAGES, ORDER)):
            part, trace, _ = discover(None, spec)
        self.assertEqual(part, DEVICE)
        self.assertEqual(trace[-1]["key"], "SN74LVC1G77")
        with patch("copperpact.gates.page_search", return_value=[DEVICE]), self.assertRaises(ValueError):
            discover(None, intent(request(["与非门"+POWER])))

    def test_other_candidate_and_explicit_order(self):
        other = ORDER.replace("77", "78")
        rows = [dict(DEVICE, mpn=other, name=other), DEVICE]
        spec = intent(request(["与门"+POWER]))
        with patch("copperpact.gates.page_search", return_value=rows), \
             patch("copperpact.gates.consult", side_effect=[ValueError("开漏"),unpack(PAGES, ORDER)]):
            selected, trace, _ = discover(None, spec)
            self.assertEqual(selected, DEVICE)
            self.assertEqual(trace[1]["excluded"], other)
        with patch("copperpact.gates.page_search", return_value=rows), \
             patch("copperpact.gates.consult", side_effect=ValueError("手册缺失")) as consult:
            with self.assertRaises(ValueError):
                discover(None, intent(request(["与门，指定型号 "+other+POWER])))
            consult.assert_called_once_with(other)

    def test_changes_and_questions(self):
        for gate, expected in [("与门","0001"), ("与非门","1110"), ("或非门","1000"),
                               ("或门","0111"), ("两路不同时输出高","0110"),
                               ("当输入同时为高电平时，输出才为高","0001"),
                               ("输入 00、01、10、11 时输出依次为 1000","1000")]:
            spec = intent(request([gate+POWER], name="校验输入"))
            self.assertEqual(spec["truth"], expected)
            self.assertEqual((spec["mv"], spec["rate_bps"]), (2500,9600))
        self.assertIsNone(intent(request(["UART and USB"])))
        self.assertIn("questions", intent(request(["与非门"])))
        self.assertIn("questions", intent(request(["与非门"+POWER.replace("输入同电平","室温")])))
        for extra in ["和或门", "，另加 LED", "，还有电源 3 V", "，不能接高阻", "，输出重载",
                      "，00、01、10、11 输出依次为 1000", "，要 QFN 封装"]:
            with self.assertRaises(ValueError):
                intent(request(["与门"+POWER+extra]))

    def test_model_questions_and_exact_quote(self):
        provider = dict(kind="codex", provider="simulated", cli="mock", model="mock", prompt_sha256="test")
        question = "是否指定了厂商？"
        c = Conversation(allow_eda=True, online=True, model_calls=2)
        fact = dict(kind="function", source_turn=1, quote="或非门")
        for text, questions in [("或非门"+POWER, [question]), ("TI", [])]:
            proposal = dict(facts=[fact], questions=questions)
            with patch("copperpact.codex.propose", return_value=(proposal, provider)) as model:
                c.advance(dict(action="send", revision=c.revision, model="codex", text=text))
                model.assert_called_once_with(c.turns)
            if questions:
                self.assertEqual(c.stage, "input")
                self.assertIn(question, c.history[-1]["text"])
        self.assertEqual(c.stage, "plan")
        self.assertEqual(c.gate["truth"], "1000")
        self.assertEqual(c.remaining, 0)
        with self.assertRaises(ValueError):
            intent(request(["或门"+POWER], proposal=dict(facts=[], questions=[]), provider=provider))

    def test_no_silent_write(self):
        c = Conversation(allow_eda=True, online=True)
        def reply(text):
            c.advance(dict(action="send", revision=c.revision, model="local", text=text))
        reply("做一张或非门模块")
        self.assertEqual(c.stage, "input")
        reply(POWER[1:])
        self.assertEqual(c.stage, "plan")
        old = c.state()["approval"]
        with patch("copperpact.gates.research") as research:
            with self.assertRaises(ValueError):
                c.advance(dict(action="create", revision=c.revision, approval=old))
            reply("加指示灯")
            with self.assertRaises(ValueError):
                c.advance(dict(action="lookup", revision=c.revision, approval=old))
            research.assert_not_called()


class Change(unittest.TestCase):
    def test_unordered_legs_do_not_draw_diagonals(self):
        routes = segments({"wire":[5,10, 8,10, 5,2, 5,10]})
        self.assertEqual(routes, [dict(id="wire", line=[5,10,8,10]), dict(id="wire", line=[5,2,5,10])])
        for line in [[], [0,1,2], [0,1,2,3], [0,1,0,1]]:
            with self.assertRaises(ValueError):
                segments({"wire":line})

    def test_resume_is_scoped_to_local_host(self):
        with self.assertRaises(ValueError):
            Conversation().resume("runs/drawing-run")
        with self.assertRaises(ValueError):
            Conversation(allow_eda=True).resume("../runs/drawing-run")
        with self.assertRaises(ValueError):
            Conversation(allow_eda=True).advance(dict(action="resume", folder="runs/drawing-run"))

    def test_single_relative_operation(self):
        self.assertEqual(movement("将 C12 向下移动 250 mil"), ("C12",0,-25))
        self.assertEqual(movement("请把芯片u2往左挪50密耳。"), ("U2",-5,0))
        for cmd in ["把 C1 向上移动 11 mil", "U1向上10mm", "删掉R1，R2向左100mil",
                    "R3 向右 150 mil，C2向左100mil", "J2向左0mil"]:
            with self.assertRaises(ValueError):
                movement(cmd)

    def test_baseline_and_cancel(self):
        with patch("copperpact.chat_revision.snapshot", return_value=({}, {}, {}, "changed")), \
             patch("copperpact.chat_revision.revise") as revise:
            with self.assertRaises(ValueError):
                project_change(dict(folder="mock", sha256="source"), "J3 向右 50 mil")
            revise.assert_not_called()
        c = Conversation(allow_eda=True)
        c.saved = dict(output={}, preview={})
        c.stage = "preview"
        c.pending = dict(moves={})
        c.view = dict(approval="old")
        with self.assertRaises(ValueError):
            c.advance(dict(action="send", revision=c.revision, model="local", text="全部移动"))
        self.assertEqual(c.stage, "verified")
        with self.assertRaises(ValueError):
            c.advance(dict(action="create", revision=c.revision, approval="old"))
        c.advance(dict(action="reset", revision=c.revision))
        self.assertIsNone(c.saved)
