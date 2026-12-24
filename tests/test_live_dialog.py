"""Busy and paused live conversations share no command interpretation."""
from http.client import HTTPConnection
import json
from threading import Event, Thread
from unittest import TestCase
from unittest.mock import patch

from copperpact.agent_server import Conversation, server
from copperpact.live_control import DrawingControl


class Discussion(TestCase):
    def setUp(self):
        self.control = DrawingControl()
        self.chat = Conversation(foreground=True,allow_eda=True,model_calls=1)
        self.chat.job = dict(parts={"source":dict(ref="K18",pins=["NORTH",None],at=[40,20]),
                                   "other":dict(ref="J6",pins=["WEST"],at=[5,70])})
        self.client = dict(page="sheet-tab",client="b"*32)

    def ask(self,text="K18 有哪些引脚？",model="local"):
        v = self.control.request(self.client)
        return dict(self.client,task=v["task"],seq=v["seq"],text=text,model=model)

    def test_text_is_not_a_command(self):
        c = self.control
        with c.bind(self.chat), c.panel():
            c.attach("drawing-example","sheet-tab")
            c.state.ready(2,4,"布线 NORTH")
            data = self.ask()
            result = c.discuss(data)
            self.assertIn("1 → NORTH",result["messages"][-1]["text"])
            self.assertIn("2 → NC",result["messages"][-1]["text"])
            for change in (dict(),dict(page=""),dict(page="old"),dict(command="run")):
                with self.assertRaises(ValueError):
                    c.discuss(dict(data,**change))
            with self.assertRaises(ValueError):
                c.request(dict(self.client,page="",task=c.task,seq=c.seq,command="step"))
            for question in ("接管", "撤销", "移动 K18", "继续", "确认连续绘制"):
                state = c.discuss(self.ask(question))
                self.assertEqual((state["index"],state["busy"],state["pending"],c.command),(2,False,"pause",""))
        self.assertEqual(len(self.chat.history),12)
        self.assertEqual(self.chat.remaining,1)

    def test_slow_model_cannot_block_pause_or_answer_in_another_session(self):
        c = self.control
        release, called = Event(), Event()
        sent, workers = [], []
        def answer(prompt, data, schema):
            from threading import current_thread
            workers.append(current_thread())
            sent.append(data)
            called.set()
            release.wait(2)
            return dict(answer="旧任务消息"),None
        with patch("copperpact.codex.structured",answer),c.bind(self.chat):
            with c.panel(kind="pcb"):
                c.attach("drawing-test","sheet-tab")
                c.board = dict(placements=[["K18",2560,4100,"Top",0]])
                c.state.ready(1,4,"走线 NORTH")
                c.request(dict(self.client,task=c.task,seq=c.seq,command="run"))
                view = c.discuss(self.ask(model="codex"))
                self.assertTrue(called.wait(1))
                self.assertTrue(view["answering"])
                self.assertEqual(view["model_calls"],0)
                self.assertEqual(sent[0]["parts"],[dict(ref="K18",pins=["NORTH",None],at=[2560,4100,"Top",0])])
                self.assertNotIn("drawing-test",str(sent[0]))
                paused = c.request(dict(self.client,task=c.task,seq=c.seq,command="pause"))
                self.assertEqual(paused["pending"],"pause")
                self.assertFalse(release.is_set())
            with c.panel():
                c.attach("drawing-new","sheet-tab")
                release.set()
                workers[0].join(1)
                self.assertEqual(c.request(self.client)["messages"],[])
                with self.assertRaises(ValueError):
                    c.discuss(self.ask(model="codex"))
        self.assertNotIn("旧任务消息",str(self.chat.history))

    def test_error_does_not_retry_or_spend_more_quota(self):
        c = self.control
        with patch("copperpact.codex.structured",return_value=({"command":"step"},{})) as model, \
                c.bind(self.chat), c.panel():
            c.attach("drawing-new","sheet-tab")
            c.discuss(self.ask(model="codex"))
            with c.changed:
                self.assertTrue(c.changed.wait_for(lambda: not c.answering,1))
            self.assertIn("未自动重试",c.messages[-1]["text"])
            self.assertEqual(c.command,"")
            self.assertEqual(model.call_count,1)

    def test_integrated_export_and_chat_do_not_accept_browser_controls(self):
        self.chat.stage="verified"
        self.chat.view=dict(board=dict(native=True))
        with server(self.chat,port=0) as http:
            worker = Thread(target=http.serve_forever)
            worker.start()
            try:
                c = http.engine.control
                with c.bind(self.chat), c.panel(kind="pcb"):
                    c.attach("drawing-safe","sheet-tab")
                    for path,body,plugin,code in [
                        ("/action",dict(action="export",revision=self.chat.revision,approval="x"),False,403),
                        ("/live/chat",self.ask_on(c),False,403),
                        ("/live/chat",self.ask_on(c),True,200)]:
                        headers = {"Content-Type":"application/json","Authorization":"Bearer "+http.key}
                        if plugin:
                            headers["X-CopperPact-Client"]="eda"
                        conn = HTTPConnection("127.0.0.1",http.server_port,timeout=3)
                        try:
                            conn.request("POST",path,json.dumps(body),headers)
                            self.assertEqual(conn.getresponse().status,code)
                        finally:
                            conn.close()
                    self.assertEqual(len(c.messages),2)
            finally:
                http.shutdown()
                worker.join(2)

    def ask_on(self,c):
        return dict(self.client,task=c.task,seq=c.seq,text="检查 K18",model="local")
