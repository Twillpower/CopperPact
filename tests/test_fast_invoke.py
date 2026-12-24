"""Exercise a foreground drawing channel with no client, project or model."""
from importlib.resources import files
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import Mock, patch

from copperpact import eda_stdio
from copperpact.drawing import invoke
from copperpact.library import EdaError, Project


class Endpoint:
    """Generate the official stdio envelopes, including the initial CRLF."""

    def __init__(self, session):
        self.session = session
        self.child = Mock()
        self.child.poll.return_value = None
        self.child.stdin.write.side_effect = self.receive
        self.child.stdout.readline.side_effect = lambda size: self.lines.pop(0)
        self.lines = [b"\r\n"]
        self.requests = []
        self.calls = []
        self.mutate = lambda message: None

    def receive(self, raw):
        msg = json.loads(raw)
        self.requests.append(msg)
        method, params = msg["method"], msg["params"]
        if method == "initialize":
            result = dict(protocolVersion="2025-06-18", capabilities=dict(tools={}))
        elif method == "notifications/initialized":
            assert "id" not in msg
            return
        elif method == "tools/list":
            result = dict(tools=[dict(name="lceda-pro.help"), dict(name="lceda-pro.call")])
        else:
            assert method == "tools/call"
            args = params["arguments"]
            path = args["path"]
            if params["name"] == "lceda-pro.help":
                props = dict.fromkeys(["session", "code", "args", "timeout"], {}) if path == "invoke" else {}
                value = dict(path=path, isGroup=False, inputSchema=dict(properties=props))
            else:
                assert params["name"] == "lceda-pro.call"
                self.calls.append(args)
                data = [self.session] if path == "session.list" else dict(page="saved")
                value = dict(ok=True, path=path, data=data)
            result = dict(isError=False, content=[dict(type="text", text=json.dumps(value))])
        message = dict(jsonrpc="2.0", id=msg["id"], result=result)
        self.mutate(message)
        self.lines.append(json.dumps(message).encode("ascii")+b"\n")


class FastInvoke(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory())).resolve()
        p = self.p = Project.__new__(Project)
        p.exe, p.folder, p.path = "test-only.exe", self.folder, self.folder / "owned.eprj3"
        p.visible, p.sid = True, "id-1"
        p.call = Mock(side_effect=AssertionError("unexpected CLI replay"))
        self.row = dict(origin="cli", headless=False, sessionId=p.sid, status="alive", path=str(p.path))
        self.host = Endpoint(self.row)
        self.spawn = self.enterContext(patch.object(subprocess, "Popen", return_value=self.host.child))
        self.addCleanup(self.disconnect)

    def disconnect(self):
        if self.p._stdio is not None:
            self.p._stdio.close()

    def test_reuse_still_checks_each_step_and_only_uses_packaged_code(self):
        self.assertEqual(invoke(self.p, "focus"), {"page":"saved"})
        for label in ("引脚 A", "renamed \" } ; throw Error('data')"):
            result = invoke(self.p, "connect", live=["page",1], name=label)
            self.assertEqual(result, {"page":"saved"})
            params = self.host.calls[-1]["input"]
            self.assertEqual(params["session"], self.p.sid)
            self.assertEqual(params["args"], dict(action="connect", live=["page",1], name=label))
            self.assertEqual(params["code"], files("copperpact").joinpath("sheet.js").read_text("utf8"))
            self.assertNotIn(label, params["code"])
        self.assertEqual([c["path"] for c in self.host.calls], ["session.list", "invoke"]*3)
        self.spawn.assert_called_once()
        self.assertEqual(self.spawn.call_args.args[0], [self.p.exe, "--mcp", "stdio"])
        self.assertEqual(self.spawn.call_args.kwargs["cwd"], self.folder)

    def test_guard_rejects_lost_or_modified_session_before_submit(self):
        invoke(self.p, "focus")
        for changes in (dict(origin="user"), dict(headless=True), dict(status="closed"), dict(path=123),
                        dict(path=str(self.folder/"other")), dict(sessionId="different")):
            with self.subTest(changes=changes), patch.dict(self.row, changes), self.assertRaises(EdaError):
                invoke(self.p, "place")
        self.assertEqual(sum(x["path"]=="invoke" for x in self.host.calls), 1)

    def test_duplicate_sessions_or_changed_id_do_not_dispatch(self):
        invoke(self.p, "focus")
        with patch.object(self.p._stdio, "sessions", return_value=[self.row, self.row]):
            with self.assertRaisesRegex(EdaError, "标识重复"):
                invoke(self.p, "connect")
        self.row["sessionId"] = self.p.sid = "replaced"
        with self.assertRaisesRegex(EdaError, "会话已变化"):
            invoke(self.p, "connect")
        self.assertEqual(sum(x["path"]=="invoke" for x in self.host.calls), 1)

    def test_background_commands_keep_the_existing_cli_transport(self):
        p = self.p
        p.visible = False
        p.call.side_effect = [[dict(self.row, headless=True)], {"page":"one"}]
        self.assertEqual(invoke(p, "read"), {"page":"one"})
        self.spawn.assert_not_called()
        self.assertIn("--code-file", p.call.call_args.args)

    def test_invalid_reply_stops_without_replaying_write(self):
        invoke(self.p, "focus")
        for change in ("id", "error", "isError", "path", "data", "failure", "duplicate"):
            def mutate(msg):
                if self.host.calls[-1]["path"] != "invoke":
                    return
                item = msg["result"]["content"][0]
                if change == "id":
                    msg["id"] -= 1
                elif change == "error":
                    msg["error"] = {}
                elif change == "isError":
                    msg["result"]["isError"] = True
                elif change == "duplicate":
                    item["text"] = '{"ok":false,"ok":true,"path":"invoke","data":{}}'
                else:
                    obj = json.loads(item["text"])
                    if change == "data":
                        del obj["data"]
                    elif change == "failure":
                        obj["data"]["failure"] = "source failed"
                    else:
                        obj["path"] = "other"
                    item["text"] = json.dumps(obj)
            self.host.mutate = mutate
            count = len(self.host.calls)
            with self.subTest(change=change), self.assertRaises(EdaError):
                invoke(self.p, "place")
            self.assertEqual(len(self.host.calls), count+2)
        self.p.call.assert_not_called()
        self.spawn.assert_called_once()

    def test_protocol_negotiation_can_fall_back_before_submission(self):
        self.host.mutate = lambda msg: msg.update(error={})
        self.p.call.side_effect = [[self.row], {"page":"one"}, [self.row], {"page":"two"}]
        self.assertEqual(invoke(self.p, "focus"), {"page":"one"})
        self.assertEqual(invoke(self.p, "connect"), {"page":"two"})
        self.assertIsNone(self.p._stdio)
        self.assertEqual(self.host.calls, [])
        self.host.child.stdin.close.assert_called_once()
        self.assertEqual([c.args[0] for c in self.p.call.call_args_list],
                         ["session", "invoke", "session", "invoke"])

    def test_timeout_kills_bridge_and_never_reissues_request(self):
        event = Event()
        child = self.host.child
        link = eda_stdio.connect(self.p.exe, self.folder, self.p.sid)
        child.stdout.readline.side_effect = lambda n: event.wait(1) and b"\n"
        child.kill.side_effect = event.set
        with self.assertRaisesRegex(EdaError, "超时"):
            link._call("invoke", {}, 0.05)
        child.kill.assert_called_once()
        self.assertEqual(len(self.host.calls), 1)
        link.close()

    def test_drop_pipe_before_fresh_guard_and_preserve_visible_editor_on_failure(self):
        p = self.p
        p.sid = None
        page = self.folder/"sch"/"page"
        page.mkdir(parents=True)
        (page/"empty.esch2").touch()
        p.call.side_effect = [[], dict(sessionId=self.row["sessionId"]), [self.row], [self.row], True,
                              [self.row], dict(status="closed")]
        with self.assertRaisesRegex(EdaError, "断开"):
            with p.opened(visible=True):
                invoke(p, "focus")
                self.host.child.poll.return_value = 1
                invoke(p, "place")
        self.host.child.stdin.close.assert_called_once()
        self.host.child.stdout.close.assert_called_once()
        self.assertIsNone(p._stdio)
        self.assertEqual(p.call.call_args_list[-2].args, ("session", "list"))
        p.call.assert_called_with("session","close","--session","id-1","--destroy","false")
