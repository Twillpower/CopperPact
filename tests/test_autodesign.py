"""Dialogue through selection. No example loaders or live network calls."""
from copy import deepcopy
from io import BytesIO
import unittest
from unittest.mock import patch

from copperpact.assistant import Conversation
from copperpact.catalog import MODULES
from copperpact.contract import digest
from copperpact.datasheets import retrieve, check_connectors

FIRST = "仪器的 USB 转换成 RS-485，能帮我选型吗？"
ANSWER = ("USB 供电，供电电压 5 V，可提供 0.22 A，两线半双工，"
          "不需要隔离，自动切换方向，外接终端电阻，最高 1.5 Mbps。")
PROVIDER = dict(kind="codex", provider="simulated", model="mock", cli="mock", prompt_sha256="test")


def send(chat, text, questions=(), quote=None):
    fact = dict(kind="function", quote=quote or (chat.turns or [text])[0], source_turn=1)
    proposal = dict(facts=[fact], questions=list(questions))
    with patch("copperpact.codex.propose", return_value=(proposal, PROVIDER)) as model:
        chat.advance(dict(action="send", revision=chat.revision, model="codex", text=text))
        model.assert_called_once_with(chat.turns)


def design(reply=ANSWER):
    chat = Conversation(model_calls=3)
    send(chat, FIRST)
    send(chat, reply)
    return chat


class AutonomousTests(unittest.TestCase):
    def test_merged_questions_retain_the_models_additional_conditions(self):
        c = Conversation(model_calls=1)
        combined = "最高波特率和线路长度分别是多少？"
        send(c, FIRST, [combined, "收发方向是否自动，是否需要终端匹配和偏置？"])
        reply = c.history[-1]["text"]
        self.assertIn(combined, reply)
        self.assertIn("偏置", reply)
        self.assertIn("隔离", reply)
        self.assertNotIn("最高通信速率是多少", reply)
        self.assertNotIn("收发方向如何控制", reply)
        self.assertNotIn("终端电阻如何配置", reply)

    def test_model_clarifies_then_synthesizes(self):
        c = Conversation(model_calls=3)
        send(c, FIRST, ["是否允许使用排针？"])
        self.assertIn("排针", c.history[-1]["text"])
        self.assertIn("可用电流", c.history[-1]["text"])
        self.assertIsNone(c.profile)
        send(c, ANSWER + "可以用排针。")
        self.assertEqual(c.stage, "plan")
        study = c.view["study"]
        self.assertEqual(study["request_sha256"], digest(c.input))
        self.assertEqual(study["capacity_ma"], 220)
        self.assertEqual(c.result["rail"]["margin_ma"], 75)
        self.assertEqual(c.view["selected"], {"bridge": "C99652", "line": "C2671361"})
        self.assertEqual(study["candidates"][1]["excluded"], ["rate"])
        self.assertEqual(set(study["documents"]), {"WCH", "TI"})
        self.assertEqual(c.profile["reference"]["pins"]["U2"][1:5],
                         ["UART.RX", "UART.ENABLE", "UART.ENABLE", "UART.TX"])
        self.assertEqual(c.profile["reference"]["pins"]["J1"][1:],
                         ["POWER", "USB.DM", "USB.DP", "GROUND"])
        old = dict(action="lookup", revision=c.revision, approval=c.view["approval"])
        send(c, "另需四路数字输入")
        self.assertIsNone(c.profile)
        self.assertNotIn("approval", c.view)
        with self.assertRaises(ValueError):
            c.advance(old)

    def test_rate_and_different_port_pairs(self):
        slower = design(ANSWER.replace("1.5 Mbps", "460800 bps"))
        self.assertEqual(slower.view["selected"]["line"], "C2671345")
        c = Conversation(model_calls=2)
        send(c, "已有 UART 转 RS485，外部供电，电源 3.3V，可用电流 135 mA，"
                "两线半双工，硬件方向控制，外部终端电阻，无隔离，250 kbps。")
        self.assertEqual(c.view["selected"], {"line": "C2671345"})
        self.assertEqual(c.view["spec"]["resources"]["enable"], "J1.3")
        self.assertEqual(c.profile["reference"]["pins"]["J1"][1:],
                         ["UART.TX","UART.RX","UART.ENABLE","POWER","GROUND"])
        c.advance(dict(action="reset", revision=c.revision))
        send(c, "USB 转 UART，USB 供电，电源电压 5 V，可用电流 40 mA，自动方向，无隔离，9600 bps")
        self.assertEqual(c.view["selected"], {"bridge": "C99652"})
        self.assertEqual(c.profile["connectors"][1]["ports"], ["out.tx","out.rx","out.enable"])

    def test_refusal_and_missing_evidence(self):
        self.assertEqual(design(ANSWER.replace("供电电压 5 V", "5V")).stage, "plan")
        for replacement in ("供电电压 3 到 5 V", "电源最大电压 5 V", "USB 高速，供电电压 5 V"):
            self.assertNotIn("approval", design(ANSWER.replace("供电电压 5 V", replacement)).view)
        for bad in ("0.05 A", "0.22 A，逻辑电压 3.3 V", "0.22 A，要求隔离",
                    "0.22 A，必须有指示灯", "0.22 A，端子顺序 B、A", "0.22 A，禁止自动方向"):
            with self.subTest(bad=bad):
                c = design(ANSWER.replace("0.22 A", bad))
                self.assertNotIn("approval", c.view)
        for text in (ANSWER.replace("可提供 0.22 A", "电源充足"), ANSWER.replace("1.5 Mbps", "3 Mbps")):
            self.assertNotIn("approval", design(text).view)
        c = Conversation(model_calls=2)
        send(c, FIRST)
        send(c, ANSWER, quote="仪器")
        self.assertNotIn("approval", c.view)

    def test_review_does_not_copy_connections(self):
        changed = deepcopy(MODULES["line"])
        pins = changed["pins"]
        pins[5], pins[6] = (pins[5][0], "rs485.b", "io"), (pins[6][0], "rs485.a", "io")
        with patch.dict(MODULES, line=changed):
            c = design()
            self.assertEqual(c.profile["reference"]["pins"]["U2"][6], "RS485.A")
            self.assertIn("line.6", c.result["circuit"]["nets"]["rs485.b"])
        with self.assertRaisesRegex(ValueError, "端子型号"):
            check_connectors([dict(rows=[dict(code="C124378", name="not a header")])],
                             c.profile["connectors"])

    def test_remote_change_and_offline_mode(self):
        class Reply(BytesIO):
            status = 200

            def geturl(self):
                return retrieve("TI", False)["url"]

        with patch("copperpact.datasheets.build_opener") as opener:
            self.assertIn("本地", retrieve("WCH", False)["status"])
            opener.assert_not_called()
            opener.return_value.open.side_effect = [OSError("offline"), Reply(b"%PDF-changed")]
            self.assertIn("未能在线", retrieve("TI", True)["status"])
            with self.assertRaisesRegex(ValueError, "已变更"):
                retrieve("TI", True)
