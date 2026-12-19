import copy
import json
import unittest
from unittest.mock import patch

from copperpact.contract import decode
from copperpact.intent import analyze, request, restore, reply
from copperpact.legacy import import_v1

BUS = "做一块 USB 转 RS485 通信板"
LOAD = "现有负载保持 30 W，要求在 24 V 持续吸收 2 A"


def intent(*turns, **kw):
    return analyze(request(list(turns), **kw))


class IntentTests(unittest.TestCase):
    def test_order_and_title_independence(self):
        for pair in [(BUS, LOAD), (LOAD, BUS)]:
            for item in pair:
                a = intent(item, name="LoadLab 30")
                b = intent(item, name="任意项目")
                for k in ("status", "questions", "checks", "facts"):
                    self.assertEqual(a[k], b[k])
                if item == BUS:
                    self.assertEqual(a["status"], "clarify")
                    self.assertFalse(a["checks"])
                    self.assertNotIn("吸收", str(a))
                    self.assertNotIn("profile", a)
                else:
                    self.assertEqual(a["status"], "rejected")

    def test_round_trip_and_stale_reply(self):
        a = intent(BUS, project_id="one")
        b = reply(a, "USB 供电，两线半双工，无隔离", "one", a["revision"])
        self.assertEqual(a["turns"], [BUS])
        self.assertEqual(b["turns"][0], BUS)
        self.assertNotEqual(a["revision"], b["revision"])
        self.assertEqual(restore(decode(json.dumps(b))), b)
        for token in ("供电", "隔离", "双工"):
            self.assertNotIn(token, str(b["questions"]))
        self.assertIn("速率", str(b["questions"]))
        self.assertTrue(any(f["source_turn"] == 2 for f in b["facts"]))
        for pid, rev in [("two", b["revision"]), ("one", a["revision"])]:
            with self.assertRaises(ValueError):
                reply(b, "继续", pid, rev)

    def test_isolation_and_missing(self):
        self.assertEqual(intent("做一个控制板")["status"], "clarify")
        for turns in [("要求完全隔离，但两侧必须直接共地",), ("需要隔离", "两侧直接共地")]:
            r = intent(*turns)
            self.assertEqual(r["status"], "rejected")
            self.assertEqual(len(r["conflicts"][0]["sources"]), 2)
        self.assertFalse(intent("不需要隔离，两侧直接共地")["conflicts"])
        self.assertFalse(intent("要求完全隔离，禁止共地")["conflicts"])
        self.assertFalse(intent("要求完全隔离，不允许两侧直接共地")["conflicts"])
        self.assertFalse(intent("无需电气隔离，必须直接共地")["conflicts"])

    def test_supply_voltage_is_not_a_load(self):
        r = intent("5V 供电的 UART 接口板")
        self.assertFalse(r["checks"])
        self.assertFalse(any("5V" in q for q in r["questions"]))

    def test_answered_interface_is_not_repeated(self):
        r = intent(BUS, "USB 供电，两线半双工，无隔离，115200 波特，自动方向控制，带终端电阻")
        self.assertEqual(r["status"], "unsupported")
        self.assertFalse(r["questions"])

    def test_unavailable_and_revision_scope(self):
        self.assertEqual(intent("实现声纹识别，独立电池供电")["status"], "unsupported")
        r = intent("给现有工程新增接口，保留端子位置")
        self.assertEqual(r["operation"], "revise")
        self.assertTrue(any(f["kind"] == "preserve" for f in r["facts"]))
        self.assertFalse(r["release_allowed"])

    def test_pending_budget_does_not_hide_conflict(self):
        r = intent(LOAD, "预算暂时不确定")
        self.assertEqual(r["status"], "rejected")
        self.assertEqual(r["violations"][0]["margin_uw"], -18000000)

    def test_model_proposal_grounding(self):
        data = dict(facts=[dict(kind="must", source_turn=1, quote="防水")], questions=[])
        r = intent("做防水采集器", proposal=data)
        self.assertIn(data["facts"][0], r["proposal"]["facts"])
        for fact in [dict(kind="must", source_turn=1, quote="防火"),
                     dict(kind="must", source_turn=True, quote="防水"),
                     dict(kind="run", source_turn=1, quote="防水")]:
            with self.assertRaises(ValueError):
                intent("做防水采集器", proposal=dict(data, facts=[fact]))
        with patch("subprocess.run") as host:
            with self.assertRaises(ValueError):
                intent(BUS, proposal=dict(data, command="echo bad"))
            host.assert_not_called()

    def test_no_pass_injection(self):
        for record in (request([BUS]), intent(BUS)):
            for field in ("status", "release_allowed", "checks", "schema", "command"):
                with self.subTest(field=field), self.assertRaises(ValueError):
                    restore(dict(record, **{field: "pass"}))
        for raw in ['{"a":1,"a":2}', '{"a":NaN}', '[]']:
            with self.assertRaises(ValueError):
                decode(raw)

    def test_explicit_legacy_import(self):
        old = dict(schema="copperpact.requirements.v1", turns=[LOAD],
                   proposal=dict(mode="continuous", points=[dict(voltage="24V", current="2A",
                                 max_voltage=None)], must=[], preferences=[], questions=[]))
        frozen = copy.deepcopy(old)
        with self.assertRaises(ValueError):
            restore(old)
        r = import_v1(old, "a"*64, "project")
        self.assertEqual(r["status"], "rejected")
        self.assertEqual(r["origin"]["sha256"], "a"*64)
        self.assertEqual(old, frozen)
        for bad in [dict(old, status="screened"), dict(old, command="run"), dict(old, schema="other")]:
            with self.assertRaises(ValueError):
                import_v1(bad, "a"*64, "project")

    def test_legacy_swaps(self):
        for turns, points in [
            (["5V 持续 1A，24V 持续 2A", "预算 180 元"], [("5V","2A",None),("24V","1A",None)]),
            (["第一档 12V 持续 2A，最高 16V。第二档 15V 持续 1A。"],
             [("12V","2A",None),("15V","1A","16V")]),
        ]:
            p = dict(mode="continuous", must=[], preferences=[], questions=[],
                     points=[dict(voltage=v,current=a,max_voltage=m) for v,a,m in points])
            r = import_v1(dict(schema="copperpact.requirements.v1", turns=turns, proposal=p),
                          "b"*64, "project")
            self.assertEqual(r["status"], "clarify")
            self.assertTrue(any("配对" in q for q in r["questions"]))
