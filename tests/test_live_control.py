import json
from threading import Thread
from time import monotonic, sleep
from unittest import TestCase
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from copperpact.agent_server import Conversation, server
from copperpact.live_control import DrawingControl, current
from copperpact.module_research import compare


class LiveTests(TestCase):
    def setUp(self):
        self.c = DrawingControl(idle=1.5,grace=.15)
        self.enterContext(self.c.panel())
        self.c.attach("drawing-sample","tab")
        self.a = dict(page="tab",client="a"*32)
        self.b = dict(page="",client="b"*32)

    def command(self, name, state=None, client=None):
        state = state or self.c.request(self.b)
        return self.c.request(dict(client or self.a,task=state["task"],seq=state["seq"],command=name))

    def begin(self, index, total=3):
        result = []
        thread = Thread(target=lambda:result.append(self.c(index,total,"operation")))
        thread.start()
        self.addCleanup(thread.join,2)
        return result,thread

    def wait(self, field, value):
        end = monotonic()+1
        while monotonic()<end:
            view = self.c.request(self.b)
            if view[field]==value:
                return view
            sleep(.002)
        self.fail(str(view))

    def test_scope_and_revision(self):
        with self.c.bind():
            self.assertIs(current.get(),self.c)
        self.assertIsNone(current.get())
        values,thread = self.begin(0)
        v = self.wait("busy",False)
        for bad in [dict(page="wrong"),dict(client="abc"),dict(client=None),dict(extra="forbidden")]:
            with self.assertRaises(ValueError):
                self.c.request(dict(self.a,**bad))
        for action in ("finish","undo","arbitrary",None):
            with self.assertRaises(ValueError):
                self.command(action,v)
        self.command("step",v)
        thread.join(1)
        self.assertEqual(values,["step"])
        with self.assertRaises(ValueError):
            self.command("step",v)

    def test_pause_then_undo_then_take(self):
        first,t = self.begin(0)
        self.command("run",self.wait("busy",False))
        t.join(1)
        self.assertEqual(first,["run"])
        self.assertEqual(self.command("pause")["pending"],"pause")
        after,t = self.begin(1)
        self.command("undo",self.wait("busy",False))
        t.join(1)
        self.assertEqual(after,["undo"])
        self.assertIn("take",self.c.request(self.b)["allowed"])
        self.command("take")
        self.assertEqual(self.c(0,3,"saved"),"take")
        self.assertEqual(self.c.request(self.a)["allowed"],[])

    def test_only_issuer_renews_continuous_run(self):
        first,t = self.begin(0)
        self.command("run",self.wait("busy",False))
        t.join(1)
        second,t = self.begin(1)
        self.wait("index",1)
        view = self.c.request(self.a)
        self.assertTrue(view["renew"])
        self.assertFalse(self.c.request(self.b)["renew"])
        self.assertFalse(self.c.request(self.a)["busy"])
        ack = dict(self.a,task=view["task"],seq=view["seq"])
        for invalid in (dict(ack,seq=view["seq"]-1),dict(ack,page=""),dict(ack,client=self.b["client"])):
            with self.assertRaises(ValueError):
                self.c.request(invalid)
        self.assertEqual(self.c.request(ack)["pending"],"run")
        with self.assertRaises(ValueError):
            self.c.request(ack)
        t.join(1)
        self.assertEqual(second,["run"])
        third,t = self.begin(2)
        self.wait("pending","pause")
        self.assertEqual(third,[])
        self.command("step")
        t.join(1)
        self.assertEqual(third,["step"])
        done,t = self.begin(3)
        self.command("finish",self.wait("busy",False))
        t.join(1)
        self.assertEqual(done,["finish"])

    def test_idle_hands_over(self):
        self.c.idle = .01
        self.assertEqual(self.c(0,1,"test"),"take")

    def test_http_requires_session_and_stops_after_handoff(self):
        with server(Conversation(),port=0) as http:
            worker = Thread(target=http.serve_forever)
            worker.start()
            def request(key,body):
                req = Request("http://127.0.0.1:"+str(http.server_port)+"/live",
                              data=json.dumps(body).encode(),headers={
                                  "Content-Type":"application/json","Authorization":"Bearer "+key})
                with urlopen(req,timeout=3) as r:
                    return json.load(r)
            try:
                with self.assertRaises(HTTPError) as exc:
                    request("bad",self.a)
                self.assertEqual(exc.exception.code,401)
                exc.exception.close()
                self.assertEqual(request(http.key,self.a),{})
                with http.engine.control.panel() as live:
                    live.attach("drawing-sample","tab")
                    v = request(http.key,self.a)
                    body = dict(self.a,task=v["task"],seq=v["seq"],command="take")
                    request(http.key,body)
                    self.assertEqual(live(0,1,"test"),"take")
                with self.assertRaises(HTTPError) as exc:
                    request(http.key,body)
                self.assertEqual(exc.exception.code,400)
                exc.exception.close()
            finally:
                http.shutdown()
                worker.join(2)


class ComparisonTests(TestCase):
    def test_report_alternate_without_changing_selected_design(self):
        def option(name):
            return dict(order=name,model=dict(runtime=name))
        data = {"a":option("low"),"b":option("high")}
        pair = {k:(None,{},option(k),b"lib") for k in data}
        with patch("copperpact.rail_spice.run",return_value=[
                dict(values=dict(peak=-.09),sha256="one"),dict(values=dict(peak=-.12),sha256="two")]):
            compare(None,{},data,{},{"alt":pair},[])
        self.assertEqual(pair["a"][1]["trial"]["peak_ma"],120)
        self.assertEqual(data["a"]["order"],"low")
        with patch("copperpact.rail_spice.run",side_effect=ValueError("超限")):
            compare(None,{},data,{},{"alt":pair},[])
        self.assertIn("超限",pair["a"][1]["trial"]["reason"])
