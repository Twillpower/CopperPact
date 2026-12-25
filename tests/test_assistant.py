"""Fresh inputs, simulated LCEDA geometry and local-only HTTP regression."""

from copy import deepcopy
from http.client import HTTPConnection, HTTPMessage
from io import BytesIO
import json
from threading import Thread, Event
import unittest
from unittest.mock import patch

from copperpact.agent_server import Engine, LIMIT, read_body, server
from copperpact.assistant import Conversation
from copperpact.catalog import OBSERVED
from copperpact.contract import digest

LINE = "已有 UART 转 RS485，外部供电，两线半双工，无隔离，硬件方向控制，外部终端电阻，250 kbps"


def profile():
    return dict(schema="copperpact.constraints.v1", name="远传探头",
                parameters=dict(mv=3300, logic_mv=3300, available_ma=112,
                                allocations_ma={"line": 65}, resources=dict(tx="P8", rx="P9", enable="P4")),
                connectors=[dict(code="C888811", ports=["in.tx","in.rx","in.enable","external.vcc","external.gnd"]),
                            dict(code="C888812", ports=["out.b","out.a"])],
                reference=dict(source="independent bench harness", pins={
                    "J1": ["C888811","UART.TX","UART.RX","UART.ENABLE","POWER","GROUND"],
                    "J2": ["C888812","RS485.B","RS485.A"],
                    "U1": ["C2671345","UART.RX","UART.ENABLE","UART.ENABLE","UART.TX",
                           "GROUND","RS485.A","RS485.B","POWER"],
                    "C1": ["C1591","POWER","GROUND"],
                }))


def symbols():
    rows = deepcopy([r for r in OBSERVED["rows"] if r["code"] in ("C2671345","C2671361","C1591")])
    for i, n in enumerate((5,2), 1):
        rows.append(dict(code="C88881"+str(i), name="Dock"+str(n), device=str(i)*32, symbol=str(i+2)*32,
                         footprint=str(i+4)*32, pins=[[str(k),str(k)] for k in range(1,n+1)],
                         pads=[str(k) for k in range(1,n+1)]))
    for row in rows:
        n = len(row["pins"])
        points = []
        for i,(num,name) in enumerate(row["pins"]):
            split = n//2 if n == 8 or row["code"] == "C1591" else n
            right = i >= split
            y = (split-1)*5 - 10*(i%split)
            points.append(dict(pinNumber=num,pinName=name,x=40 if right else -40,y=y,
                               side="right" if right else "left"))
        row["geometry"] = dict(uuid=row["symbol"], bodyBBox=dict(minX=-25,minY=-35,maxX=25,maxY=35),
                               pins=points)
    data = dict(schema="copperpact.library.v1", bridge="mock", rows=rows, retrieved="synthetic")
    return dict(data,sha256=digest(data))


def act(chat, action, **kw):
    chat.advance(dict(action=action,revision=chat.revision,**kw))


def send(chat, text=LINE):
    act(chat, "send", text=text, model="local")


def preview(chat):
    act(chat, "lookup", approval=chat.view["approval"])


class AssistantTests(unittest.TestCase):
    def test_roundtrip_and_new_project(self):
        chat = Conversation(reports=[symbols()])
        send(chat, "已有 UART 转 RS485")
        self.assertIn("速率", chat.history[-1]["text"])
        send(chat, LINE.split("，",1)[1])
        self.assertIn("工程约束",chat.history[-1]["text"])
        act(chat, "configure", profile=profile())
        self.assertEqual(chat.stage,"plan")
        before = chat.project
        preview(chat)
        self.assertEqual(chat.view["preview"]["pin_count"],17)
        self.assertTrue(chat.view["preview"]["routes"])
        with self.assertRaises(ValueError):
            act(chat,"create",approval=chat.view["approval"])
        act(chat,"reset")
        self.assertNotEqual(before,chat.project)
        self.assertEqual(chat.history,[])
        self.assertIsNone(chat.profile)
        self.assertIsNone(chat.job)

    def test_change_name_speed_and_swap_pins(self):
        config = profile()
        config["name"] = "不同名称"
        chat = Conversation(profile=config, reports=[symbols()])
        send(chat, LINE.replace("250 kbps","1 Mbps"))
        self.assertEqual(chat.view["selected"],dict(line="C2671361"))
        with self.assertRaisesRegex(ValueError,"独立预期"):
            preview(chat)
        config["reference"]["pins"]["U1"][0] = "C2671361"
        act(chat,"configure",profile=config)
        preview(chat)
        config["connectors"][1]["ports"].reverse()
        act(chat,"configure",profile=config)
        with self.assertRaisesRegex(ValueError,"J2"):
            preview(chat)
        self.assertNotIn("approval",chat.view)

    def test_gaps_and_supply(self):
        for text in [LINE.replace("无隔离","必须隔离"),LINE+"，还要四路数字输入",LINE+"，供电电压为5V"]:
            with self.subTest(text=text):
                chat = Conversation(profile=profile())
                send(chat,text)
                self.assertNotIn("approval",chat.view)
        chat = Conversation(profile=profile(),reports=[symbols()])
        send(chat)
        chat.reports[0]["rows"][0]["name"] = "changed"
        with self.assertRaisesRegex(ValueError,"摘要"):
            preview(chat)

    def test_stale_and_interrupted_write(self):
        chat = Conversation(profile=profile(), reports=[symbols()], allow_eda=True)
        send(chat)
        preview(chat)
        old = dict(action="create", approval=chat.view["approval"], revision=chat.revision)
        act(chat,"configure",profile=profile())
        with patch("copperpact.drawing.draw", side_effect=OSError("interrupted")) as draw:
            with self.assertRaises(ValueError):
                chat.advance(old)
            preview(chat)
            with self.assertRaises(ValueError):
                act(chat,"create",approval="invalid")
            token = chat.view["approval"]
            with self.assertRaises(OSError):
                act(chat,"create",approval=token)
            self.assertEqual(chat.stage,"failed")
            with self.assertRaises(ValueError):
                act(chat,"create",approval=token)
            draw.assert_called_once()

    def test_model_quota_persists_and_has_no_engineering_data(self):
        chat = Conversation(profile=profile(),model_calls=1)
        with patch("copperpact.codex.propose",return_value=(
                dict(questions=["请明确连接器朝向"],facts=[]),
                dict(kind="codex",provider="simulated",cli="mock",model="mock",prompt_sha256="x"))) as host:
            act(chat,"send",text=LINE,model="codex")
            self.assertEqual(chat.stage,"input")
            self.assertIn("连接器朝向",chat.history[-1]["text"])
            act(chat,"reset")
            with self.assertRaises(ValueError):
                act(chat,"send",text=LINE,model="codex")
            host.assert_called_once_with([LINE])

    def test_equivalent_prompts_keep_additional_requirements(self):
        chat = Conversation(model_calls=1)
        extra = "波特率为多少，支持多少个节点？"
        proposal = dict(questions=["通信波特率为多少？", "总线使用两线半双工还是四线全双工？", extra],
                        facts=[])
        with patch("copperpact.codex.propose",return_value=(proposal, dict(
                kind="codex",provider="simulated",cli="mock",model="mock",prompt_sha256="x"))):
            act(chat, "send", text="UART 转 RS485", model="codex")
        note = chat.history[-1]["text"]
        self.assertEqual(note.count("双工"), 2)
        self.assertIn("最高通信速率", note)
        self.assertNotIn("通信波特率为多少", note)
        self.assertIn(extra, note)
        self.assertEqual(chat.input["proposal"], proposal)
        self.assertEqual(chat.stage, "input")
        self.assertNotIn("approval", chat.view)

    def test_in_flight_replay(self):
        chat = Conversation(model_calls=1)
        engine = Engine(chat)
        entered, resume = Event(), Event()

        def wait(_):
            entered.set()
            resume.wait(3)
            raise OSError("offline")

        with patch("copperpact.codex.propose",side_effect=wait):
            body = dict(action="send",text=LINE,revision=chat.revision,model="codex")
            engine.submit(body)
            self.assertTrue(entered.wait(2))
            try:
                self.assertEqual(engine.state()["busy"],"send")
                with self.assertRaises(ValueError):
                    engine.submit(body)
            finally:
                resume.set()

    def test_waiting_for_eda_only_reads_the_current_job(self):
        chat = Conversation(profile=profile(), reports=[symbols()])
        send(chat)
        engine = Engine(chat)
        started, finish, reading = Event(), Event(), Event()
        original = chat.advance

        def lookup(body):
            started.set()
            finish.wait(5)
            original(body)

        wait = engine.changed.wait

        def observe(timeout):
            reading.set()
            return wait(timeout)

        pending = []
        body = dict(action="lookup", revision=chat.revision, approval=chat.view["approval"])
        with patch.object(chat, "advance", side_effect=lookup) as work:
            engine.submit(body)
            try:
                self.assertTrue(started.wait(2))
                self.assertEqual(engine.state(wait=.01)["busy"], "lookup")
                with patch.object(engine.changed, "wait", side_effect=observe):
                    reader = Thread(target=lambda: pending.append(engine.state(wait=4)))
                    reader.start()
                    self.assertTrue(reading.wait(2))
                    with self.assertRaises(ValueError):
                        engine.submit(body)
            finally:
                finish.set()
            reader.join(2)
            self.assertFalse(reader.is_alive())
            self.assertEqual(pending[0]["stage"], "preview")
            self.assertIsNone(pending[0]["busy"])
            work.assert_called_once_with(body)

    def test_desktop_framing(self):
        headers = HTTPMessage()
        headers["Transfer-Encoding"] = "Chunked"
        data = '{"text":"串口"}'.encode()
        # The SDK may split a multibyte character across chunks.
        parts = (data[:10], data[10:])
        framed = b"".join(b"%X\r\n%s\r\n" % (len(p), p) for p in parts) + b"0\r\n\r\n"
        self.assertEqual(read_body(headers, BytesIO(framed)), data)
        for broken in [framed[:-1], b"2\r\n{", b"2\r\n{}xx", b"x\r\n", b"1;ext\r\n",
                       b"0\r\ntrailer: 1\r\n\r\n", b"1\r\na\r\n" * 4096 + b"0\r\n\r\n",
                       b"1\r\na\r\n%X\r\n" % LIMIT]:
            with self.assertRaises(ValueError):
                read_body(headers, BytesIO(broken))
        headers["Content-Length"] = "2"
        with self.assertRaises(ValueError):
            read_body(headers, BytesIO(framed))
        del headers["Transfer-Encoding"]
        with self.assertRaises(ValueError):
            read_body(headers, BytesIO(b"{"))
        headers["Content-Length"] = "2"
        with self.assertRaises(ValueError):
            read_body(headers, BytesIO(b"{}"))

    def test_http_boundaries(self):
        with server(Conversation(), port=0) as http:
            worker = Thread(target=http.serve_forever,kwargs={"poll_interval":0.02})
            worker.start()
            try:
                def call(path="/state",key=http.key,data=b"{}",**headers):
                    conn = HTTPConnection("127.0.0.1",http.server_port,timeout=4)
                    try:
                        conn.request("POST",path,body=data,headers={"Content-Type":"application/json",
                                     "Authorization":"Bearer "+key,**headers})
                        resp = conn.getresponse()
                        return resp.status,resp.read()
                    finally:
                        conn.close()
                self.assertEqual(call(key="bad")[0],401)
                self.assertEqual(call(Origin="https://other.invalid")[0],403)
                self.assertEqual(call(Host="other.invalid")[0],403)
                self.assertEqual(call(data=b'{"a":1,"a":2}')[0],400)
                self.assertEqual(call(data=b'{"a":1e999}')[0],400)
                self.assertEqual(call(data=br'{"a":"\ud800"}')[0],400)
                self.assertEqual(call("/action",data=b'{"action":"create"}')[0],400)
                self.assertEqual(call("/image",data=b'{"revision":"bad"}')[0],400)
                code,payload=call(Origin="null")
                self.assertEqual(code,200)
                self.assertFalse(json.loads(payload)["release_allowed"])
                self.assertNotIn(http.key.encode(),payload)
                chunked = {"Transfer-Encoding": "chunked"}
                frame = b"2\r\n{}\r\n0\r\n\r\n"
                self.assertEqual(call(data=frame, key="bad", **chunked)[0], 401)
                with patch("copperpact.agent_server.read_body", side_effect=AssertionError):
                    for _ in range(8):
                        status, error = call("/action", data=b"8000\r\n"+b"x"*32768+b"\r\n0\r\n\r\n",
                                             key="wrong", **chunked)
                        self.assertEqual(status, 401)
                        self.assertIn("配对码", json.loads(error)["error"])
                self.assertEqual(call(data=frame, **chunked)[0], 200)
                self.assertEqual(call(data=frame, **{"Content-Length":"2", **chunked})[0], 400)
                self.assertEqual(call(data=b"2\r\nxx\r\n0\r\n\r\n", **chunked)[0], 400)
                self.assertEqual(call(data=frame, **{"Transfer-Encoding":"gzip"})[0], 400)
                self.assertEqual(call(data=frame, **{"Content-Type":"text/plain", **chunked})[0], 415)
                self.assertEqual(call()[1], payload)
            finally:
                http.shutdown()
                worker.join()
